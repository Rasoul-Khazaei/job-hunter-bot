#!/usr/bin/env python3
"""
Engineering Jobs — Telegram channel bot
---------------------------------------
Finds engineering jobs, internships and PhD positions (Italy first, then Europe)
on Indeed, LinkedIn and your LinkedIn job-alert e-mails, puts every new one in a
queue, and posts the queue to a Telegram channel a little at a time through the day.

Commands
  python main.py run               scheduled run: if a posting slot (00/06/15/21 Rome) is due,
                                   search everything and post the whole queue (add --force to run anyway)
  python main.py search            search all sources, add new jobs to the queue, then post
  python main.py post              read alert e-mails, add new jobs, post from the queue
  python main.py intro             post the welcome message to the channel and pin it
  python main.py status            show queue size and settings

Useful flags
  --dry-run                        print posts instead of sending; save nothing
  --countries italy,germany        limit the Indeed countries (testing)
  --sites indeed                   indeed / linkedin / both (testing)
  --hours 72                       look further back (testing)

Environment variables
  TELEGRAM_BOT_TOKEN     token from @BotFather
  TELEGRAM_CHANNEL_ID    channel id (-100…) or @username — overrides config.yaml
  GMAIL_ADDRESS, GMAIL_APP_PASSWORD   optional: read LinkedIn job-alert e-mails
  JOBSPY_PROXIES         optional proxies "user:pass@host:port,…" (helps if LinkedIn blocks)
"""
from __future__ import annotations

import argparse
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
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.yaml"
POSTED_PATH = ROOT / "data" / "posted.json"
QUEUE_PATH = ROOT / "data" / "queue.json"
STATE_PATH = ROOT / "data" / "state.json"

log = logging.getLogger("jobbot")

# ------------------------------------------------------------------ countries
# key = Indeed country name -> (display name, flag, hashtag, other spellings seen in locations)
COUNTRIES: dict[str, tuple[str, str, str, list[str]]] = {
    "italy": ("Italy", "🇮🇹", "Italy", ["italia"]),
    "germany": ("Germany", "🇩🇪", "Germany", ["deutschland"]),
    "netherlands": ("Netherlands", "🇳🇱", "Netherlands", ["the netherlands", "nederland"]),
    "belgium": ("Belgium", "🇧🇪", "Belgium", ["belgië", "belgique"]),
    "france": ("France", "🇫🇷", "France", []),
    "spain": ("Spain", "🇪🇸", "Spain", ["españa"]),
    "portugal": ("Portugal", "🇵🇹", "Portugal", []),
    "austria": ("Austria", "🇦🇹", "Austria", ["österreich"]),
    "switzerland": ("Switzerland", "🇨🇭", "Switzerland", ["schweiz", "suisse", "svizzera"]),
    "uk": ("UK", "🇬🇧", "UK", ["united kingdom", "england", "scotland", "wales", "northern ireland", "gb"]),
    "ireland": ("Ireland", "🇮🇪", "Ireland", []),
    "denmark": ("Denmark", "🇩🇰", "Denmark", ["danmark"]),
    "sweden": ("Sweden", "🇸🇪", "Sweden", ["sverige"]),
    "norway": ("Norway", "🇳🇴", "Norway", ["norge"]),
    "finland": ("Finland", "🇫🇮", "Finland", ["suomi"]),
    "luxembourg": ("Luxembourg", "🇱🇺", "Luxembourg", []),
    "poland": ("Poland", "🇵🇱", "Poland", ["polska"]),
    "czech republic": ("Czech Republic", "🇨🇿", "Czechia", ["czechia"]),
    "hungary": ("Hungary", "🇭🇺", "Hungary", []),
    "greece": ("Greece", "🇬🇷", "Greece", []),
    "romania": ("Romania", "🇷🇴", "Romania", []),
    "estonia": ("Estonia", "🇪🇪", "Estonia", []),
    "latvia": ("Latvia", "🇱🇻", "Latvia", []),
    "lithuania": ("Lithuania", "🇱🇹", "Lithuania", []),
    "slovenia": ("Slovenia", "🇸🇮", "Slovenia", []),
    "slovakia": ("Slovakia", "🇸🇰", "Slovakia", []),
    "croatia": ("Croatia", "🇭🇷", "Croatia", []),
    "bulgaria": ("Bulgaria", "🇧🇬", "Bulgaria", []),
    "cyprus": ("Cyprus", "🇨🇾", "Cyprus", []),
    "malta": ("Malta", "🇲🇹", "Malta", []),
    "iceland": ("Iceland", "🇮🇸", "Iceland", []),
}
_COUNTRY_LOOKUP = {k: k for k in COUNTRIES}
for _k, (_n, _f, _h, _aliases) in COUNTRIES.items():
    for _a in _aliases:
        _COUNTRY_LOOKUP[_a] = _k

