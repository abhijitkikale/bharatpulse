"""Mutual Funds tab: the model portfolio (Size x Style grid), step 5.

Rows are sizes (Large / Mid / Small), columns are styles (Growth / Value / Momentum). Each box shows up to three funds: the top one and two options.
  Growth boxes   : active Large, Mid and Small Cap funds, ranked by the tab's own score (mf_scoring) with the default weights.
  Value, Momentum: index funds on the matching index (Large is its own box, Mid and Small share one box).
                   Funds on one index differ only in cost and tracking, so they are ordered by 3-year return. A fund under 3 years old cannot be
                   ranked yet: it follows the ranked ones and is marked "new".
A fund appears once, and the picks come from different fund houses where possible. Written to model.json next to index.json (see mf_site.refresh).
Information only, not advice.
"""
import json
import re
from datetime import datetime, timezone

import pandas as pd

import mf_metrics as MM
import mf_scoring as MS
from config import MF_MIN_AGE_YEARS, MF_MIN_PEERS

PICKS = 3
FILE = "model.json"
GROWTH = (("g0", "Large Cap", "large"), ("g1", "Mid Cap", "mid"), ("g2", "Small Cap", "small"))
# box -> (pool, what the pool holds). Pools are matched on the fund name; "g-sec" blends are left out.
INDEX_BOXES = (
    ("vL", "V_L", "Nifty 50 Value 20 and Nifty 200 Value 30"),
    ("vMS", "V_MS", "Nifty 500 Value 50"),
    ("mL", "M_L", "Nifty 200 Momentum 30"),
    ("mMS", "M_MS", "Nifty Midcap 150 Momentum 50 and Smallcap / MidSmallcap Momentum Quality 100"),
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


def _entry(f, rank, of, score=None, q=None, ix=False):
    m = f["m"] or {}
    return {"n": short_name(f["n"]), "a": re.sub(r"\s*mutual fund\s*$", "", f["a"], flags=re.I), "rank": rank, "of": of, "score": score, "q": q, "ix": ix,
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
    pool = [{"a": f["a"], "e": _entry(f, i + 1, len(rk), ix=True)} for i, f in enumerate(rk)] + [{"a": f["a"], "e": _entry(f, None, len(rk), ix=True)} for f in new]
    note = f"Index funds on the {idxname}: {len(items)} funds, {len(rk)} with {MF_MIN_AGE_YEARS} years or more of history"
    return {"funds": [x["e"] for x in pick(pool)], "note": note + ("" if len(rk) >= PICKS else "; the rest follow the ranked ones and are not ranked yet")}


def build(index, store, idx_funds):
    """index: the parsed index.json; store: NavStore holding the index funds' NAVs; idx_funds: index_universe() rows."""
    anchor = pd.Timestamp(index["asof"])
    boxes = {}
    for box, label, group in GROWTH:
        boxes[box] = growth_box(index["fleet"], group)
        boxes[box]["label"] = label
    for box, pool, idxname in INDEX_BOXES:
        fs = [{"code": f["code"], "name": f["name"], "amc": f["amc"], "series": store.series(f["code"])} for f in idx_funds if f["pool"] == pool]
        fs = [f for f in fs if len(f["series"])]
        boxes[box] = index_box(fs, idxname, anchor)
    return {"asof": index["asof"], "built": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "boxes": boxes}


def write(model, outdir):
    text = json.dumps(model, separators=(",", ":"), allow_nan=False)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / FILE).write_text(text, encoding="utf-8")


def refresh(store, rows, outdir, fetcher=None, max_seconds=300):
    """Nightly step, run after mf_site.build_mf. Loads the index funds' history into `store`, builds model.json. Raises on failure; the caller keeps the
    previous file."""
    import mf_history
    idx_funds = index_universe(rows)
    store.update_from_daily(idx_funds)
    bf = mf_history.backfill(store, [f["code"] for f in idx_funds], fetcher=fetcher or mf_history.fetch_scheme_history, max_seconds=max_seconds)
    store.save()
    index = json.loads((outdir / "index.json").read_text(encoding="utf-8"))
    model = build(index, store, idx_funds)
    if not any(b["funds"] for b in model["boxes"].values()):
        raise ValueError("no funds for any box")
    write(model, outdir)
    return f"{sum(len(b['funds']) for b in model['boxes'].values())} picks, index funds {len(idx_funds)} (history loaded {bf['loaded']}, failed {bf['failed']})"
