"""Mutual Funds tab, step 1: the list of funds, read from AMFI's daily NAV file.

Scope (decided with the owner, 18 Dec 2026): open-ended schemes whose AMFI heading says "Equity Scheme", Direct plan, Growth option, one row per fund.
Debt, hybrid, index funds, ETFs, fund-of-funds, overseas funds and Regular plans are left out. See docs/superpowers/specs/2026-12-18-mutual-funds-design.md.
"""
import re
import urllib.request
from datetime import datetime
from config import AMFI_NAV_URL, MF_MIN_PEERS

# AMFI heading (after the "Equity Scheme(s) - " prefix) -> (key, label, group). Order matters: "Large & Mid" must be tested before "Large".
CATEGORIES = [
    (r"^large\s*&\s*mid", "largemid", "Large & Mid Cap", "Market cap"),
    (r"^large cap", "large", "Large Cap", "Market cap"),
    (r"^mid cap", "mid", "Mid Cap", "Market cap"),
    (r"^small cap", "small", "Small Cap", "Market cap"),
    (r"^flexi cap", "flexi", "Flexi Cap", "Diversified"),
    (r"^multi cap", "multi", "Multi Cap", "Diversified"),
    (r"^focused", "focused", "Focused", "Diversified"),
    (r"^(value|contra)", "valuecontra", "Value & Contra", "Diversified"),
    (r"^dividend yield", "divyield", "Dividend Yield", "Diversified"),
    (r"^elss", "elss", "ELSS (tax saver)", "Tax saving"),
    (r"^(sectoral|thematic)", "thematic", "Sectoral / Thematic", "Sectoral / Thematic"),
]

# Sectoral / Thematic sub-groups by fund name. First match wins, so a theme keyword beats the generic "quant" one
# ("quant Healthcare Fund" is a healthcare fund; "ICICI Prudential Quant Fund" is a Quant & Strategy fund).
SUBS = [
    ("ESG", r"esg|sustainab|responsible"),
    ("Banking & Financial", r"bank|financ|bfsi"),
    ("Pharma & Healthcare", r"pharma|health|medic"),
    ("IT & Technology", r"\bit\b|technolog|\btech\b|teck|digital"),
    ("PSU", r"\bpsu\b|public sector"),
    ("Infrastructure", r"infra|capex|real estate|housing|construction"),
    ("Consumption", r"consum|fmcg|retail|lifestyle"),
    ("Energy & Commodities", r"energy|power|\boil\b|commodit|resource|metal|mining"),
    ("Manufacturing", r"manufactur|make in india|defen[cs]e|\bauto(motive|mobile)?\b|transportation|logistic"),
    ("Business Cycle & Opportunities", r"business cycle|special situation|opportunit"),
    ("Quant & Strategy", r"\bquant\b|quantamental|momentum|factor|\balpha\b|smart.?beta|low.?volatil|quality"),
]
OTHER_SUB = "Other thematic"

_NOT_GROWTH = re.compile(r"idcw|dividend(?!\s*yield)|payout|reinvest|bonus|income distribution", re.I)
_NOT_ACTIVE = re.compile(r"\bindex\b|\betf\b|segregated|side pocket", re.I)