# Italian cities -> Italy (LinkedIn alert e-mails often give only the city)
ITALIAN_PLACES = {
    "milan", "milano", "turin", "torino", "rome", "roma", "bologna", "florence", "firenze", "naples", "napoli",
    "genoa", "genova", "venice", "venezia", "padua", "padova", "verona", "bergamo", "brescia", "parma",
    "modena", "pisa", "livorno", "trieste", "bari", "palermo", "catania", "trento", "bolzano", "udine",
    "vicenza", "treviso", "novara", "como", "monza", "varese", "pavia", "cuneo", "asti", "alessandria",
    "biella", "ivrea", "pordenone", "ancona", "perugia", "pescara", "cagliari", "lecce", "reggio emilia",
    "piacenza", "cremona", "mantova", "rimini", "ravenna", "ferrara", "lucca", "siena", "arezzo", "viareggio",
    "sesto san giovanni", "ispra", "vigonza", "dalmine", "levico terme", "belluno", "ivrea", "rivoli",
    "moncalieri", "collegno", "grugliasco", "settimo torinese", "orbassano", "chivasso", "pinerolo",
}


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
    if parts and (parts[0] in ITALIAN_PLACES or "metropolitan city of" in low or "provincia di" in low):
        return "italy"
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
PHD_RE = word_regex(["phd", "ph.d", "ph.d.", "doctoral", "doctorate", "doktorand", "doktorandin", "dottorato",
                     "postdoc", "postdoctoral", "post-doc", "research fellow", "assegno di ricerca"], prefix=False)
JUNIOR_RE = word_regex(["junior", "jr", "jr.", "graduate", "entry level", "entry-level", "neolaureato",
                        "neolaureata", "neolaureati"], prefix=False)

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
LANG_NAME = {"en": "English", "de": "German", "fr": "French", "it": "Italian", "es": "Spanish", "nl": "Dutch",
             "pt": "Portuguese", "pl": "Polish", "nordic": "Scandinavian", "unknown": ""}
_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_STOP_SETS = {lang: set(words) for lang, words in STOPWORDS.items()}


def detect_language(text: str) -> str:
    if not text or len(text) < 300:
        return "unknown"
    scores = {lang: 0 for lang in STOPWORDS}
    for t in _TOKEN_RE.findall(text.lower()):
        for lang, s in _STOP_SETS.items():
            if t in s:
                scores[lang] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] >= 8 else "unknown"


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


DEADLINE_RE = re.compile(
    r"(?:application deadline|deadline for applications?|deadline|apply by|apply before|applications? close[sd]?(?: on)?|"
    r"closing date|candidature entro|scadenza(?: candidature| per candidarsi)?|entro e non oltre il|entro il|"
    r"bewerbungsfrist|bewerbungsschluss|date limite)\s*[:\-–]?\s*(?:is\s+|on\s+|the\s+|il\s+|:\s*)?"
    r"(\d{1,2}(?:st|nd|rd|th)?[\s./-]+(?:\d{1,2}|[A-Za-zÀ-ÿ]{3,})[\s./-]+\d{2,4}"
    r"|[A-Za-z]{3,}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{4}-\d{2}-\d{2})",
    re.I,
)


def find_deadline(text: str) -> str:
    m = DEADLINE_RE.search(text or "")
    return re.sub(r"\s+", " ", m.group(1)).strip(" .") if m else ""


