"""Mutual Funds tab: average assets under management (AUM) per scheme, from AMFI's own "Average AUM - Scheme-wise" report.

AMFI publishes it once a quarter (Rs lakh, average over the quarter). One request with mf=0 returns every fund house. Used only to pick the larger
debt and liquid funds for the model portfolio. The result is cached in aum.json next to the NAV store: a fresh copy is fetched at most once every
`max_age_days`, and when AMFI cannot be reached the last good copy is kept.
"""
import json
import re
import urllib.parse
import urllib.request
from datetime import date, datetime

REPORT_URL = "https://portal.amfiindia.com/AUMReport_Rpt_Po.aspx"
_SKIP = re.compile(r"idcw|dividend|payout|reinvest|bonus|income distribution|weekly|monthly|daily|quarterly|fortnight|half", re.I)
_DROP = {"direct", "plan", "growth", "option", "scheme", "regular"}
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def quarters(today=None, n=4):
    """Newest first: [(dtAUM, label)] for the last n calendar quarters, e.g. ("01-Jul-2026", "July - September 2026")."""
    today = today or date.today()
    y, q = today.year, (today.month - 1) // 3
    out = []
    for _ in range(n):
        m0 = q * 3
        out.append((f"01-{_MONTHS[m0][:3]}-{y}", f"{_MONTHS[m0]} - {_MONTHS[m0 + 2]} {y}"))
        q -= 1
        if q < 0:
            q, y = 3, y - 1
    return out


def norm(name):
    """Scheme name -> a key that is the same in AMFI's AUM report and in the NAV file ("... - Direct Plan - Growth Option" and "... Direct - Growth")."""
    t = name.lower().replace("&amp;", "and").replace("&", "and")
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return "".join(w for w in t.split() if w not in _DROP)


def parse(text):
    """AUM report html -> {normalised name: AUM in Rs crore} for Direct plan, Growth option rows only."""
    out = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if len(cells) < 2:
            continue
        name = cells[0]
        if not re.search(r"\bdirect\b", name, re.I) or not re.search(r"growth", name, re.I) or _SKIP.search(name):
            continue
        try:
            lakh = float(cells[1].replace(",", ""))
        except ValueError:
            continue
        out[norm(name)] = out.get(norm(name), 0.0) + lakh / 100.0
    return out


def fetch(today=None, getter=None, timeout=120):
    """Latest quarter that AMFI has published -> (label, parsed map). Raises RuntimeError when nothing usable came back."""
    last = None
    for dt, label in quarters(today):
        try:
            if getter:
                text = getter(dt, label)
            else:
                q = urllib.parse.urlencode({"dtAUM": dt, "mf": 0, "qt": label, "rpt": "scwise"})
                req = urllib.request.Request(f"{REPORT_URL}?{q}", headers={"User-Agent": "Mozilla/5.0"})
                text = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
            m = parse(text)
            if len(m) > 500:                       # an unpublished quarter comes back empty
                return label, m
        except Exception as e:
            last = e
    raise RuntimeError(f"AMFI AUM report not available ({type(last).__name__ if last else 'no data'})")


def refresh(path, today=None, getter=None, max_age_days=25):
    """The cached {"label","got","aum"} (fetched when older than max_age_days), or None when there is nothing at all."""
    today = today or date.today()
    old = None
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if (today - datetime.strptime(old["got"], "%Y-%m-%d").date()).days < max_age_days:
            return old
    except Exception:
        old = None
    try:
        label, m = fetch(today, getter)
    except RuntimeError:
        return old                                 # keep the last good copy
    new = {"label": label, "got": today.isoformat(), "aum": {k: round(v, 1) for k, v in m.items()}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(new, separators=(",", ":")), encoding="utf-8")
    return new
