#!/usr/bin/env python3
"""Tiny pre-check for GitHub Actions (standard library only): is a posting slot due right now?
Prints due=true/false to $GITHUB_OUTPUT so the heavy steps are skipped when nothing is due."""
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

root = Path(__file__).resolve().parent
cfg = (root / "config.yaml").read_text(encoding="utf-8")
slots = re.findall(r'"(\d{2}:\d{2})"', re.search(r"slots:\s*\[([^\]]*)\]", cfg).group(1))
tol = float((re.search(r"late_tolerance_hours:\s*([\d.]+)", cfg) or [0, 4])[1])
tz = ZoneInfo((re.search(r"^timezone:\s*(\S+)", cfg, re.M) or [0, "Europe/Rome"])[1])
try:
    done = set(json.loads((root / "data" / "state.json").read_text()).get("done_slots", []))
except Exception:
    done = set()

now = datetime.now(tz)
best = None
for day in (now.date() - timedelta(days=1), now.date(), now.date() + timedelta(days=1)):
    for hhmm in slots:
        h, m = (int(x) for x in hhmm.split(":"))
        start = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
        if start - timedelta(minutes=30) <= now <= start + timedelta(hours=tol):
            best = start
due = bool(best) and best.strftime("%Y-%m-%dT%H:%M") not in done
print(f"now {now:%H:%M} | slot {best:%H:%M} | due {due}" if best else f"now {now:%H:%M} | no slot window")
if os.environ.get("GITHUB_OUTPUT"):
    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        fh.write(f"due={'true' if due else 'false'}\n")