def summarize(md: str, limit: int = 450) -> str:
    """Plain-text excerpt of a (markdown) job description."""
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", md or "")
    t = t.replace("\\-", "-").replace("\\", "")
    t = re.sub(r"[*_`#>|]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[: end + 1] if end > limit * 0.5 else cut.rsplit(" ", 1)[0]) + " …"



REQ_HEAD_RE = re.compile(
    r"(requirement|qualification|what you (?:will )?(?:need|bring|have)|what we(?:'| a)re looking for|who you are|"
    r"your profile|about you|you have|skills|must have|essential|we are looking for|profile|"
    r"requisiti|profilo|cosa cerchiamo|competenze|cerchiamo|richiesto|richiesti|"
    r"anforderungen|ihr profil|dein profil|qualifikation|was du mitbringst|was sie mitbringen|"
    r"profil recherché|compétences|requisitos|perfil)", re.I)
STOP_HEAD_RE = re.compile(
    r"(what we offer|we offer|benefits|why join|about us|about the company|offriamo|cosa offriamo|si offre|"
    r"offerta|wir bieten|unser angebot|nous offrons|responsibilit|your tasks|mansioni|attività|aufgaben|"
    r"job description|descrizione|how to apply|location|sede|luogo|salary|retribuzione|contratto|contract)", re.I)
BULLET_RE = re.compile(r"^\s*(?:[*\-•·▪●◦–]|\d+[.)])\s+")
NEEDS_RE = re.compile(
    r"(degree|bachelor|master|phd|laurea|diploma|experience|esperienza|erfahrung|knowledge|conoscenza|"
    r"kenntnisse|english|inglese|italian|italiano|german|deutsch|french|years|anni|skills|proficien|"
    r"licen[cs]e|patente|certif|autocad|revit|bim|python|sql|excel|matlab|solidworks|catia|sap|"
    r"ability|capacità|availability|disponibilità|fluent|background|student|studente|enrolled)", re.I)
FILLER_RE = re.compile(
    r"^(?:you (?:have|hold|are|bring|will have)|you're|we (?:are looking for|seek)|candidates? (?:should|must) have|"
    r"must have|should have|ideally,? you have|a|an|the|possesso di|possesso|ottima|buona|ottime|buone|"
    r"comprovata|pregressa|strong|proven|excellent|good|solid|demonstrated|relevant|at least|"
    r"is|has|can|are|have|typically|ideally|preferably)\s+", re.I)

_TRAILING = {"of", "in", "and", "or", "with", "a", "an", "the", "to", "for", "on", "at", "as", "by", "from",
             "di", "e", "o", "per", "con", "della", "del", "dei", "delle", "in", "nel", "nella", "il", "la",
             "le", "un", "una", "und", "oder", "mit", "im", "der", "die", "das", "von", "zu", "et", "ou", "de",
             "our", "your", "their", "its", "this", "that", "such", "including", "using", "e.g", "like", "both",
             "all", "any", "more", "than", "who", "which", "is", "are", "be", "within", "into", "per"}
SENT_NEED_RE = re.compile(r"(richiest|required|necessar|essential|must have|requisit|is a plus|obbligatori|"
                          r"esperienza|experience|laurea|degree|diploma|patente|inglese|english)", re.I)


def _clean(line):
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
    t = t.replace("\\-", "-").replace("\\", "")
    t = re.sub(r"[*_`#>|]+", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -–:;.,")

def _shorten(item, words=5):
    t = _clean(BULLET_RE.sub("", item))
    for _ in range(3):
        t = FILLER_RE.sub("", t)
    t = re.split(r"[;:(]|\s[–-]\s|, (?:and|e|preferably|preferibilmente|ideally)\b", t)[0].strip(" ,.")
    w = t.split()[:words]
    while w and w[-1].lower().strip(",.") in _TRAILING:
        w.pop()
    t = " ".join(w).strip(" ,.")
    return t[:1].upper() + t[1:] if t else ""

def requirements(md, max_items=4):
    if not md:
        return []
    lines = [l for l in md.splitlines()]
    items, in_req = [], False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        is_bullet = bool(BULLET_RE.match(line))
        plain = _clean(line)
        if not is_bullet and len(plain) < 70 and REQ_HEAD_RE.search(plain) and not STOP_HEAD_RE.search(plain):
            in_req = True
            continue
        if not is_bullet and len(plain) < 70 and STOP_HEAD_RE.search(plain):
            if items: break
            in_req = False
            continue
        if in_req and is_bullet:
            s = _shorten(line)
            if len(s.split()) >= 2:
                items.append(s)
            if len(items) >= max_items:
                break
    if not items:  # no requirements heading: take bullets that sound like requirements
        for raw in lines:
            line = raw.strip()
            if BULLET_RE.match(line) and NEEDS_RE.search(line):
                s = _shorten(line)
                if len(s.split()) >= 2:
                    items.append(s)
            if len(items) >= max_items:
                break
    if not items:  # no bullets at all: short phrases from sentences that state a requirement
        text = _clean(md)
        for sent in re.split(r"(?<=[.!?])\s+", text):
            if SENT_NEED_RE.search(sent) and len(sent) < 220:
                s = _shorten(sent)
                if len(s.split()) >= 2:
                    items.append(s)
            if len(items) >= 3:
                break
    out = []
    for i in items:
        if i.lower() not in (x.lower() for x in out):
            out.append(i)
    return out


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
    queued: str = ""
    summary: str = ""
    deadline: str = ""

    @property
    def tc_key(self) -> str:
        return "tc:" + norm_key(self.title, self.company)

    def to_queue(self) -> dict:
        d = asdict(self)
        d["description"] = ""  # keep the queue file small
        return d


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
    interval = {"yearly": "year", "monthly": "month", "weekly": "week", "daily": "day",
                "hourly": "hour"}.get(clean(row.get("interval")).lower(), "")
    return f"{sym}{amount}" + (f" / {interval}" if interval else "")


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
        title=re.sub(r"\s+", " ", title),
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
        self.fields = []
        for key, f in (cfg.get("fields") or {}).items():
            rx = word_regex(f.get("title_keywords", []), prefix=True)
            if rx:
                self.fields.append((key, rx))
        self.info = cfg.get("fields") or {}
        self.exclude = word_regex(cfg.get("exclude_title_keywords", []), prefix=False)
        self.allowed_langs = set(cfg.get("allowed_posting_languages") or [])
        g = cfg.get("general_jobs") or {}
        self.general_exclude = word_regex(g.get("exclude_title_keywords", []), prefix=False)
        self.general_cities = [c.lower() for c in g.get("only_cities", [])]

    def classify(self, job: Job, raw_job_type: str = "", general: bool = False) -> str | None:
        """Fill category/kind/lang on the job. Returns a drop reason, or None if kept.
        general=True: rows from the general-jobs search; anything that isn't engineering becomes 'general'."""
        t = job.title.lower()
        excluded = bool(self.exclude and self.exclude.search(t))
        if not excluded:
            for key, rx in self.fields:
                if rx.search(t):
                    job.category = key
                    break
        if not job.category:
            if not general:
                return "excluded_title" if excluded else "no_field"
            if self.general_exclude and self.general_exclude.search(t):
                return "excluded_title"
            if self.general_cities and not any(c in job.location.lower() for c in self.general_cities):
                return "general_outside_city"
            job.category = "general"
        if PHD_RE.search(t):
            job.kind = "phd"
        elif INTERNSHIP_RE.search(t) or "internship" in raw_job_type.lower():
            job.kind = "internship"
        else:
            job.kind = "job"
            job.junior = bool(JUNIOR_RE.search(t))
        job.lang = detect_language(job.title + "\n" + job.description)
        if self.allowed_langs and job.lang not in self.allowed_langs:
            return "posting_language"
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
        self.deadline = time.time() + 60 * float(cfg.get("max_search_minutes", 15))

    def out_of_time(self) -> bool:
        return time.time() > self.deadline

    def snapshot(self) -> list[tuple[dict, str, str]]:
        with self.lock:
            return list(self.rows)

    def _scrape(self, **kwargs):
        from jobspy import scrape_jobs  # imported lazily: posting runs don't need it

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

    def _indeed_country(self, country: str):
        scfg = self.cfg["sites"]["indeed"]
        extra = (self.cfg.get("extra_queries") or {}).get(country, [])
        for q in list(self.cfg["queries"]) + list(extra):
            if self.out_of_time():
                return
            with self.lock:
                self.calls["indeed"] += 1
            df, err = self._scrape(site_name=["indeed"], search_term=q, country_indeed=country,
                                   results_wanted=scfg.get("results_per_query", 50), hours_old=self.hours)
            n = self._add(df, "indeed", country)
            if err:
                with self.lock:
                    self.errors["indeed"] += 1
                log.warning("indeed %-14s | %s | %s", country, q[:45], err[:160])
            else:
                log.info("indeed %-14s | %3d | %s", country, n, q[:60])
            time.sleep(scfg.get("delay_seconds", 1.0) + random.uniform(0, 1))

    def run_indeed(self, countries: list[str]):
        workers = int(self.cfg["sites"]["indeed"].get("workers", 3))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            list(ex.map(self._indeed_country, countries))
        if self.out_of_time():
            log.warning("indeed: time budget used up")

    def run_general(self):
        g = self.cfg.get("general_jobs") or {}
        if not g.get("enabled", False):
            return
        for country in g.get("countries", ["italy"]):
            for loc in g.get("locations", [""]):
                for q in g.get("queries", []):
                    if self.out_of_time():
                        log.warning("general: time budget used up")
                        return
                    with self.lock:
                        self.calls["indeed"] += 1
                    kwargs = dict(site_name=["indeed"], search_term=q, country_indeed=country,
                                  results_wanted=g.get("results_per_query", 60), hours_old=self.hours)
                    if loc:
                        kwargs.update(location=loc, distance=g.get("distance_km", 40))
                    df, err = self._scrape(**kwargs)
                    if df is not None and not df.empty:
                        df = df.assign(_general=True)
                    n = self._add(df, "indeed", country)
                    if err:
                        log.warning("general %-10s %-8s | %s | %s", country, loc, q[:40], err[:160])
                    else:
                        log.info("general %-10s %-8s | %3d | %s", country, loc, n, q[:55])
                    time.sleep(1 + random.uniform(0, 1))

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
                              results_wanted=scfg.get("results_per_query", 50), hours_old=self.hours,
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
        ex = ThreadPoolExecutor(max_workers=3)
        futures = []
        if "indeed" in sites and self.cfg["sites"]["indeed"].get("enabled", True):
            futures.append(ex.submit(self.run_indeed, countries))
            futures.append(ex.submit(self.run_general))
        if "linkedin" in sites and self.cfg["sites"]["linkedin"].get("enabled", True):
            futures.append(ex.submit(self.run_linkedin))
        for f in futures:
            try:
                f.result(timeout=max(5, self.deadline - time.time()) + 90)
            except Exception as e:  # a hung or crashed search must never block posting
                log.warning("search thread stopped waiting: %s", type(e).__name__)
        ex.shutdown(wait=False, cancel_futures=True)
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
                rows.append({
                    "id": f"li-{job_id}",
                    "title": html.unescape(last[0]),
                    "company": html.unescape(last[1]),
                    "location": html.unescape(last[2]),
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
    """Read recent LinkedIn alert e-mails over IMAP (read-only). Returns (rows, error)."""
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


# ------------------------------------------------------------------ storage
def _load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("%s is corrupted — starting fresh", path.name)
    return default


class Store:
    """posted.json = jobs already posted (or skipped) ; queue.json = jobs waiting to be posted."""

    def __init__(self, keep_days: int, queue_max_days: int):
        self.keep_days = keep_days
        self.queue_max_days = queue_max_days
        self.posted: dict[str, str] = _load_json(POSTED_PATH, {})
        self.queue: list[dict] = _load_json(QUEUE_PATH, [])
        self._queued_keys = set()
        for q in self.queue:
            self._queued_keys.update((q["id"], "tc:" + norm_key(q["title"], q["company"])))

    def known(self, job: Job) -> bool:
        return (job.id in self.posted or job.tc_key in self.posted
                or job.id in self._queued_keys or job.tc_key in self._queued_keys)

    def enqueue(self, job: Job, today: str):
        job.queued = today
        self.queue.append(job.to_queue())
        self._queued_keys.update((job.id, job.tc_key))

    def mark_posted(self, job: Job, today: str):
        self.posted[job.id] = today
        self.posted[job.tc_key] = today

    def drop_old(self, today: str) -> int:
        cutoff = (date.fromisoformat(today) - timedelta(days=self.queue_max_days)).isoformat()
        before = len(self.queue)
        self.queue = [q for q in self.queue if q.get("queued", today) >= cutoff]
        return before - len(self.queue)

    def save(self):
        cutoff = (date.today() - timedelta(days=self.keep_days)).isoformat()
        self.posted = {k: v for k, v in self.posted.items() if v >= cutoff}
        POSTED_PATH.parent.mkdir(parents=True, exist_ok=True)
        POSTED_PATH.write_text(json.dumps(self.posted, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
        QUEUE_PATH.write_text(json.dumps(self.queue, ensure_ascii=False, indent=0), encoding="utf-8")


# ------------------------------------------------------------------ telegram
class Telegram:
    API = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, token: str, chat_id: str, dry_run: bool, interval: float = 3.5):
        self.token = token
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.interval = interval

    def _call(self, method: str, body: dict) -> dict | None:
        url = self.API.format(token=self.token, method=method)
        for attempt in range(6):
            try:
                r = requests.post(url, json=body, timeout=40)
            except requests.RequestException as e:
                log.warning("telegram %s network error: %s", method, e)
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 429:
                wait = (r.json().get("parameters") or {}).get("retry_after", 5)
                log.info("telegram rate limit — waiting %s s", wait)
                time.sleep(int(wait) + 1)
                continue
            if not r.ok:
                log.error("telegram %s failed %s: %s", method, r.status_code, r.text[:300])
                return {"ok": False, "status": r.status_code, "text": r.text}
            return r.json()
        return None

    def send(self, text: str, buttons: list[tuple[str, str]] | None = None) -> dict | None:
        if self.dry_run:
            print("\n" + text + ("\n" + "  ".join(f"[{t}] -> {u}" for t, u in buttons) if buttons else ""))
            return {"ok": True, "result": {"message_id": 0}}
        body = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True}}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[{"text": t, "url": u} for t, u in buttons]]}
        res = self._call("sendMessage", body)
        if res and not res.get("ok") and buttons:  # a URL Telegram dislikes -> resend without buttons
            body.pop("reply_markup", None)
            res = self._call("sendMessage", body)
        time.sleep(self.interval)
        return res

    def unpin(self, message_id: int):
        if not self.dry_run and message_id:
            self._call("unpinChatMessage", {"chat_id": self.chat_id, "message_id": message_id})

    def pin(self, message_id: int):
        if not self.dry_run:
            self._call("pinChatMessage", {"chat_id": self.chat_id, "message_id": message_id,
                                          "disable_notification": True})


# ------------------------------------------------------------------ formatting
KIND = {"internship": ("🎓", "Internship", "Internship"), "phd": ("📚", "PhD / Research", "PhD"),
        "job": ("💼", "Job", "Job")}
SITE_NAME = {"indeed": "Indeed", "linkedin": "LinkedIn", "linkedin_mail": "LinkedIn"}
DIVIDER = "━━━━━━━━━━━━━━━"
GENERAL_INFO = {"label": "General Jobs", "emoji": "🧰", "hashtag": "GeneralJobs"}
CHANNEL_USERNAME = ""  # set from config.yaml (channel.username) in main()/load_config()


def e(s: str) -> str:
    return html.escape(s or "", quote=False)


def nice_date(iso: str) -> str:
    try:
        return date.fromisoformat(iso[:10]).strftime("%d %b %Y")
    except ValueError:
        return iso


def format_post(job: Job, fields: dict) -> tuple[str, list[tuple[str, str]]]:
    f = GENERAL_INFO if job.category == "general" else fields.get(job.category, {})
    loc = job.location
    flag = ""
    if job.country in COUNTRIES:
        name, flag, _, aliases = COUNTRIES[job.country]
        for n in [name] + aliases + (["UK"] if job.country == "uk" else []):  # country shown as a flag only
            loc = re.sub(rf",?\s*\b{re.escape(n)}\b\s*$", "", loc, flags=re.I).strip(" ,")
    apply_url = job.url_direct if job.url_direct.startswith("http") else job.url

    title = f"{f.get('emoji', '🔧')} <b>{e(f.get('label', job.category).upper())}</b>"
    if job.kind in ("internship", "phd"):
        title += f"  ·  {KIND[job.kind][0]} {KIND[job.kind][1]}"
    who = [f"📍 {e(loc) or 'Remote'} {flag}".rstrip(), f"💼 <b>{e(job.title)}</b>", f"🏢 {e(job.company)}"]

    blocks = [title, "\n".join(who)]
    reqs = [r for r in (job.summary or "").split("\n") if r.strip()]
    if reqs:
        blocks.append("✅ <b>Requirements</b>\n" + "\n".join(f"• {e(r)}" for r in reqs))
    facts = []
    if job.date_posted:
        facts.append(f"📅 Posted: {nice_date(job.date_posted)}")
    if job.deadline:
        facts.append(f"⏳ Deadline: {e(job.deadline)}")
    if job.salary:
        facts.append(f"💶 Salary: {e(job.salary)}")
    if job.lang != "unknown":
        facts.append(f"Language: {LANG_NAME.get(job.lang, job.lang)}")
    if job.is_remote:
        facts.append("🏠 Remote")
    if facts:
        blocks.append("\n".join(facts))
    blocks.append(f'🔗 <a href="{html.escape(apply_url, quote=True)}"><b>APPLY HERE</b></a>')

    blocks.append("🤝 <i>Not for you? Share it with a friend who needs it!</i>")
    tags = [f"#{f.get('hashtag', job.category)}"]
    if job.country in COUNTRIES:
        tags.append(f"#{COUNTRIES[job.country][2]}")
    if job.kind in ("internship", "phd"):
        tags.append(f"#{KIND[job.kind][2]}")
    footer = " ".join(tags) + "\n" + DIVIDER
    username = (CHANNEL_USERNAME or "").lstrip("@")
    if username:
        footer += f"\n📢 Join us: @{username}"
    blocks.append(footer)

    buttons = [("✅ Apply now", apply_url)]
    if apply_url != job.url and job.url.startswith("http"):
        buttons.append(("🔎 View on Indeed", job.url))
    return "\n\n".join(blocks), buttons


def post_job(tg: "Telegram", cfg: dict, job: Job, fields: dict) -> dict | None:
    """Send one job post, then add a 'Share' button that opens Telegram's share sheet for this post."""
    from urllib.parse import quote

    text, buttons = format_post(job, fields)
    res = tg.send(text, buttons)
    if res and res.get("ok") and not tg.dry_run:
        mid = res["result"]["message_id"]
        share = ("https://t.me/share/url?url=" + quote(message_link(cfg, mid), safe="")
                 + "&text=" + quote(f"{job.title} — {job.company}", safe=""))
        rows = [[{"text": t, "url": u} for t, u in buttons[:1]],
                [{"text": "📤 Share with a friend", "url": share}]]
        if len(buttons) > 1:
            rows[0].append({"text": buttons[1][0], "url": buttons[1][1]})
        tg._call("editMessageReplyMarkup", {"chat_id": tg.chat_id, "message_id": mid,
                                            "reply_markup": {"inline_keyboard": rows}})
    return res


def format_intro(cfg: dict) -> str:
    ch = cfg.get("channel") or {}
    lines = [
        f"👷 <b>{e(ch.get('name', 'Engineering Jobs')).upper()}</b>",
        "",
        "Made for engineering students and graduates: Bachelor's, Master's and PhD.",
        "",
        "📂 <b>Fields we cover</b>",
    ]
    fields = cfg.get("fields") or {}
    order = [k for k in (ch.get("intro_order") or []) if k in fields] + \
            [k for k in fields if k not in (ch.get("intro_order") or [])]
    for f in (fields[k] for k in order):
        lines.append(f"{f.get('emoji', '🔧')} {e(f.get('label', ''))} — #{f.get('hashtag', '')}")
    if (cfg.get("general_jobs") or {}).get("enabled"):
        g = GENERAL_INFO
        lines += ["", f"➕ Plus {g['emoji']} <b>{g['label']}</b> in Italy (part-time, hospitality, retail, "
                      f"logistics, customer service…) — #{g['hashtag']}"]
    lines += [
        "",
        "🎓 #Internship    💼 #Job    📚 #PhD",
        "",
        "🔎 Tap a hashtag to see only your field.",
        "🔔 Turn on notifications so you never miss a deadline.",
        "",
        DIVIDER,
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ queue logic
def field_order(cfg: dict) -> list[str]:
    fields = cfg.get("fields") or {}
    order = [k for k in ((cfg.get("channel") or {}).get("intro_order") or []) if k in fields]
    order += [k for k in fields if k not in order]
    return order + ["general"]


def field_info(cfg: dict, key: str) -> dict:
    return GENERAL_INFO if key == "general" else (cfg.get("fields") or {}).get(key, {})


def group_batch(queue: list[dict], n: int, order: list[str], priority: list[str]) -> list[tuple[str, list[dict]]]:
    """Group queued jobs by field (in channel order). Inside a field: priority countries first,
    then internships, jobs, PhD; newest first. At most n jobs in total."""
    kind_order = {"internship": 0, "job": 1, "phd": 2}
    prio = {c: i for i, c in enumerate(priority)}

    def key(q):
        return (prio.get(q.get("country"), len(prio)), q.get("country") or "zz", kind_order.get(q.get("kind"), 9),
                "".join(chr(255 - ord(c)) for c in (q.get("date_posted") or "0000-00-00")))

    groups: dict[str, list[dict]] = {}
    for q in queue:
        groups.setdefault(q.get("category", ""), []).append(q)
    out, total = [], 0
    for f in order + [f for f in groups if f not in order]:
        jobs = sorted(groups.get(f, []), key=key)[: max(0, n - total)]
        if jobs:
            out.append((f, jobs))
            total += len(jobs)
    return out


def message_link(cfg: dict, message_id: int) -> str:
    ch = cfg.get("channel") or {}
    if ch.get("username"):
        return f"https://t.me/{ch['username']}/{message_id}"
    cid = str(ch.get("id", "")).replace("-100", "", 1)
    return f"https://t.me/c/{cid}/{message_id}"


def format_section(info: dict, count: int) -> str:
    em = info.get("emoji", "🔧")
    noun = "job" if count == 1 else "jobs"
    return f"{em} <b>{e(info.get('label', '').upper())}</b> · {count} new {noun} ⬇️"


def format_index(cfg: dict, groups: list[tuple[str, list[dict]]], links: dict[str, int], when: str,
                 next_slot: str) -> str:
    total = sum(len(j) for _, j in groups)
    lines = [f"📋 <b>NEW JOBS — {e(when)}</b>", f"{total} new jobs in this update. Tap a field to jump to it 👇", ""]
    for f, jobs in groups:
        info = field_info(cfg, f)
        label = e(info.get("label", f))
        if f in links:
            label = f'<a href="{html.escape(message_link(cfg, links[f]), quote=True)}">{label}</a>'
        lines.append(f"{info.get('emoji', '🔧')} {label} — {len(jobs)}   #{info.get('hashtag', '')}")
    by_country: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for _, jobs in groups:
        for q in jobs:
            by_country[q.get("country") or ""] = by_country.get(q.get("country") or "", 0) + 1
            by_kind[q.get("kind", "job")] = by_kind.get(q.get("kind", "job"), 0) + 1
    countries = [(c, n) for c, n in sorted(by_country.items(), key=lambda kv: -kv[1]) if c in COUNTRIES]
    if countries:
        lines += ["", "🌍 <b>By country</b>",
                  "   ".join(f"{COUNTRIES[c][1]} #{COUNTRIES[c][2]} {n}" for c, n in countries)]
    kinds = [f"{KIND[k][0]} #{KIND[k][2]} {by_kind[k]}" for k in ("internship", "job", "phd") if by_kind.get(k)]
    if kinds:
        lines += ["", "   ".join(kinds)]
    lines += ["", DIVIDER, f"🔔 Next update: {next_slot} (Italy time)"]
    return "\n".join(lines)


def next_slot_label(cfg: dict, tz: ZoneInfo) -> str:
    slots = sorted((cfg.get("schedule") or {}).get("slots") or ["00:00", "06:00", "15:00", "21:00"])
    now = datetime.now(tz).strftime("%H:%M")
    later = [x for x in slots if x > now]
    return later[0] if later else slots[0]


def collect(rows, clf: Classifier, store: Store, today: str) -> tuple[list[Job], dict[str, int]]:
    drops: dict[str, int] = {}
    new: list[Job] = []
    batch_keys: set[str] = set()
    for row, site, hint in rows:
        job = row_to_job(row, site, hint)
        if job is None:
            drops["broken"] = drops.get("broken", 0) + 1
            continue
        if job.id in batch_keys or job.tc_key in batch_keys:
            drops["duplicate"] = drops.get("duplicate", 0) + 1
            continue
        batch_keys.update((job.id, job.tc_key))
        reason = clf.classify(job, clean(row.get("job_type")), general=str(row.get("_general")) == "True")
        if reason is None and store.known(job):
            reason = "already_known"
        if reason:
            drops[reason] = drops.get(reason, 0) + 1
            continue
        job.summary = "\n".join(requirements(job.description))
        job.deadline = find_deadline(job.description)
        new.append(job)
    return new, drops


# ------------------------------------------------------------------ schedule
def due_slot(cfg: dict, tz: ZoneInfo) -> str:
    """Return the id of the posting slot that is due now (and not done yet), else ''.
    GitHub starts scheduled runs late sometimes, so a slot stays valid for a few hours."""
    sch = cfg.get("schedule") or {}
    slots = sch.get("slots") or ["00:00", "06:00", "15:00", "21:00"]
    tol = timedelta(hours=float(sch.get("late_tolerance_hours", 4)))
    now = datetime.now(tz)
    done = set(_load_json(STATE_PATH, {}).get("done_slots", []))
    best = None
    for day in (now.date() - timedelta(days=1), now.date(), now.date() + timedelta(days=1)):
        for hhmm in slots:
            h, m = (int(x) for x in hhmm.split(":"))
            start = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
            if start - timedelta(minutes=30) <= now <= start + tol:
                best = start  # latest matching slot wins
    if best is None:
        return ""
    sid = best.strftime("%Y-%m-%dT%H:%M")
    return "" if sid in done else sid


def mark_slot_done(slot_id: str):
    state = _load_json(STATE_PATH, {})
    done = [s for s in state.get("done_slots", []) if s >= (date.today() - timedelta(days=3)).isoformat()]
    if slot_id not in done:
        done.append(slot_id)
    state["done_slots"] = done
    STATE_PATH.write_text(json.dumps(state, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ main
def load_config() -> dict:
    global CHANNEL_USERNAME
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    CHANNEL_USERNAME = str((cfg.get("channel") or {}).get("username") or "")
    return cfg


def main() -> int:
    ap = argparse.ArgumentParser(description="Engineering Jobs — Telegram channel bot")
    ap.add_argument("command", nargs="?", default="post", choices=["run", "search", "post", "intro", "status"])
    ap.add_argument("--dry-run", action="store_true", help="print posts, send nothing, save nothing")
    ap.add_argument("--countries", help="comma list to override indeed_countries (testing)")
    ap.add_argument("--sites", default="indeed,linkedin", help="comma list: indeed,linkedin")
    ap.add_argument("--hours", type=int, help="override hours_old")
    ap.add_argument("--max-posts", type=int, help="override posts_per_run (0 = no limit)")
    ap.add_argument("--force", action="store_true", help="'run': ignore the slot schedule")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config()
    ch = cfg.get("channel") or {}
    tz = ZoneInfo(cfg.get("timezone", "Europe/Rome"))
    today = datetime.now(tz).strftime("%Y-%m-%d")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    channel_id = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip() or str(ch.get("id") or "").strip()
    can_post = bool(token and channel_id) or args.dry_run
    tg = Telegram(token, channel_id, dry_run=args.dry_run, interval=float(ch.get("post_interval_seconds", 3.5)))
    store = Store(int(cfg.get("posted_keep_days", 60)), int(ch.get("queue_max_days", 3)))
    fields = cfg.get("fields") or {}

    if args.command == "status":
        by = {}
        for q in store.queue:
            by[q.get("category")] = by.get(q.get("category"), 0) + 1
        print(f"channel: {channel_id or '(not set)'} | queue: {len(store.queue)} | posted keys: {len(store.posted)}")
        print(by)
        return 0

    if args.command == "intro":
        if not can_post:
            log.error("Set TELEGRAM_BOT_TOKEN and the channel id first")
            return 2
        res = tg.send(format_intro(cfg))
        if res and res.get("ok"):
            tg.pin(res["result"]["message_id"])
            if not args.dry_run:
                state = _load_json(STATE_PATH, {})
                state["intro_id"] = res["result"]["message_id"]
                STATE_PATH.write_text(json.dumps(state, indent=1), encoding="utf-8")
            log.info("intro posted and pinned")
        return 0

    slot_id = ""
    if args.command == "run":
        slot_id = due_slot(cfg, tz)
        if not slot_id and not args.force:
            log.info("no posting slot due right now — nothing to do")
            return 0
        slot_id = slot_id or datetime.now(tz).strftime("%Y-%m-%dT%H:%M") + "-manual"
        log.info("running slot %s", slot_id)

    t0 = time.time()
    clf = Classifier(cfg)
    rows: list[tuple[dict, str, str]] = []

    if args.command in ("search", "run"):
        hours = args.hours or int(cfg.get("hours_old", 26))
        countries = [c.strip().lower() for c in
                     (args.countries.split(",") if args.countries else cfg["indeed_countries"])]
        sites = [s.strip().lower() for s in args.sites.split(",")]
        proxies = [p.strip() for p in os.environ.get("JOBSPY_PROXIES", "").split(",") if p.strip()] or None
        scraper = Scraper(cfg, hours, proxies)
        scraper.run(sites, countries)
        rows += scraper.snapshot()
        log.info("search rows: %d (calls indeed=%d linkedin=%d, errors %s) in %.0fs",
                 len(rows), scraper.calls["indeed"], scraper.calls["linkedin"], scraper.errors, time.time() - t0)

    mail_rows, mail_err = fetch_mail_rows(cfg)
    if mail_err:
        log.warning("mail: %s", mail_err[:200])
    log.info("mail: %d jobs found in alert e-mails", len(mail_rows))

    new, drops = collect(mail_rows + rows, clf, store, today)  # e-mail first: cleanest links
    for job in new:
        store.enqueue(job, today)
    dropped_old = store.drop_old(today)
    log.info("new in queue: %d | dropped %s | expired from queue: %d | queue now: %d",
             len(new), drops, dropped_old, len(store.queue))

    if slot_id and not slot_id.endswith("-manual") and not args.dry_run:
        start = datetime.strptime(slot_id, "%Y-%m-%dT%H:%M").replace(tzinfo=tz)
        wait = (start - datetime.now(tz)).total_seconds()
        if 0 < wait < 1800:
            log.info("search done early — waiting %.0f s for the %s slot", wait, slot_id[-5:])
            time.sleep(wait)
    n = args.max_posts if args.max_posts is not None else int(ch.get("posts_per_run", 0))
    n = n if n > 0 else 10 ** 6  # 0 = no limit
    posted = 0
    try:
        if not can_post:
            log.warning("No channel set yet (channel.id in config.yaml) — jobs are kept in the queue")
        else:
            groups = group_batch(store.queue, n, field_order(cfg),
                                 [c.lower() for c in cfg.get("priority_countries", [])])
            limits = cfg.get("daily_limits") or {}
            slot_limits = cfg.get("slot_limits") or {}
            state = _load_json(STATE_PATH, {})
            counts = (state.get("daily_counts") or {}).get(today, {})

            def allowed(f: str) -> int:  # e.g. 1 HSE post a day, 8 general jobs per slot / 30 a day
                a = 10 ** 6
                if f in limits:
                    a = min(a, int(limits[f]) - counts.get(f, 0))
                if f in slot_limits:
                    a = min(a, int(slot_limits[f]))
                return max(0, a)

            groups = [(f, jobs[: allowed(f)]) for f, jobs in groups]
            groups = [(f, jobs) for f, jobs in groups if jobs]
            picked = {id(q) for _, jobs in groups for q in jobs}
            links: dict[str, int] = {}
            for f, jobs in groups:
                head = tg.send(format_section(field_info(cfg, f), len(jobs)))
                if head and head.get("ok"):
                    links[f] = head["result"]["message_id"]
                for q in jobs:
                    job = Job(**{k: q.get(k, "") if k not in ("is_remote", "junior") else bool(q.get(k))
                                 for k in Job.__dataclass_fields__})
                    res = post_job(tg, cfg, job, fields)
                    if res and res.get("ok"):
                        posted += 1
                        store.mark_posted(job, today)
                        counts[f] = counts.get(f, 0) + 1
                    else:  # keep it for the next run
                        picked.discard(id(q))
            if groups:
                when = (datetime.strptime(slot_id[:16], "%Y-%m-%dT%H:%M") if slot_id
                        else datetime.now(tz)).strftime("%d %b %Y · %H:%M")
                res = tg.send(format_index(cfg, groups, links, when, next_slot_label(cfg, tz)))
                if res and res.get("ok") and not args.dry_run:
                    state = _load_json(STATE_PATH, {})
                    state["daily_counts"] = {today: counts}
                    tg.unpin(state.get("last_index_id"))
                    tg.pin(res["result"]["message_id"])
                    state["last_index_id"] = res["result"]["message_id"]
                    STATE_PATH.write_text(json.dumps(state, indent=1), encoding="utf-8")
            store.queue = [q for q in store.queue if id(q) not in picked]
    finally:
        if not args.dry_run:
            store.save()
            if slot_id:
                mark_slot_done(slot_id)
    log.info("posted %d | queue left %d | done in %.0fs", posted, len(store.queue), time.time() - t0)
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)  # exit now even if a stuck network request is still hanging in a thread
