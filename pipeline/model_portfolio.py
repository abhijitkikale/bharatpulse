"""Mutual Funds tab: the model portfolio. Three style columns (Growth / Value / Momentum); each column holds the categories its owner picks, with its own
percentages (they need not be the same rows in every column). Every category shows up to three funds: the top one and two options.
  Growth categories: active funds (Large, Mid, Small, Flexi, Multi, Large & Mid, Focused, ELSS), ranked by the tab's own score (mf_scoring), default weights.
  Value column     : index funds on Value indices (Large; Mid & Small), the active Value & Contra funds, and debt / liquid funds.
  Momentum column  : index funds on Momentum indices (Large; Mid & Small).
                     Funds on one index differ only in cost and tracking, so they are ordered by 3-year return; a fund under 3 years old cannot be ranked
                     yet: it follows the ranked ones and is marked "new".
  Debt / liquid    : the 10 largest Direct-Growth funds by AMFI average AUM in each of Liquid, Overnight, Money Market, Short Duration, Corporate Bond and
                     Gilt, ranked on safety first (smaller falls, steadier returns) and then yield.
Second portfolio (Core / Satellite / Stabilizers): Large Cap index (Nifty 50 / 100, the largest by AUM), Factor index (momentum or quality), International
(overseas fund of funds, equity only), Gold (gold ETFs and gold fund of funds), and a combined Debt / Arbitrage category (short duration plus arbitrage funds).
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
    ("lci", "L_IDX", "Index: Large Cap (Nifty 50 / 100)", "Nifty 50 and Nifty 100 (the largest by AUM)"),
    ("factor", "FACTOR", "Index: Momentum / Quality", "momentum, quality, low-volatility and alpha indices"),
)
# category id, label, AMFI heading
DEBT = (("liquid", "Liquid fund", ("liquid fund",)), ("overnight", "Overnight fund", ("overnight fund",)), ("moneymkt", "Money Market fund", ("money market fund",)),
        ("short", "Short Duration fund", ("short duration fund", "short term fund")), ("corpbond", "Corporate Bond fund", ("corporate bond fund",)), ("gilt", "Gilt fund", ("gilt fund",)), ("arb", "Arbitrage fund", ("arbitrage fund",)))
TOP_AUM = 10
# Portfolios the owner can switch between. Each has three columns: share of the portfolio, categories that can be added, and the starting rows
# (percent inside the column).
PORTFOLIOS = (
    {"id": "sizestyle", "label": "Size × Style", "tip": "Growth, Value and Momentum styles; Large, Mid and Small sizes. The slide's default mix is 65 / 15 / 20.", "cols": (
        {"id": "growth", "label": "Growth", "w": 65, "options": ["large", "mid", "small", "flexi", "multi", "largemid", "focused", "elss"],
         "default": [["large", 50], ["mid", 25], ["small", 25]]},
        {"id": "value", "label": "Value", "w": 15, "options": ["vL", "vMS", "valuecontra", "liquid", "overnight", "moneymkt", "short", "corpbond", "gilt", "arb"],
         "default": [["vL", 50], ["vMS", 50]]},
        {"id": "momentum", "label": "Momentum", "w": 20, "options": ["mL", "mMS"], "default": [["mL", 50], ["mMS", 50]]})},
    {"id": "core", "label": "Core · Satellite · Stabilizers", "tip": "A steady core (50), growth satellites (30) and stabilizers (20: debt, arbitrage, gold).", "cols": (
        {"id": "core", "label": "Core domestic", "w": 50, "options": ["lci", "large", "flexi", "multi", "largemid", "valuecontra", "focused"],
         "default": [["lci", 50], ["flexi", 30], ["valuecontra", 20]]},
        {"id": "sat", "label": "Growth & Satellite", "w": 30, "options": ["mid", "small", "factor", "intl"],
         "default": [["mid", 100 / 3], ["small", 100 / 3], ["factor", 50 / 3], ["intl", 50 / 3]]},
        {"id": "stab", "label": "Stabilizers", "w": 20, "options": ["debtarb", "liquid", "short", "arb", "corpbond", "gilt", "overnight", "moneymkt", "gold"],
         "default": [["debtarb", 75], ["gold", 25]]})},
)
POOL_PATTERNS = {
    "L_IDX": r"nifty\s?(50|100)\b",
    "FACTOR": r"momentum|quality|low.?volatil|alpha",
    "V_L": r"nifty\s?(50 value 20|200 value 30)",
    "V_MS": r"nifty\s?500 value 50",
    "M_L": r"nifty\s?200 momentum 30",
    "M_MS": r"(midcap\s?150 momentum 50|smallcap\s?250 momentum quality 100|midsmallcap\s?400 momentum quality 100)",
}
_NOT_GROWTH = re.compile(r"idcw|dividend|payout|reinvest|bonus|income distribution", re.I)
_BROAD_EXCL = re.compile(r"value|equal|momentum|quality|alpha|volatil|next|plus|g-sec|arbitrage|etf|tax|elss|smallcap|midcap|bond", re.I)


def _clean(x):
    if x is None:
        return None
    try:
        return None if (x != x or x in (float("inf"), float("-inf"))) else x
    except TypeError:
        return x


def short_name(n):
    return re.sub(r"\s*-\s*Direct.*$", "", n, flags=re.I).strip()


def index_universe(rows, aum=None, top=TOP_AUM):
    """AMFI rows (mf_universe.parse_navall) -> index funds that belong in a pool: Direct plan, Growth option, open-ended index fund. A fund can sit in
    more than one pool ("pools"). The broad large-cap pool keeps only the `top` largest by AUM when an AUM list is given."""
    out, seen = [], set()
    for r in rows:
        if not r["cat_raw"].startswith("Open Ended") or "Index Funds" not in r["cat_raw"] or r["code"] in seen:
            continue
        if not (r["plan"].lower().startswith("direct") or re.search(r"\bdirect\b", r["name"], re.I)):
            continue
        if _NOT_GROWTH.search(r["name"] + " " + r["option"]) or "g-sec" in r["name"].lower():
            continue
        pools = [pool for pool, pat in POOL_PATTERNS.items() if re.search(pat, r["name"], re.I)]
        if "L_IDX" in pools and _BROAD_EXCL.search(r["name"]):
            pools.remove("L_IDX")
        if pools:
            seen.add(r["code"])
            out.append({"code": r["code"], "name": r["name"], "amc": r["amc"], "pools": pools, "nav": r["nav"], "nav_date": r["date"], "tag": "index fund", "aum": (aum or {}).get(mf_aum.norm(r["name"]), 0)})
    if aum:
        big = sorted([f for f in out if "L_IDX" in f["pools"]], key=lambda f: -aum.get(mf_aum.norm(f["name"]), 0))[top:]
        for f in big:
            f["pools"].remove("L_IDX")
        out = [f for f in out if f["pools"]]
    return out


def other_universe(rows, aum, top=TOP_AUM):
    """Overseas fund of funds (equity only, the `top` largest by AUM) and gold funds (gold ETFs and gold fund of funds) -> rows with "cat" in {intl, gold}."""
    out, seen = [], set()
    for r in rows:
        if not r["cat_raw"].startswith("Open Ended") or r["code"] in seen or _NOT_GROWTH.search(r["name"] + " " + r["option"]):
            continue
        low = r["name"].lower()
        direct = r["plan"].lower().startswith("direct") or "direct" in low
        if re.search(r"FoF Overseas|Overseas Fund of Funds", r["cat_raw"]):
            if direct and not re.search(r"bond|treasury|debt|gilt|income|liquid|money|reit|real estate|infra|gold|mining|commodit|energy|agri|health|bio|esg", low):
                cat, tag = "intl", "overseas fund of funds"
            else:
                continue
        elif "Gold ETF" in r["cat_raw"]:
            cat, tag = "gold", "gold ETF"
        elif "FoF Domestic" in r["cat_raw"] and "gold" in low and "silver" not in low and direct:
            cat, tag = "gold", "gold fund of funds"
        else:
            continue
        seen.add(r["code"])
        out.append({"code": r["code"], "name": r["name"], "amc": r["amc"], "cat": cat, "tag": tag, "aum": aum.get(mf_aum.norm(r["name"]), 0), "nav": r["nav"], "nav_date": r["date"]})
    big = sorted([f for f in out if f["cat"] == "intl"], key=lambda f: -f["aum"])[top:]
    return [f for f in out if f not in big]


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


def _entry(f, rank, of, score=None, q=None, kind="a", aum=None, tag=None):
    m = f["m"] or {}
    return {"n": short_name(f["n"]), "a": re.sub(r"\s*mutual fund\s*$", "", f["a"], flags=re.I), "rank": rank, "of": of, "score": score, "q": q, "t": kind, "aum": aum, "x": tag,
            "r1": _clean(m.get("r1")), "r3": _clean(m.get("r3")), "r5": _clean(m.get("r5")), "mdd": _clean(m.get("mdd")), "age": _clean(m.get("age"))}


def growth_box(fleet, group, min_age=MF_MIN_AGE_YEARS, min_peers=MF_MIN_PEERS):
    fs = [f for f in fleet if f["g"] == group]
    if not fs:
        return {"funds": [], "note": "No funds"}
    t = MS.rank_table({f["c"]: f["m"] for f in fs}, {f["c"]: f["p"] for f in fs}, min_age=min_age, min_peers=min_peers)
    ranked = sorted([(t[f["c"]]["score"], t[f["c"]], f) for f in fs if t[f["c"]]["ranked"]], key=lambda x: -x[0])
    pool = [{"a": f["a"], "e": _entry(f, i + 1, len(ranked), r["score"], r["q"])} for i, (sc, r, f) in enumerate(ranked)]
    return {"funds": [x["e"] for x in pick(pool)], "note": f"{len(fs)} funds in the category, ranked by the tab's score"}


def index_box(funds, idxname, anchor, tag="index fund", what="Index funds on"):
    """funds: [{"code","name","amc","series"}] of one pool -> box dict."""
    mon = {f["code"]: MM.grid(f["series"], anchor) for f in funds}
    gm = MM.group_metrics(mon) if mon else {}
    items = []
    for f in funds:
        m = dict(gm[f["code"]]["m"] or {})
        if "age" not in m and len(f["series"]):
            m["age"] = round((anchor - f["series"].index[0]).days / 365.25, 2)
        items.append({"n": f["name"], "a": f["amc"], "m": m, "tag": f.get("tag"), "aum": f.get("aum") or None})
    rk = sorted([f for f in items if (f["m"].get("age") or 0) >= MF_MIN_AGE_YEARS and f["m"].get("r3") is not None], key=lambda f: -f["m"]["r3"])
    new = sorted([f for f in items if f not in rk], key=lambda f: -(f["m"].get("age") or 0))
    pool = [{"a": f["a"], "e": _entry(f, i + 1, len(rk), kind="i", tag=f.get("tag") or tag, aum=round(f["aum"]) if f.get("aum") else None)} for i, f in enumerate(rk)] + [{"a": f["a"], "e": _entry(f, None, len(rk), kind="i", tag=f.get("tag") or tag, aum=round(f["aum"]) if f.get("aum") else None)} for f in new]
    note = f"{what} {idxname}: {len(items)} funds, {len(rk)} with {MF_MIN_AGE_YEARS} years or more of history"
    return {"funds": [x["e"] for x in pick(pool)], "note": note + ("" if len(rk) >= PICKS else "; the rest follow the ranked ones and are not ranked yet")}


def debt_universe(rows, aum, top=TOP_AUM):
    """AMFI rows + {normalised name: AUM in Rs crore} -> the `top` largest Direct-Growth funds in each debt category, with their AUM."""
    per = {}
    for r in rows:
        if not r["cat_raw"].startswith("Open Ended"):
            continue
        m = re.search(r"(?:Debt Scheme|Income/Debt Oriented Schemes?|Hybrid Schemes?)\s*-\s*(.+?)\)?$", r["cat_raw"].strip())
        cat = next((c for c, _l, h in DEBT if m and m.group(1).strip().lower() in h), None)
        if cat is None or not (r["plan"].lower().startswith("direct") or re.search(r"\bdirect\b", r["name"], re.I)):
            continue
        if _NOT_GROWTH.search(r["name"] + " " + r["option"]):
            continue
        a = aum.get(mf_aum.norm(r["name"]))
        if a:
            per.setdefault(cat, {})[r["code"]] = {"code": r["code"], "name": r["name"], "amc": r["amc"], "cat": cat, "tag": "arbitrage fund" if cat == "arb" else "debt fund", "aum": a, "nav": r["nav"], "nav_date": r["date"]}
    return [f for c in per.values() for f in sorted(c.values(), key=lambda x: -x["aum"])[:top]]


def _pr(vals):
    """Percentile rank 0..1 (higher value, higher rank); None stays None."""
    ok = sorted(v for v in vals if v is not None)
    return [None if v is None else (ok.index(v) + (ok.count(v) - 1) / 2) / max(1, len(ok) - 1) for v in vals]


def debt_box(funds, label, anchor, what=None):
    """funds: [{"code","name","amc","aum","series"}] of one debt category -> box dict. Ranked on safety first, then yield."""
    mon = {f["code"]: MM.grid(f["series"], anchor) for f in funds}
    gm = MM.group_metrics(mon) if mon else {}
    items = []
    for f in funds:
        m = dict(gm[f["code"]]["m"] or {})
        if "age" not in m and len(f["series"]):
            m["age"] = round((anchor - f["series"].index[0]).days / 365.25, 2)
        items.append({"n": f["name"], "a": f["amc"], "m": m, "aum": f["aum"], "tag": f.get("tag")})
    ok = [f for f in items if (f["m"].get("age") or 0) >= 1 and f["m"].get("r1") is not None]
    yld = lambda f: f["m"].get("r3") if f["m"].get("r3") is not None else f["m"].get("r1")
    cols = [_pr([f["m"].get("mdd") for f in ok]), _pr([f["m"].get("worst1y") for f in ok]), _pr([yld(f) for f in ok])]
    wts = (0.4, 0.25, 0.35)
    sc = []
    for i, f in enumerate(ok):
        parts = [(w, c[i]) for w, c in zip(wts, cols) if c[i] is not None]
        sc.append(100 * sum(w * v for w, v in parts) / sum(w for w, _ in parts) if parts else 0)
    order = sorted(range(len(ok)), key=lambda i: -sc[i])
    pool = [{"a": ok[i]["a"], "e": _entry(ok[i], n + 1, len(ok), sc[i], kind="d", aum=round(ok[i]["aum"]), tag=ok[i]["tag"])} for n, i in enumerate(order)]
    new = sorted([f for f in items if f not in ok], key=lambda f: -f["aum"])
    pool += [{"a": f["a"], "e": _entry(f, None, len(ok), kind="d", aum=round(f["aum"]))} for f in new]
    return {"funds": [x["e"] for x in pick(pool)], "note": f"The {len(items)} largest {what or label.lower() + 's'} by average AUM, ranked on safety first (smaller falls, steadier returns), then yield"}


def _norm_rows(rows):
    """Default rows (percent inside the column) with categories that have no funds taken out and the rest scaled back to 100."""
    s = sum(r[1] for r in rows)
    return [[r[0], round(r[1] * 100 / s, 3)] for r in rows] if rows and s else []


def build(index, store, idx_funds, debt_funds=(), aum_label=None, other_funds=()):
    """index: the parsed index.json; store: NavStore holding the other funds' NAVs; idx_funds: index_universe() rows; debt_funds: debt_universe() rows;
    other_funds: other_universe() rows (overseas, gold)."""
    anchor = pd.Timestamp(index["asof"])
    cats = {}
    ser = lambda f: {**{k: f[k] for k in ("code", "name", "amc")}, "tag": f.get("tag"), "aum": f.get("aum", 0), "series": store.series(f["code"])}
    for cid, label, group in ACTIVE:
        b = growth_box(index["fleet"], group)
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "a", **b}
    for cid, pool, label, idxname in INDEX_BOXES:
        fs = [ser(f) for f in idx_funds if pool in f["pools"]]
        fs = [f for f in fs if len(f["series"])]
        b = index_box(fs, idxname, anchor)
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "i", **b}
    for cid, label, what in (("intl", "International (overseas)", "Overseas fund of funds (equity), the 10 largest by AUM:"), ("gold", "Gold fund / ETF", "Gold ETFs and gold fund of funds:")):
        fs = [ser(f) for f in other_funds if f["cat"] == cid]
        fs = [f for f in fs if len(f["series"])]
        b = index_box(fs, "", anchor, what=what) if fs else {"funds": []}
        if b["funds"]:
            b["note"] = b["note"].replace(": : ", ": ").replace("  ", " ")
            cats[cid] = {"label": label, "kind": "i", **b}
    for cid, label, _h in DEBT:
        fs = [ser(f) for f in debt_funds if f["cat"] == cid]
        fs = [f for f in fs if len(f["series"])]
        b = debt_box(fs, label, anchor) if fs else {"funds": []}
        if b["funds"]:
            cats[cid] = {"label": label, "kind": "d", **b}
    fs = [ser(f) for f in debt_funds if f["cat"] in ("short", "arb")]
    fs = [f for f in fs if len(f["series"])]
    b = debt_box(fs, "Debt / Arbitrage", anchor, what="short duration and arbitrage funds") if fs else {"funds": []}
    if b["funds"]:
        cats["debtarb"] = {"label": "Debt / Arbitrage", "kind": "d", **b}
    pfs = [{"id": p["id"], "label": p["label"], "tip": p["tip"],
            "cols": [{**c, "options": [o for o in c["options"] if o in cats], "default": _norm_rows([r for r in c["default"] if r[0] in cats])} for c in p["cols"]]}
           for p in PORTFOLIOS]
    return {"asof": index["asof"], "built": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "aum_asof": aum_label, "cats": cats, "portfolios": pfs}


def write(model, outdir):
    text = json.dumps(model, separators=(",", ":"), allow_nan=False)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / FILE).write_text(text, encoding="utf-8")


def refresh(store, rows, outdir, fetcher=None, max_seconds=300, aum_path=None, aum_getter=None):
    """Nightly step, run after mf_site.build_mf. Loads the index, debt, overseas and gold funds' history into `store`, builds model.json. Raises on failure;
    the caller keeps the previous file. Without an AUM list the debt categories are simply left out."""
    import mf_history
    a = mf_aum.refresh(aum_path or outdir.parent / "aum.json", getter=aum_getter)
    idx_funds = index_universe(rows, a["aum"] if a else None)
    debt = debt_universe(rows, a["aum"]) if a else []
    other = other_universe(rows, a["aum"] if a else {})
    allf = idx_funds + debt + other
    store.update_from_daily(allf)
    bf = mf_history.backfill(store, sorted({f["code"] for f in allf}), fetcher=fetcher or mf_history.fetch_scheme_history, max_seconds=max_seconds)
    store.save()
    index = json.loads((outdir / "index.json").read_text(encoding="utf-8"))
    model = build(index, store, idx_funds, debt, a["label"] if a else None, other)
    if not model["cats"]:
        raise ValueError("no funds for any category")
    write(model, outdir)
    return (f"{sum(len(b['funds']) for b in model['cats'].values())} picks in {len(model['cats'])} categories, index funds {len(idx_funds)}, debt funds {len(debt)}, "
            f"overseas and gold {len(other)} (AUM {a['label'] if a else 'not available'}; history loaded {bf['loaded']}, failed {bf['failed']})")
