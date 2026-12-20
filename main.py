#!/usr/bin/env python3
"""
Job Hunter Bot
--------------
Searches Indeed (per European country) and LinkedIn (Europe) every day for
internships and jobs that match config.yaml, then sends every NEW match to
Telegram in one fixed format with Apply buttons.

Usage
  python main.py                        normal daily run
  python main.py --dry-run              search + print messages, send nothing, remember nothing
  python main.py --test-telegram        send one test message (checks token / chat id)
  python main.py --dry-run --countries italy,germany --sites indeed --hours 72

Environment variables
  TELEGRAM_BOT_TOKEN   token from @BotFather
  TELEGRAM_CHAT_ID     your chat id (several allowed, comma separated)
  JOBSPY_PROXIES       optional proxies "user:pass@host:port,host2:port" (helps if LinkedIn blocks)
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import logging
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
SEEN_PATH = ROOT / "data" / "seen.json"

log = logging.getLogger("jobbot")

# ------------------------------------------------------------------ countries
# key = Indeed country name (lowercase) -> (Persian name, flag, other spellings seen in locations)
COUNTRIES: dict[str, tuple[str, str, list[str]]] = {
    "italy": ("ایتالیا", "🇮🇹", ["italia"]),
    "germany": ("آلمان", "🇩🇪", ["deutschland"]),
    "netherlands": ("هلند", "🇳🇱", ["the netherlands", "nederland"]),
    "belgium": ("بلژیک", "🇧🇪", ["belgië", "belgique"]),
    "france": ("فرانسه", "🇫🇷", []),
    "spain": ("اسپانیا", "🇪🇸", ["españa"]),
    "portugal": ("پرتغال", "🇵🇹", []),
    "austria": ("اتریش", "🇦🇹", ["österreich"]),
    "switzerland": ("سوئیس", "🇨🇭", ["schweiz", "suisse", "svizzera"]),
    "uk": ("بریتانیا", "🇬🇧", ["united kingdom", "england", "scotland", "wales", "northern ireland", "gb"]),
    "ireland": ("ایرلند", "🇮🇪", []),
    "denmark": ("دانمارک", "🇩🇰", ["danmark"]),
    "sweden": ("سوئد", "🇸🇪", ["sverige"]),
    "norway": ("نروژ", "🇳🇴", ["norge"]),
    "finland": ("فنلاند", "🇫🇮", ["suomi"]),
    "luxembourg": ("لوکزامبورگ", "🇱🇺", []),
    "poland": ("لهستان", "🇵🇱", ["polska"]),
    "czech republic": ("چک", "🇨🇿", ["czechia"]),
    "hungary": ("مجارستان", "🇭🇺", []),
    "greece": ("یونان", "🇬🇷", []),
    "romania": ("رومانی", "🇷🇴", []),
    "estonia": ("استونی", "🇪🇪", []),
    "latvia": ("لتونی", "🇱🇻", []),
    "lithuania": ("لیتوانی", "🇱🇹", []),
    "slovenia": ("اسلوونی", "🇸🇮", []),
    "slovakia": ("اسلواکی", "🇸🇰", []),
    "croatia": ("کرواسی", "🇭🇷", []),
    "bulgaria": ("بلغارستان", "🇧🇬", []),
    "cyprus": ("قبرس", "🇨🇾", []),
    "malta": ("مالت", "🇲🇹", []),
    "iceland": ("ایسلند", "🇮🇸", []),
}
_COUNTRY_LOOKUP = {k: k for k in COUNTRIES}
for _k, (_fa, _flag, _aliases) in COUNTRIES.items():
    for _a in _aliases:
        _COUNTRY_LOOKUP[_a] = _k


def country_from_location(location: str) -> str:
    """Best-effort country key from a location string like 'Milan, Lombardy, Italy'."""
    if not location:
        return ""
    parts = [p.strip().lower() for p in location.split(",") if p.strip()]
    for part in reversed(parts):
        if part in _COUNTRY_LOOKUP:
            return _COUNTRY_LOOKUP[part]
    low = location.lower()
    for name, key in _COUNTRY_LOOKUP.items():
        if len(name) > 3 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", low):
            return key
    return ""


# ------------------------------------------------------------------ text rules
def word_regex(words: list[str], prefix: bool) -> re.Pattern | None:
    """Regex matching any of `words` at a word start. prefix=False -> whole words only."""
    parts = []
    for w in words or []:
        w = str(w).lower().strip()
        if w:
            parts.append(re.escape(w) + ("" if prefix else r"(?!\w)"))
    if not parts:
        return None
    parts.sort(key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + ")")


INTERNSHIP_RE = word_regex(
    ["intern", "interns", "internship", "internships", "trainee", "traineeship", "stage", "stagiaire",
     "stagista", "tirocinio", "tirocinante", "praktikum", "praktikant", "praktikantin", "werkstudent",
     "werkstudentin", "working student", "apprentice", "apprenticeship", "graduate programme",
     "graduate program", "placement", "thesis", "masterarbeit", "abschlussarbeit", "tesi", "afstudeerstage"],
    prefix=False,
)
PHD_RE = word_regex(["phd", "ph.d", "ph.d.", "doctoral", "doctorate", "doktorand", "doktorandin", "dottorato"], prefix=False)
JUNIOR_RE = word_regex(["junior", "jr", "jr.", "graduate", "entry level", "entry-level", "neolaureato", "neolaureata"], prefix=False)

STOPWORDS = {
    "en": "the and with for you our will are this your team experience work have from".split(),
    "de": "und der die das mit für wir sie ist ein eine erfahrung bei auf ihre unsere".split(),
    "fr": "et les des vous pour avec une nous est dans sur expérience votre vos".split(),
    "it": "il della per con una che sono nel delle esperienza degli alla gli dei".split(),
    "es": "los las para del por experiencia nuestro nuestra somos ofrecemos".split(),
    "nl": "het van een voor met wij je jij ervaring zijn naar onze bent".split(),
    "pt": "os para com uma não experiência das dos você nossa".split(),
    "pl": "oraz się dla jest doświadczenie lub nas oferujemy".split(),
    "nordic": "och att för med som är vi til og af det har".split(),
}
LANG_FA = {
    "en": "انگلیسی", "de": "آلمانی", "fr": "فرانسوی", "it": "ایتالیایی", "es": "اسپانیایی",
    "nl": "هلندی", "pt": "پرتغالی", "pl": "لهستانی", "nordic": "اسکاندیناوی", "unknown": "نامشخص",
}
_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def detect_language(text: str) -> str:
    if not text or len(text) < 300:
        return "unknown"
    tokens = _TOKEN_RE.findall(text.lower())
    scores = {lang: 0 for lang in STOPWORDS}
    sets = {lang: set(words) for lang, words in STOPWORDS.items()}
    for t in tokens:
        for lang, s in sets.items():
            if t in s:
                scores[lang] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] >= 8 else "unknown"


REQ_LANGS = {
    "german": "آلمانی", "dutch": "هلندی", "french": "فرانسوی", "italian": "ایتالیایی", "spanish": "اسپانیایی",
    "portuguese": "پرتغالی", "swedish": "سوئدی", "danish": "دانمارکی", "norwegian": "نروژی",
    "finnish": "فنلاندی", "polish": "لهستانی", "czech": "چکی",
}
_REQ_PATTERNS = []
for _en, _fa in REQ_LANGS.items():
    _REQ_PATTERNS.append((_fa, re.compile(
        rf"(?:fluent(?:ly)?(?: in)?|fluency in|native|business[- ]level|proficient(?: in)?|proficiency in|"
        rf"excellent|very good|good|strong|working)\s+(?:command of\s+|knowledge of\s+|skills in\s+)?"
        rf"(?:the\s+)?(?:english and\s+)?{_en}"
        rf"|{_en}\s+(?:language\s+)?(?:skills\s+)?(?:\(?\s*(?:c1|c2|b2)\b|(?:is\s+)?(?:required|mandatory|"
        rf"a must|essential)|at\s+(?:c1|c2|b2))", re.I)))


def required_languages(description: str) -> list[str]:
    if not description:
        return []
    found = []
    for fa, pat in _REQ_PATTERNS:
        if pat.search(description) and fa not in found:
            found.append(fa)
    return found


def clean(v) -> str:
    """NaN/None-safe string."""
    if v is None:
        return ""
    try:
        if v != v:  # NaN
            return ""
    except Exception:
        pass
    return str(v).strip()


def norm_key(*parts: str) -> str:
    return "|".join(re.sub(r"[^\w]+", "", p.lower()) for p in parts)


# ------------------------------------------------------------------ job model
@dataclass
class Job:
    id: str
    site: str
    title: str
    company: str
    location: str
    country: str
    url: str
    url_direct: str
    date_posted: str
    is_remote: bool
    salary: str
    description: str = ""
    category: str = ""
    kind: str = "job"          # internship | phd | job
    junior: bool = False
    lang: str = "unknown"
    req_langs: list[str] = field(default_factory=list)

    @property
    def tc_key(self) -> str:
        return "tc:" + norm_key(self.title, self.company)


INTERVAL_FA = {"yearly": "سالانه", "monthly": "ماهانه", "weekly": "هفتگی", "daily": "روزانه", "hourly": "ساعتی"}


def salary_text(row: dict) -> str:
    lo, hi = clean(row.get("min_amount")), clean(row.get("max_amount"))
    if not lo and not hi:
        return ""
    cur = clean(row.get("currency")) or ""
    sym = {"EUR": "€", "GBP": "£", "USD": "$", "CHF": "CHF "}.get(cur, cur + " " if cur else "")

    def fmt(x):
        try:
            return f"{float(x):,.0f}"
        except ValueError:
            return x

    amount = f"{fmt(lo)}–{fmt(hi)}" if lo and hi and lo != hi else fmt(lo or hi)
    interval = INTERVAL_FA.get(clean(row.get("interval")).lower(), "")
    return f"{sym}{amount}" + (f" ({interval})" if interval else "")


def row_to_job(row: dict, site: str, country_hint: str) -> Job | None:
    title = clean(row.get("title"))
    url = clean(row.get("job_url"))
    if not title or not url:
        return None
    location = clean(row.get("location"))
    country = country_hint or country_from_location(location)
    posted = row.get("date_posted")
    posted = posted.isoformat() if hasattr(posted, "isoformat") else clean(posted)
    remote = str(row.get("is_remote")).strip().lower() in ("true", "1")  # NaN/None -> False
    return Job(
        id=clean(row.get("id")) or norm_key(site, url),
        site=site,
        title=title,
        company=clean(row.get("company")) or "—",
        location=location,
        country=country,
        url=url,
        url_direct=clean(row.get("job_url_direct")),
        date_posted=posted[:10],
        is_remote=remote,
        salary=salary_text(row) or clean(row.get("salary_text")),
        description=clean(row.get("description")),
    )


# ------------------------------------------------------------------ classification
class Classifier:
    def __init__(self, cfg: dict):
        self.categories = []
        for key, c in (cfg.get("categories") or {}).items():
            rx = word_regex(c.get("title_keywords", []), prefix=True)
            if rx:
                self.categories.append((key, c.get("label", key), rx))
        self.exclude = word_regex(cfg.get("exclude_title_keywords", []), prefix=False)
        self.allowed_langs = set(cfg.get("allowed_posting_languages") or [])
        self.include_phd = bool(cfg.get("include_phd", True))
        self.labels = {k: lbl for k, lbl, _ in self.categories}

    def classify(self, job: Job, raw_job_type: str = "") -> str | None:
        """Fill category/kind/lang on the job. Returns a drop reason, or None if kept."""
        t = job.title.lower()
        if self.exclude and self.exclude.search(t):
            return "excluded_title"
        for key, _lbl, rx in self.categories:
            if rx.search(t):
                job.category = key
                break
        else:
            return "no_category"
        if PHD_RE.search(t):
            job.kind = "phd"
        elif INTERNSHIP_RE.search(t) or "internship" in raw_job_type.lower():
            job.kind = "internship"
        else:
            job.kind = "job"
            job.junior = bool(JUNIOR_RE.search(t))
        if job.kind == "phd" and not self.include_phd:
            return "phd_disabled"
        job.lang = detect_language(job.title + "\n" + job.description)
        if self.allowed_langs and job.lang not in self.allowed_langs:
            return "posting_language"
        job.req_langs = required_languages(job.description)
        return None


# ------------------------------------------------------------------ scraping
class Scraper:
    def __init__(self, cfg: dict, hours: int, proxies: list[str] | None):
        self.cfg = cfg
        self.hours = hours
        self.proxies = proxies
        self.lock = threading.Lock()
        self.rows: list[tuple[dict, str, str]] = []  # (row, site, country_hint)
        self.errors: dict[str, int] = {"indeed": 0, "linkedin": 0}
        self.calls: dict[str, int] = {"indeed": 0, "linkedin": 0}
        self.linkedin_blocked = False
        self.deadline = time.time() + 60 * float(cfg.get("max_search_minutes", 12))

    def out_of_time(self) -> bool:
        return time.time() > self.deadline

    def snapshot(self) -> list[tuple[dict, str, str]]:
        with self.lock:
            return list(self.rows)

    def _scrape(self, **kwargs):
        from jobspy import scrape_jobs  # imported lazily so --test-telegram works without it

        if self.proxies:
            kwargs["proxies"] = self.proxies
        try:
            df = scrape_jobs(verbose=0, description_format="markdown", **kwargs)
            err = "; ".join(f"{k}: {v}" for k, v in (df.attrs.get("errors") or {}).items())
            return df, err
        except Exception as e:  # network errors, parsing errors, blocks
            return None, f"{type(e).__name__}: {e}"

    def _add(self, df, site: str, country_hint: str):
        if df is None or df.empty:
            return 0
        recs = df.to_dict("records")
        with self.lock:
            self.rows.extend((r, site, country_hint) for r in recs)
        return len(recs)

    def run_indeed(self, countries: list[str]):
        scfg = self.cfg["sites"]["indeed"]
        extra = self.cfg.get("extra_queries") or {}
        for country in countries:
            for q in list(self.cfg["queries"]) + list(extra.get(country, [])):
                if self.out_of_time():
                    log.warning("indeed: time budget used up — stopping")
                    return
                self.calls["indeed"] += 1
                df, err = self._scrape(site_name=["indeed"], search_term=q, country_indeed=country,
                                       results_wanted=scfg.get("results_per_query", 40), hours_old=self.hours)
                n = self._add(df, "indeed", country)
                if err:
                    self.errors["indeed"] += 1
                    log.warning("indeed %-14s | %s | %s", country, q[:45], err[:160])
                else:
                    log.info("indeed %-14s | %3d | %s", country, n, q[:60])
                time.sleep(scfg.get("delay_seconds", 1.5) + random.uniform(0, 1))

    def run_linkedin(self):
        scfg = self.cfg["sites"]["linkedin"]
        base_delay = scfg.get("delay_seconds", 15)
        max_blocks = int(scfg.get("max_blocks", 2))
        blocks = 0
        for loc in scfg.get("locations", ["European Union"]):
            for q in self.cfg["queries"]:
                if self.out_of_time():
                    log.warning("linkedin: time budget used up — stopping")
                    return
                if blocks >= max_blocks:
                    self.linkedin_blocked = True
                    log.warning("linkedin: blocked %d times — stopping LinkedIn for today", blocks)
                    return
                kwargs = dict(site_name=["linkedin"], search_term=q, location=loc,
                              results_wanted=scfg.get("results_per_query", 40), hours_old=self.hours,
                              fetch_description=bool(scfg.get("fetch_description", False)))
                self.calls["linkedin"] += 1
                df, err = self._scrape(**kwargs)
                if err and "429" in err and not self.out_of_time():
                    self._add(df, "linkedin", "")  # keep whatever came before the block
                    log.warning("linkedin 429 — waiting 60 s and retrying once")
                    time.sleep(60)
                    df, err = self._scrape(**kwargs)
                n = self._add(df, "linkedin", "")
                if err:
                    self.errors["linkedin"] += 1
                    blocks += 1 if "429" in err else 0
                    log.warning("linkedin %-14s | %s | %s", loc, q[:45], err[:160])
                else:
                    log.info("linkedin %-14s | %3d | %s", loc, n, q[:60])
                time.sleep(base_delay + random.uniform(0, 5))

    def run(self, sites: list[str], countries: list[str]):
        ex = ThreadPoolExecutor(max_workers=2)
        futures = []
        if "indeed" in sites and self.cfg["sites"]["indeed"].get("enabled", True):
            futures.append(ex.submit(self.run_indeed, countries))
        if "linkedin" in sites and self.cfg["sites"]["linkedin"].get("enabled", True):
            futures.append(ex.submit(self.run_linkedin))
        for f in futures:
            try:
                f.result(timeout=max(5, self.deadline - time.time()) + 90)
            except Exception as e:  # a hung or crashed search must never block the daily report
                log.warning("search thread stopped waiting: %s", type(e).__name__)
        ex.shutdown(wait=False, cancel_futures=True)
        # LinkedIn returned nothing at all and had errors -> treat as blocked
        if self.calls["linkedin"] and self.errors["linkedin"] >= self.calls["linkedin"]:
            self.linkedin_blocked = True



# ------------------------------------------------------------------ e-mail (LinkedIn job alerts)
LI_VIEW_RE = re.compile(r"View job:\s*(https?://\S*linkedin\.com/\S*?/jobs/view/(\d+)\S*)", re.I)
MAIL_NOISE_RE = re.compile(
    r"actively hiring|actively recruiting|apply with|easy apply|early applicant|alum|connection|promoted|"
    r"applicants|is hiring|you may be a fit|based on your alert|new jobs from|jobs similar to|top choice|"
    r"see all jobs|view all jobs|recommendations based|expand your search|^hi \w+,?$|^jobs$|^\W*$",
    re.I,
)
SALARY_RE = re.compile(r"[€$£]\s?\d|\d\s?[kK]?\s?[€$£]|/year|/yr|/month|/hour", re.I)


def parse_linkedin_email(text: str, received: str = "") -> list[dict]:
    """Extract jobs from a LinkedIn alert e-mail (plain-text part).

    Each job looks like:  Title / Company / Location / [extra lines] / View job: <url>
    """
    rows, buf = [], []
    for raw in text.splitlines():
        line = raw.strip()
        m = LI_VIEW_RE.search(line)
        if m:
            job_id = m.group(2)
            salary = ""
            clean_lines = []
            for b in buf:
                if SALARY_RE.search(b) and len(b) < 40:
                    salary = salary or b
                elif not MAIL_NOISE_RE.search(b):
                    clean_lines.append(b)
            if len(clean_lines) >= 2:
                last = clean_lines[-3:] if len(clean_lines) >= 3 else clean_lines + [""]
                title, company, location = last[0], last[1], last[2]
                rows.append({
                    "id": f"li-{job_id}",
                    "title": html.unescape(title),
                    "company": html.unescape(company),
                    "location": html.unescape(location),
                    "job_url": f"https://www.linkedin.com/jobs/view/{job_id}/",
                    "date_posted": received,
                    "salary_text": salary,
                })
            buf = []
            continue
        if "http" in line or line.startswith("---") or "<" in line:
            buf = []  # a link / separator / html line ends the previous block
            continue
        if line:
            buf.append(line)
    return rows


def fetch_mail_rows(cfg: dict) -> tuple[list[tuple[dict, str, str]], str]:
    """Read recent LinkedIn alert e-mails over IMAP. Returns (rows, error)."""
    import email
    import imaplib
    from email.utils import parsedate_to_datetime

    mcfg = cfg.get("mail") or {}
    user = os.environ.get("GMAIL_ADDRESS", "").strip()
    pwd = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    if not mcfg.get("enabled", True):
        return [], ""
    if not user or not pwd:
        return [], "no_credentials"
    senders = mcfg.get("senders") or ["jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com"]
    days = int(mcfg.get("lookback_days", 2))
    query = "(" + " OR ".join(f"from:{s}" for s in senders) + f") newer_than:{days}d"
    rows: list[tuple[dict, str, str]] = []
    try:
        imap = imaplib.IMAP4_SSL(mcfg.get("imap_host", "imap.gmail.com"), timeout=60)
        imap.login(user, pwd)
        imap.select(mcfg.get("folder", "INBOX"), readonly=True)
        typ, data = imap.search(None, "X-GM-RAW", f'"{query}"')
        ids = data[0].split() if typ == "OK" and data and data[0] else []
        log.info("mail: %d alert e-mails in the last %d days", len(ids), days)
        for mid in ids[-int(mcfg.get("max_emails", 80)):]:
            typ, msg_data = imap.fetch(mid, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            try:
                received = parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except Exception:
                received = ""
            text = ""
            for part in msg.walk():
                if part.get_content_type() == "text/plain":
                    payload = part.get_payload(decode=True) or b""
                    text += payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            for r in parse_linkedin_email(text, received):
                rows.append((r, "linkedin_mail", ""))
        imap.logout()
    except Exception as e:  # wrong password, IMAP off, network…
        return rows, f"{type(e).__name__}: {e}"
    return rows, ""


# ------------------------------------------------------------------ seen store
class SeenStore:
    def __init__(self, path: Path, keep_days: int):
        self.path = path
        self.keep_days = keep_days
        self.data: dict[str, str] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                log.warning("seen.json is corrupted — starting fresh")

    def has(self, job: Job) -> bool:
        return job.id in self.data or job.tc_key in self.data

    def add(self, job: Job):
        today = date.today().isoformat()
        self.data[job.id] = today
        self.data[job.tc_key] = today

    def save(self):
        cutoff = (date.today() - timedelta(days=self.keep_days)).isoformat()
        self.data = {k: v for k, v in self.data.items() if v >= cutoff}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")


# ------------------------------------------------------------------ telegram
class Telegram:
    API = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, token: str, chat_ids: list[str], dry_run: bool):
        self.token = token
        self.chat_ids = chat_ids
        self.dry_run = dry_run

    def _call(self, method: str, json_body=None, data=None, files=None) -> dict | None:
        url = self.API.format(token=self.token, method=method)
        for attempt in range(5):
            try:
                r = requests.post(url, json=json_body, data=data, files=files, timeout=40)
            except requests.RequestException as e:
                log.warning("telegram %s network error: %s", method, e)
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 429:
                wait = (r.json().get("parameters") or {}).get("retry_after", 5)
                time.sleep(int(wait) + 1)
                continue
            if not r.ok:
                log.error("telegram %s failed %s: %s", method, r.status_code, r.text[:300])
                return {"ok": False, "status": r.status_code, "text": r.text}
            return r.json()
        return None

    def send(self, text: str, buttons: list[tuple[str, str]] | None = None):
        if self.dry_run:
            print("\n" + text + ("\n" + "  ".join(f"[{t}] -> {u}" for t, u in buttons) if buttons else ""))
            return
        for chat in self.chat_ids:
            body = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
            if buttons:
                body["reply_markup"] = {"inline_keyboard": [[{"text": t, "url": u} for t, u in buttons]]}
            res = self._call("sendMessage", json_body=body)
            if res and not res.get("ok") and buttons:  # e.g. a URL Telegram dislikes -> resend without buttons
                body.pop("reply_markup", None)
                self._call("sendMessage", json_body=body)
            time.sleep(1.1)

    def send_file(self, path: Path, caption: str):
        if self.dry_run:
            print(f"\n[file] {path.name} — {caption}")
            return
        for chat in self.chat_ids:
            with open(path, "rb") as fh:
                self._call("sendDocument", data={"chat_id": chat, "caption": caption, "parse_mode": "HTML"},
                           files={"document": (path.name, fh, "text/csv")})
            time.sleep(1.1)


# ------------------------------------------------------------------ formatting
KIND_FA = {"internship": ("🎓", "کارآموزی"), "phd": ("📚", "PhD"), "job": ("💼", "کار")}
SITE_FA = {"indeed": "Indeed", "linkedin": "LinkedIn", "linkedin_mail": "LinkedIn (ایمیل)"}
LINE = "━━━━━━━━━━━━━━━"


def e(s: str) -> str:
    return html.escape(s or "", quote=False)


def country_text(key: str) -> str:
    if key in COUNTRIES:
        fa, flag, _ = COUNTRIES[key]
        return f"{flag} {fa}"
    return ""


def format_job(job: Job, labels: dict[str, str]) -> tuple[str, list[tuple[str, str]]]:
    emoji, kind = KIND_FA[job.kind]
    if job.kind == "job" and job.junior:
        kind += " (جونیور)"
    loc = job.location
    ctext = country_text(job.country)
    lines = [
        f"{emoji} <b>{kind}</b>  |  {e(labels.get(job.category, job.category))}",
        LINE,
        f"📌 <b>عنوان:</b> {e(job.title)}",
        f"🏢 <b>شرکت:</b> {e(job.company)}",
        f"📍 <b>محل:</b> {e(loc)}" + (f"  {ctext}" if ctext else ""),
    ]
    if job.is_remote:
        lines.append("🏠 <b>دورکاری:</b> بله")
    if job.lang != "unknown":
        lines.append(f"🗣 <b>زبان آگهی:</b> {LANG_FA.get(job.lang, job.lang)}")
    if job.req_langs:
        lines.append(f"⚠️ <b>زبان لازم (احتمالی):</b> {'، '.join(job.req_langs)}")
    if job.salary:
        lines.append(f"💶 <b>حقوق:</b> {e(job.salary)}")
    date_label = "تاریخ ایمیل" if job.site == "linkedin_mail" else "تاریخ انتشار"
    lines.append(f"📅 <b>{date_label}:</b> {e(job.date_posted) or '—'}")
    lines.append(f"🔎 <b>منبع:</b> {SITE_FA.get(job.site, job.site)}")
    apply_url = job.url_direct if job.url_direct.startswith("http") else job.url
    lines.append(f'🔗 <b>لینک اپلای:</b> <a href="{html.escape(apply_url, quote=True)}">باز کردن</a>')

    buttons = [("✅ اپلای", apply_url)]
    if apply_url != job.url and job.url.startswith("http"):
        buttons.append((f"🔎 آگهی در {SITE_FA.get(job.site, job.site)}", job.url))
    return "\n".join(lines), buttons


def format_summary(jobs: list[Job], labels: dict[str, str], today: str, notes: list[str],
                   title: str = "📬 <b>گزارش روزانه فرصت‌های شغلی</b>") -> str:
    lines = [title, f"📅 {today}", LINE]
    if not jobs:
        lines.append("امروز فرصت جدیدی پیدا نشد. 🙂")
    else:
        kinds = {k: sum(1 for j in jobs if j.kind == k) for k in KIND_FA}
        lines.append(f"🆕 <b>فرصت جدید:</b> {len(jobs)}")
        lines.append(" | ".join(f"{KIND_FA[k][0]} {KIND_FA[k][1]}: {n}" for k, n in kinds.items() if n))
        lines.append("")
        for key, label in labels.items():
            n = sum(1 for j in jobs if j.category == key)
            if n:
                lines.append(f"{e(label)}: {n}")
        by_country: dict[str, int] = {}
        for j in jobs:
            by_country[j.country or "?"] = by_country.get(j.country or "?", 0) + 1
        top = [(c, n) for c, n in sorted(by_country.items(), key=lambda kv: -kv[1]) if c in COUNTRIES]
        if top:
            lines.append("")
            lines.append("🗺 " + " · ".join(f"{COUNTRIES[c][1]} {n}" for c, n in top))
    if notes:
        lines.append(LINE)
        lines.extend(notes)
    return "\n".join(lines)


def write_csv(jobs: list[Job], labels: dict[str, str], path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["Type", "Category", "Title", "Company", "Location", "Country", "Posting language",
                    "Language required", "Salary", "Posted", "Source", "Apply link", "Job page"])
        for j in jobs:
            w.writerow([KIND_FA[j.kind][1], labels.get(j.category, j.category), j.title, j.company, j.location,
                        j.country, j.lang, " / ".join(j.req_langs), j.salary, j.date_posted, j.site,
                        j.url_direct or j.url, j.url])


# ------------------------------------------------------------------ main
def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def sort_jobs(jobs: list[Job], priority: list[str]) -> list[Job]:
    kind_order = {"internship": 0, "job": 1, "phd": 2}
    prio = {c: i for i, c in enumerate(priority)}

    def key(j: Job):
        return (kind_order.get(j.kind, 9), prio.get(j.country, len(prio)), j.category,
                "".join(chr(255 - ord(c)) for c in (j.date_posted or "0000-00-00")))  # newest first

    return sorted(jobs, key=key)


def main() -> int:
    ap = argparse.ArgumentParser(description="Daily European job hunter -> Telegram")
    ap.add_argument("--dry-run", action="store_true", help="print messages, send nothing, remember nothing")
    ap.add_argument("--test-telegram", action="store_true", help="send one test message and exit")
    ap.add_argument("--countries", help="comma list to override indeed_countries (for testing)")
    ap.add_argument("--sites", default="indeed,linkedin", help="comma list: indeed,linkedin")
    ap.add_argument("--hours", type=int, help="override hours_old")
    ap.add_argument("--mail-only", action="store_true", help="only read LinkedIn alert e-mails (quick run)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_ids = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    if not args.dry_run and (not token or not chat_ids):
        log.error("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or use --dry-run)")
        return 2
    tg = Telegram(token, chat_ids, dry_run=args.dry_run)

    if args.test_telegram:
        tg.send("✅ ربات جاب‌یاب وصل شد! از فردا هر روز فرصت‌های جدید اینجا میاد.",
                [("نمونه دکمه اپلای", "https://www.indeed.com")])
        return 0

    hours = args.hours or int(cfg.get("hours_old", 26))
    countries = [c.strip().lower() for c in (args.countries.split(",") if args.countries else cfg["indeed_countries"])]
    sites = [s.strip().lower() for s in args.sites.split(",")]
    proxies = [p.strip() for p in os.environ.get("JOBSPY_PROXIES", "").split(",") if p.strip()] or None

    t0 = time.time()
    scraper = Scraper(cfg, hours, proxies)
    if not args.mail_only:
        scraper.run(sites, countries)
        log.info("raw rows: %d (calls indeed=%d linkedin=%d, errors %s) in %.0fs",
                 len(scraper.rows), scraper.calls["indeed"], scraper.calls["linkedin"], scraper.errors,
                 time.time() - t0)
    mail_rows, mail_err = fetch_mail_rows(cfg)
    if mail_err:
        log.warning("mail: %s", mail_err[:200])
    log.info("mail: %d jobs found in alert e-mails", len(mail_rows))

    clf = Classifier(cfg)
    seen = SeenStore(SEEN_PATH, int(cfg.get("seen_keep_days", 60)))
    drops: dict[str, int] = {}
    kept: list[Job] = []
    batch_keys: set[str] = set()
    for row, site, hint in mail_rows + scraper.snapshot():  # e-mail first: it carries the cleanest links
        job = row_to_job(row, site, hint)
        if job is None:
            drops["broken"] = drops.get("broken", 0) + 1
            continue
        if job.id in batch_keys or job.tc_key in batch_keys:
            drops["duplicate"] = drops.get("duplicate", 0) + 1
            continue
        batch_keys.update((job.id, job.tc_key))
        reason = clf.classify(job, clean(row.get("job_type")))
        if reason in ("no_category", "posting_language") and site == "linkedin_mail" \
                and not (cfg.get("mail") or {}).get("apply_filters", True):
            reason = None  # your own LinkedIn alerts: keep everything if filters are switched off
            job.category = job.category or "mail"
        if reason is None and seen.has(job):
            reason = "already_sent"
        if reason:
            drops[reason] = drops.get(reason, 0) + 1
            continue
        kept.append(job)
    log.info("kept %d | dropped %s", len(kept), drops)

    jobs = sort_jobs(kept, [c.lower() for c in cfg.get("priority_countries", [])])
    today = datetime.now(ZoneInfo(cfg.get("timezone", "Europe/Rome"))).strftime("%Y-%m-%d")
    max_msgs = int(cfg.get("max_messages", 40))

    notes = []
    if mail_err and mail_err != "no_credentials":
        notes.append("⚠️ ایمیل‌ها خونده نشد (رمز Gmail یا دسترسی رو چک کن).")
    if scraper.linkedin_blocked:
        notes.append("⚠️ لینکدین امروز محدودیت گذاشت؛ ممکنه بخشی از آگهی‌هاش نیومده باشه.")
    if scraper.calls["indeed"] and scraper.errors["indeed"] >= scraper.calls["indeed"]:
        notes.append("⚠️ ایندید امروز جواب نداد.")
    overflow = len(jobs) > max_msgs
    if overflow:
        notes.append(f"📎 {max_msgs} مورد اول همین پایینه؛ لیست کامل هر {len(jobs)} مورد تو فایل CSV پیوست.")

    if args.mail_only:
        if jobs or notes:  # quick e-mail checks stay silent when there's nothing new
            tg.send(format_summary(jobs, clf.labels, today, notes, title="📧 <b>آگهی‌های جدید از ایمیل‌های لینکدین</b>"))
    elif jobs or cfg.get("send_empty_report", True) or notes:
        tg.send(format_summary(jobs, clf.labels, today, notes))

    try:
        for job in jobs[:max_msgs]:
            text, buttons = format_job(job, clf.labels)
            tg.send(text, buttons)
            if not args.dry_run:
                seen.add(job)
        if overflow:
            path = ROOT / "data" / f"jobs_{today}.csv"
            write_csv(jobs, clf.labels, path)
            tg.send_file(path, f"📋 لیست کامل فرصت‌های {today} ({len(jobs)} مورد)")
            if not args.dry_run:
                for job in jobs[max_msgs:]:
                    seen.add(job)
    finally:
        if not args.dry_run:
            seen.save()
    log.info("done in %.0fs", time.time() - t0)
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)  # exit now even if a stuck network request is still hanging in a thread
