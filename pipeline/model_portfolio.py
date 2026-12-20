"""Mutual Funds tab: the model portfolio. Three style columns (Growth / Value / Momentum); each column holds the categories its owner picks, with its own
percentages (they need not be the same rows in every column). Every category shows up to three funds: the top one and two options.
  Growth categories: active funds (Large, Mid, Small, Flexi, Multi, Large & Mid, Focused, ELSS), ranked by the tab's own score (mf_scoring), default weights.
  Value column     : index funds on Value indices (Large; Mid & Small), the active Value & Contra funds, and debt / liquid funds.
  Momentum column  : index funds on Momentum indices (Large; Mid & Small).
                     Funds on one index differ only in cost and tracking, so they are ordered by 3-year return; a fund under 3 years old cannot be ranked
                     yet: it follows the ranked ones and is marked "new".
  Debt / liquid    : the 10 largest Direct-Growth funds by AMFI average AUM in each of Liquid, Overnight, Money Market, Short Duration, Corporate Bond and
                     Gilt, ranked on safety first (smaller falls, steadier returns) and then yield.
A fund appears once, and the picks come from different fund houses where possible. Written to model.json next to index.json (see mf_site.refresh).
Information only, not advice.
"""
import json
import re
from datetime import datetime, timezone

import pandas as pd

import mf_metrics as MM
import mf_scoring as MS
import mf_aum
from config import MF_MIN_AGE_YEARS, MF_MIN_PEERS

PICKS = 3
FILE = "model.json"
# category id, label, peer-group id in index.json
ACTIVE = (("large", "Large Cap", "large"), ("mid", "Mid Cap", "mid"), ("small", "Small Cap", "small"), ("flexi", "Flexi Cap", "flexi"),
          ("multi", "Multi Cap", "multi"), ("largemid", "Large & Mid Cap", "largemid"), ("focused", "Focused", "focused"),
          ("elss", "ELSS (tax saver)", "elss"), ("valuecontra", "Value & Contra", "valuecontra"))
# category id, pool, label, what the pool holds. Pools are matched on the fund name; "g-sec" blends are left out.
INDEX_BOXES = (
    ("vL", "V_L", "Index: Large Cap", "Nifty 50 Value 20 and Nifty 200 Value 30"),
    ("vMS", "V_MS", "Index: Mid & Small Cap", "Nifty 500 Value 50"),
    ("mL", "M_L", "Index: Large Cap", "Nifty 200 Momentum 30"),
    ("mMS", "M_MS", "Index: Mid & Small Cap", "Nifty Midcap 150 Momentum 50 and Smallcap / MidSmallcap Momentum Quality 100"),
)
# category id, label, AMFI heading
DEBT = (("liquid", "Liquid fund", ("liquid fund",)), ("overnight", "Overnight fund", ("overnight fund",)), ("moneymkt", "Money Market fund", ("money market fund",)),
        ("short", "Short Duration fund", ("short duration fund", "short term fund")), ("corpbond", "Corporate Bond fund", ("corporate bond fund",)), ("gilt", "Gilt fund", ("gilt fund",)))
TOP_AUM = 10
# the three columns: share of the portfolio, categories that can be added, and the starting rows (percent inside the column)
COLUMNS = (
    {"id": "growth", "label": "Growth", "w": 65, "options": ["large", "mid", "small", "flexi", "multi", "largemid", "focused", "elss"],
     "default": [["large", 50], ["mid", 25], ["small", 25]]},
    {"id": "value", "label": "Value", "w": 15, "options": ["vL", "vMS", "valuecontra", "liquid", "overnight", "moneymkt", "short", "corpbond", "gilt"],
     "default": [["vL", 50], ["vMS", 50]]},
    {"id": "momentum", "label": "Momentum", "w": 20, "options": ["mL", "mMS"], "default": [["mL", 50], ["mMS", 50]]},
)
POOL_PATTERNS = {
    "V_L": r"nifty\s?(50 value 20|200 value 30)",
    "V_MS": r"nifty\s?500 value 50",
    "M_L": r"nifty\s?200 momentum 30",
    "M_MS": r"(midcap\s?150 momentum 50|smallcap\s?250 momentum quality 100|midsmallcap\s?400 momentum quality 100)",
}
_NOT_GROWTH = re.compile(r"idcw|dividend|payout|reinvest|bonus|income distribution", re.I)


def _clean(x):
    if x is None:
        return None
    try:
        return None if (x != x or x in (float("inf"), float("-inf"))) else x
    except TypeError:
        return x


def short_name(n):
    return re.sub(r"\s*-\s*Direct.*$", "", n, flags=re.I).strip()