def _date(s):
    for f in ("%d-%b-%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s.strip(), f).date()
        except ValueError:
            pass
    return None


def parse_navall(text):
    """AMFI's NAVAll.txt -> one dict per scheme line. Heading lines (AMC and category) are carried onto the schemes below them."""
    rows, cat, amc = [], "", ""
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.lower().startswith("scheme code"):
            continue
        if ";" not in ln:
            if ln.startswith(("Open Ended", "Close Ended", "Interval")):
                cat = ln
            else:
                amc = ln
            continue
        p = [x.strip() for x in ln.split(";")]
        if len(p) < 8 or not p[0].isdigit():
            continue
        try:
            nav = float(p[6])
        except ValueError:
            nav = None
        rows.append({"code": int(p[0]), "name": p[3], "plan": p[4], "option": p[5], "nav": nav, "date": _date(p[7]), "cat_raw": cat, "amc": amc})
    return rows


def _heading(cat_raw):
    m = re.search(r"\((.*)\)", cat_raw)
    inner = (m.group(1) if m else cat_raw).strip()
    return re.sub(r"^equity schemes?\s*-\s*", "", inner, flags=re.I).strip() if re.search(r"equity scheme", inner, re.I) else None


def theme_sub(name, amc=None):
    """Sub-group from the fund's name. The fund house's own name is removed first ("Bank of India Flexi Cap" is not a banking fund)."""
    low = name.lower()
    if amc:
        house = re.sub(r"\s*mutual fund\s*$", "", amc, flags=re.I).strip().lower()
        if house and low.startswith(house):
            low = low[len(house):]
    for sub, pat in SUBS:
        if re.search(pat, low):
            return sub
    return OTHER_SUB


def classify(row):
    """In-scope fund -> {"key","label","group","sub"}; anything else -> None."""
    if not row["cat_raw"].startswith("Open Ended"):
        return None
    head = _heading(row["cat_raw"])
    if head is None:
        return None
    name = row["name"]
    if not (row["plan"].lower().startswith("direct") or re.search(r"\bdirect\b", name, re.I)):
        return None
    if _NOT_GROWTH.search(name) or _NOT_GROWTH.search(row["option"]) or _NOT_ACTIVE.search(name):
        return None
    for pat, key, label, group in CATEGORIES:
        if re.search(pat, head, re.I):
            return {"key": key, "label": label, "group": group, "sub": theme_sub(name, row.get("amc")) if key == "thematic" else None}
    return None


def build_universe(text, min_peers=MF_MIN_PEERS):
    """Funds in scope, one dict each: code, name, amc, key, label, group, sub, nav, nav_date. Thematic sub-groups with fewer than
    `min_peers` funds are merged into "Other thematic" so every shown group can actually be ranked."""
    out, seen = [], set()
    for r in parse_navall(text):
        c = classify(r)
        if c is None or r["code"] in seen:
            continue
        seen.add(r["code"])
        out.append({"code": r["code"], "name": r["name"], "amc": r["amc"], **c, "nav": r["nav"], "nav_date": r["date"]})
    counts = {}
    for f in out:
        if f["sub"]:
            counts[f["sub"]] = counts.get(f["sub"], 0) + 1
    for f in out:
        if f["sub"] and f["sub"] != OTHER_SUB and counts[f["sub"]] < min_peers:
            f["sub"] = OTHER_SUB
    return out


def fetch_navall(timeout=60):
    """AMFI's daily file as text. Raises RuntimeError with a plain message when AMFI cannot be reached."""
    last = None
    for _ in range(2):
        try:
            req = urllib.request.Request(AMFI_NAV_URL, headers={"User-Agent": "Mozilla/5.0"})
            return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore")
        except Exception as e:                      # one retry, then a clear message
            last = e
    raise RuntimeError(f"AMFI NAV file not reachable ({type(last).__name__})")


# ---- every open-ended scheme, all categories and both plans, for the rolling return screener ----
_GROUP_ORDER = ["Equity", "Index", "Hybrid", "Debt", "Solution Oriented", "ETF", "Fund of Funds", "Other"]
SCHEME_STALE_DAYS = 45


# AMFI's file carries old and new headings for the same kind of fund; these fold them into one name each
_GROUPS = [(r"income|^debt", "Debt"), (r"^equity", "Equity"), (r"^hybrid", "Hybrid"), (r"solution|children|retirement|life cycle", "Solution Oriented"),
           (r"index", "Index"), (r"etf|exchange traded", "ETF"), (r"fund of funds", "Fund of Funds")]
_NAMES = [(r"elss", "ELSS Tax Saver"), (r"sectoral.*thematic|^sectoral fund|^thematic", "Sectoral / Thematic"),
          (r"balanced advantage", "Balanced Advantage / Dynamic Asset Allocation"), (r"equity savings", "Equity Savings"),
          (r"multi asset", "Multi Asset Allocation"), (r"banking and psu", "Banking and PSU"), (r"dynamic (bond|term)", "Dynamic Bond"),
          (r"ultra short to short", "Low Duration"), (r"ultra short", "Ultra Short Duration"), (r"medium to long", "Medium to Long Duration"),
          (r"medium (term|duration)", "Medium Duration"), (r"short (term|duration)", "Short Duration"), (r"long (term|duration)", "Long Duration"),
          (r"children", "Children's Fund"), (r"retirement", "Retirement Fund"), (r"life cycle", "Life Cycle")]


def _category(cat_raw):
    m = re.search(r"\((.*)\)\s*$", cat_raw)
    inner = (m.group(1) if m else cat_raw).strip()
    head, _, tail = inner.partition(" - ")
    tail = re.sub(r"\s+", " ", tail or head).strip()
    head = re.sub(r"\s*schemes?\b[\s*]*", " ", head, flags=re.I).strip() or head
    if re.search(r"^other$", head, re.I):                       # "Other - Index Funds / Gold ETF / FoF Domestic"
        head = tail
    group = next((g for pat, g in _GROUPS if re.search(pat, head, re.I)), "Other")
    if group == "Index":
        return "Index - Index Funds"
    if group == "ETF":
        kind = re.search(r"gold|silver|debt|equity", tail, re.I)
        return "ETF - " + (kind.group(0).title() if kind else "Other")
    if group == "Fund of Funds" or re.search(r"\bfof\b|fund of funds", tail, re.I):
        return "Fund of Funds - " + ("Overseas" if re.search(r"overseas", head + " " + tail, re.I) else "Domestic")
    name = next((n for pat, n in _NAMES if re.search(pat, tail, re.I)), None) or re.sub(r"\s+Fund$", "", tail)
    return f"{group} - {name}"


def all_schemes(rows, today=None):
    """Open-ended Growth-option schemes with a NAV in the last 45 days, from parse_navall() rows:
    {"asof": "YYYY-MM-DD", "cats": [label], "s": [[code, name, category index, 1 if Regular plan else 0]]}."""
    limit = today or datetime.now().date()
    dates = [r["date"] for r in rows if r["date"] and (r["date"] - limit).days <= 1]
    if not dates:
        return None
    newest = max(dates)
    keep, seen = [], set()
    for r in rows:
        name, option = r["name"], r["option"]
        if not r["cat_raw"].startswith("Open Ended") or r["code"] in seen or not r["date"] or (newest - r["date"]).days > SCHEME_STALE_DAYS:
            continue
        if _NOT_GROWTH.search(name) or _NOT_GROWTH.search(option) or not re.search("growth", option + " " + name, re.I):
            continue
        direct = r["plan"].lower().startswith("direct") or bool(re.search(r"\bdirect\b", name, re.I))
        seen.add(r["code"])
        keep.append((_category(r["cat_raw"]), name, r["code"], 0 if direct else 1))
    rank = lambda c: (next((i for i, g in enumerate(_GROUP_ORDER) if c.lower().startswith(g.lower())), len(_GROUP_ORDER)), c)
    cats = sorted({k[0] for k in keep}, key=rank)
    at = {c: i for i, c in enumerate(cats)}
    return {"asof": newest.isoformat(), "cats": cats, "s": [[code, name, at[c], reg] for c, name, code, reg in sorted(keep, key=lambda k: k[1].lower())]}