def index_universe(rows):
    """AMFI rows (mf_universe.parse_navall) -> index funds that belong in a pool: Direct plan, Growth option, open-ended index fund."""
    out, seen = [], set()
    for r in rows:
        if not r["cat_raw"].startswith("Open Ended") or "Index Funds" not in r["cat_raw"] or r["code"] in seen:
            continue
        if not (r["plan"].lower().startswith("direct") or re.search(r"\bdirect\b", r["name"], re.I)):
            continue
        if _NOT_GROWTH.search(r["name"] + " " + r["option"]) or "g-sec" in r["name"].lower():
            continue
        for pool, pat in POOL_PATTERNS.items():
            if re.search(pat, r["name"], re.I):
                seen.add(r["code"])
                out.append({"code": r["code"], "name": r["name"], "amc": r["amc"], "pool": pool, "nav": r["nav"], "nav_date": r["date"]})
                break
    return out


def pick(pool, n=PICKS):
    """First `n` entries of `pool` (already in rank order), one per fund house while that is possible, shown in rank order."""
    res, houses = [], set()
    for x in pool:
        if len(res) < n and x["a"] not in houses:
            res.append(x)
            houses.add(x["a"])
    for x in pool:
        if len(res) < n and x not in res:
            res.append(x)
    return sorted(res, key=pool.index)


def _entry(f, rank, of, score=None, q=None, kind="a", aum=None):
    m = f["m"] or {}
    return {"n": short_name(f["n"]), "a": re.sub(r"\s*mutual fund\s*$", "", f["a"], flags=re.I), "rank": rank, "of": of, "score": score, "q": q, "t": kind, "aum": aum,
            "r1": _clean(m.get("r1")), "r3": _clean(m.get("r3")), "r5": _clean(m.get("r5")), "mdd": _clean(m.get("mdd")), "age": _clean(m.get("age"))}


def growth_box(fleet, group, min_age=MF_MIN_AGE_YEARS, min_peers=MF_MIN_PEERS):
    fs = [f for f in fleet if f["g"] == group]
    if not fs:
        return {"funds": [], "note": "No funds"}
    t = MS.rank_table({f["c"]: f["m"] for f in fs}, {f["c"]: f["p"] for f in fs}, min_age=min_age, min_peers=min_peers)
    ranked = sorted([(t[f["c"]]["score"], t[f["c"]], f) for f in fs if t[f["c"]]["ranked"]], key=lambda x: -x[0])
    pool = [{"a": f["a"], "e": _entry(f, i + 1, len(ranked), r["score"], r["q"])} for i, (sc, r, f) in enumerate(ranked)]
    return {"funds": [x["e"] for x in pick(pool)], "note": f"{len(fs)} funds in the category, ranked by the tab's score"}


def index_box(funds, idxname, anchor):
    """funds: [{"code","name","amc","series"}] of one pool -> box dict."""
    mon = {f["code"]: MM.grid(f["series"], anchor) for f in funds}
    gm = MM.group_metrics(mon) if mon else {}
    items = []
    for f in funds:
        m = dict(gm[f["code"]]["m"] or {})
        if "age" not in m and len(f["series"]):
            m["age"] = round((anchor - f["series"].index[0]).days / 365.25, 2)
        items.append({"n": f["name"], "a": f["amc"], "m": m})
    rk = sorted([f for f in items if (f["m"].get("age") or 0) >= MF_MIN_AGE_YEARS and f["m"].get("r3") is not None], key=lambda f: -f["m"]["r3"])
    new = sorted([f for f in items if f not in rk], key=lambda f: -(f["m"].get("age") or 0))
    pool = [{"a": f["a"], "e": _entry(f, i + 1, len(rk), kind="i")} for i, f in enumerate(rk)] + [{"a": f["a"], "e": _entry(f, None, len(rk), kind="i")} for f in new]
    note = f"Index funds on the {idxname}: {len(items)} funds, {len(rk)} with {MF_MIN_AGE_YEARS} years or more of history"
    return {"funds": [x["e"] for x in pick(pool)], "note": note + ("" if len(rk) >= PICKS else "; the rest follow the ranked ones and are not ranked yet")}


def debt_universe(rows, aum, top=TOP_AUM):
    """AMFI rows + {normalised name: AUM in Rs crore} -> the `top` largest Direct-Growth funds in each debt category, with their AUM."""
    per = {}
    for r in rows:
        if not r["cat_raw"].startswith("Open Ended"):
            continue
        m = re.search(r"(?:Debt Scheme|Income/Debt Oriented Schemes?)\s*-\s*(.+?)\)?$", r["cat_raw"].strip())
        cat = next((c for c, _l, h in DEBT if m and m.group(1).strip().lower() in h), None)
        if cat is None or not (r["plan"].lower().startswith("direct") or re.search(r"\bdirect\b", r["name"], re.I)):
            continue
        if _NOT_GROWTH.search(r["name"] + " " + r["option"]):
            continue
        a = aum.get(mf_aum.norm(r["name"]))
        if a:
            per.setdefault(cat, {})[r["code"]] = {"code": r["code"], "name": r["name"], "amc": r["amc"], "cat": cat, "aum": a, "nav": r["nav"], "nav_date": r["date"]}
    return [f for c in per.values() for f in sorted(c.values(), key=lambda x: -x["aum"])[:top]]


def _pr(vals):
    """Percentile rank 0..1 (higher value, higher rank); None stays None."""
    ok = sorted(v for v in vals if v is not None)
    return [None if v is None else (ok.index(v) + (ok.count(v) - 1) / 2) / max(1, len(ok) - 1) for v in vals]


def debt_box(funds, label, anchor):
    """funds: [{"code","name","amc","aum","series"}] of one debt category -> box dict. Ranked on safety first, then yield."""
    mon = {f["code"]: MM.grid(f["series"], anchor) for f in funds}
    gm = MM.group_metrics(mon) if mon else {}
    items = []
    for f in funds:
        m = dict(gm[f["code"]]["m"] or {})
        if "age" not in m and len(f["series"]):
            m["age"] = round((anchor - f["series"].index[0]).days / 365.25, 2)
        items.append({"n": f["name"], "a": f["amc"], "m": m, "aum": f["aum"]})
    ok = [f for f in items if (f["m"].get("age") or 0) >= 1 and f["m"].get("r1") is not None]
    yld = lambda f: f["m"].get("r3") if f["m"].get("r3") is not None else f["m"].get("r1")
    cols = [_pr([f["m"].get("mdd") for f in ok]), _pr([f["m"].get("worst1y") for f in ok]), _pr([yld(f) for f in ok])]
    wts = (0.4, 0.25, 0.35)
    sc = []
    for i, f in enumerate(ok):
        parts = [(w, c[i]) for w, c in zip(wts, cols) if c[i] is not None]
        sc.append(100 * sum(w * v for w, v in parts) / sum(w for w, _ in parts) if parts else 0)
    order = sorted(range(len(ok)), key=lambda i: -sc[i])
    pool = [{"a": ok[i]["a"], "e": _entry(ok[i], n + 1, len(ok), sc[i], kind="d", aum=round(ok[i]["aum"]))} for n, i in enumerate(order)]
    new = sorted([f for f in items if f not in ok], key=lambda f: -f["aum"])
    pool += [{"a": f["a"], "e": _entry(f, None, len(ok), kind="d", aum=round(f["aum"]))} for f in new]
    return {"funds": [x["e"] for x in pick(pool)], "note": f"The {len(items)} largest {label.lower()}s by average AUM, ranked on safety first (smaller falls, steadier returns), then yield"}


def build(index, store, idx_funds, debt_funds=(), aum_label=None):
    """index: the parsed index.json; store: NavStore holding the index and debt funds' NAVs; idx_funds: index_universe() rows;
    debt_funds: debt_universe() rows."""
    anchor = pd.Timestamp(index["asof"])
    cats = {}
    for cid, label, group in ACTIVE:
        b = growth_box(index["fleet"], group)
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "a", **b}
    for cid, pool, label, idxname in INDEX_BOXES:
        fs = [{"code": f["code"], "name": f["name"], "amc": f["amc"], "series": store.series(f["code"])} for f in idx_funds if f["pool"] == pool]
        fs = [f for f in fs if len(f["series"])]
        b = index_box(fs, idxname, anchor)
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "i", **b}
    for cid, label, _h in DEBT:
        fs = [{"code": f["code"], "name": f["name"], "amc": f["amc"], "aum": f["aum"], "series": store.series(f["code"])} for f in debt_funds if f["cat"] == cid]
        fs = [f for f in fs if len(f["series"])]
        b = debt_box(fs, label, anchor) if fs else {"funds": []}
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "d", **b}
    cols = [{**c, "options": [o for o in c["options"] if o in cats], "default": [r for r in c["default"] if r[0] in cats]} for c in COLUMNS]
    return {"asof": index["asof"], "built": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "aum_asof": aum_label, "cats": cats, "cols": cols}


def write(model, outdir):
    text = json.dumps(model, separators=(",", ":"), allow_nan=False)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / FILE).write_text(text, encoding="utf-8")


def refresh(store, rows, outdir, fetcher=None, max_seconds=300, aum_path=None, aum_getter=None):
    """Nightly step, run after mf_site.build_mf. Loads the index and debt funds' history into `store`, builds model.json. Raises on failure; the caller
    keeps the previous file. Without an AUM list the debt categories are simply left out."""
    import mf_history
    idx_funds = index_universe(rows)
    a = mf_aum.refresh(aum_path or outdir.parent / "aum.json", getter=aum_getter)
    debt = debt_universe(rows, a["aum"]) if a else []
    store.update_from_daily(idx_funds + debt)
    bf = mf_history.backfill(store, [f["code"] for f in idx_funds + debt], fetcher=fetcher or mf_history.fetch_scheme_history, max_seconds=max_seconds)
    store.save()
    index = json.loads((outdir / "index.json").read_text(encoding="utf-8"))
    model = build(index, store, idx_funds, debt, a["label"] if a else None)
    if not model["cats"]:
        raise ValueError("no funds for any category")
    write(model, outdir)
    return (f"{sum(len(b['funds']) for b in model['cats'].values())} picks in {len(model['cats'])} categories, index funds {len(idx_funds)}, debt funds {len(debt)} "
            f"(AUM {a['label'] if a else 'not available'}; history loaded {bf['loaded']}, failed {bf['failed']})")
