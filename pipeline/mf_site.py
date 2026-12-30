"""Mutual Funds tab, step 5: the small files the page loads when the tab is opened.

Written to data/bhav/mf/site/ (inside the folder the Actions cache already keeps, so the last good copy survives a failed night) and copied to
_site/mf/ by the workflow's "Stage site" step. The page reads mf/index.json first and mf/series_<group>.json when a fund is opened.
Everything is computed in memory first and written only at the end, so a failure part-way never leaves a half-written set.
"""
import json
import re
from datetime import datetime, timezone
import pandas as pd
from config import DATA, MF_MIN_PEERS, MF_MIN_AGE_YEARS
import mf_metrics as MM
import mf_scoring as MS

SITE_DIR = DATA / "bhav" / "mf" / "site"
STALE_DAYS = 10            # no NAV for this long = fund is inactive (closed, merged): not shown
SERIES_MONTHS = 120


def group_id(f):
    return f["key"] if not f["sub"] else "thematic-" + re.sub(r"[^a-z0-9]+", "-", f["sub"].lower()).strip("-")


def group_label(f):
    return f["label"] if not f["sub"] else f"{f['label']}: {f['sub']}"


def _clean(x):
    """JSON-safe: NaN/inf -> None."""
    if x is None:
        return None
    try:
        return None if (x != x or x in (float("inf"), float("-inf"))) else x
    except TypeError:
        return x


def _line(s, nd=2):
    return [None if pd.isna(v) else round(float(v), nd) for v in s]


def site_info(outdir=SITE_DIR):
    """What the payload says about the Mutual Funds tab: from the files on disk (so a failed night keeps the previous tab), else None."""
    try:
        idx = json.loads((outdir / "index.json").read_text(encoding="utf-8"))
        return {"asof": idx["asof"], "base": "mf/"}
    except Exception:
        return None


MIN_KEEP = 0.6             # a new set with fewer than this share of the previous fund count is treated as a bad night and not published


def latest_date(store, universe):
    """Most recent NAV date among the funds, ignoring dates in the future (one bad row must not make every other fund look stale)."""
    limit = pd.Timestamp.now().normalize() + pd.Timedelta(days=1)
    ds = [store.series(f["code"]).index[-1] for f in universe if len(store.series(f["code"]))]
    ds = [d for d in ds if d <= limit]
    return max(ds) if ds else None


def active(universe, store):
    """Funds still reporting NAVs (the rest are closed or merged and are neither loaded nor shown)."""
    anchor = latest_date(store, universe)
    if anchor is None:
        return list(universe)
    return [f for f in universe if (f.get("nav_date") is None or (anchor - pd.Timestamp(f["nav_date"])).days <= STALE_DAYS)]


def build_mf(universe, store, asof=None, outdir=SITE_DIR, min_peers=MF_MIN_PEERS, loading=None):
    """Compute raw metrics for every fund with history and write index.json plus one series file per peer group. Returns
    {"asof","files","funds","groups","no_history","inactive"}."""
    last = {f["code"]: (store.series(f["code"]).index[-1] if len(store.series(f["code"])) else None) for f in universe}
    if not [d for d in last.values() if d is not None]:
        raise ValueError("no NAV history loaded yet")
    anchor = pd.Timestamp(asof) if asof is not None else latest_date(store, universe)
    groups, no_history, inactive = {}, 0, 0
    for f in universe:
        d = last[f["code"]]
        if d is None:
            no_history += 1
            continue
        if (anchor - d).days > STALE_DAYS:
            inactive += 1
            continue
        groups.setdefault(group_id(f), {"label": group_label(f), "cat": f["key"], "catlabel": f["label"], "group": f["group"], "sub": f["sub"], "funds": []})["funds"].append(f)

    fleet, glist, files = [], [], {}
    for gid, g in sorted(groups.items(), key=lambda kv: kv[1]["label"]):
        monthly = {f["code"]: MM.grid(store.series(f["code"]), anchor) for f in g["funds"]}
        met = MM.group_metrics(monthly)
        cat = MM.category_average(monthly)
        files[f"series_{gid}.json"] = {
            "d": [t.strftime("%Y-%m-%d") for t in cat.index[-SERIES_MONTHS - 1:]],
            "avg": _line(cat["idx"].iloc[-SERIES_MONTHS - 1:]),
            "r36": _line(MM._roll(pd.DataFrame(monthly), 36).mean(axis=1, skipna=True).iloc[-SERIES_MONTHS - 1:] * 100),
            "f": {str(c): _line(m.iloc[-SERIES_MONTHS - 1:]) for c, m in monthly.items()}}
        for f in g["funds"]:
            fleet.append({"c": f["code"], "n": f["name"], "a": f["amc"], "g": gid, "v": _clean(f["nav"]),
                          "d": f["nav_date"].isoformat() if f.get("nav_date") else None,
                          "m": met[f["code"]]["m"], "p": met[f["code"]]["p"]})
        glist.append({"id": gid, "label": g["label"], "cat": g["cat"], "sub": g["sub"], "n": len(g["funds"])})

    cats = []
    for g in sorted(glist, key=lambda x: x["label"]):
        if not any(c["key"] == g["cat"] for c in cats):
            gg = groups[g["id"]]
            cats.append({"key": g["cat"], "label": gg["catlabel"], "group": gg["group"]})
    index = {"asof": anchor.strftime("%Y-%m-%d"), "built": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
             "cats": cats, "groups": glist, "fleet": fleet,
             "defaults": {"weights": MS.DEFAULT_WEIGHTS, "min_age": MF_MIN_AGE_YEARS, "min_peers": min_peers}, "rf": MS.RISK_FREE,
             "loading": loading}
    texts = {"index.json": json.dumps(index, separators=(",", ":"), allow_nan=False)}
    for name, body in files.items():
        texts[name] = json.dumps(body, separators=(",", ":"), allow_nan=False)
    try:
        before = len(json.loads((outdir / "index.json").read_text(encoding="utf-8"))["fleet"])
    except Exception:
        before = 0
    if before and len(fleet) < MIN_KEEP * before:
        raise ValueError(f"fund count fell from {before} to {len(fleet)}; kept the previous files")
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("*.json"):
        if old.name not in ("model.json", "schemes.json"):    # written after this step; kept if tonight's build of them fails
            old.unlink()
    for name, t in texts.items():
        (outdir / name).write_text(t, encoding="utf-8")
    return {"asof": index["asof"], "files": len(texts), "funds": len(fleet), "groups": len(glist), "no_history": no_history, "inactive": inactive}


def refresh(cached=False, outdir=SITE_DIR, store_path=None, fetch_text=None, fetcher=None, max_seconds=900):
    """The nightly step. Never raises: returns (payload info or None, status text). On any failure the previous files stay in place."""
    import mf_universe, mf_history
    if cached:
        return site_info(outdir), "cached"
    try:
        store = mf_history.NavStore(store_path or mf_history.DEFAULT_PATH).load()
        text = (fetch_text or mf_universe.fetch_navall)()
        universe = mf_universe.build_universe(text)
        added = store.update_from_daily(universe)
        live = active(universe, store)
        bf = mf_history.backfill(store, [f["code"] for f in live], fetcher=fetcher or mf_history.fetch_scheme_history, max_seconds=max_seconds)
        store.save()
        r = build_mf(universe, store, outdir=outdir, loading={"left": bf["left"] + bf["failed"], "total": len(live)})
        try:                                          # the model portfolio is a side product: its failure never costs the fund files
            import model_portfolio
            mp = "; model portfolio: " + model_portfolio.refresh(store, mf_universe.parse_navall(text), outdir, fetcher=fetcher)
        except Exception as e:
            mp = f"; model portfolio failed ({type(e).__name__}: {str(e)[:60]}), previous kept"
        try:                                          # the rolling return screener's data is a side product too
            import mf_roll
            sl = "; screener: " + mf_roll.refresh(mf_universe.parse_navall(text), outdir)
        except Exception as e:
            sl = f"; screener failed ({type(e).__name__}: {str(e)[:60]}), previous kept"
        return site_info(outdir), (f"{r['funds']} funds in {r['groups']} groups as of {r['asof']}; +{added} NAVs, history loaded {bf['loaded']}, "
                                    f"failed {bf['failed']}, left {bf['left']}, without history {r['no_history']}" + mp + sl)
    except Exception as e:
        return site_info(outdir), f"failed ({type(e).__name__}: {str(e)[:80]}); kept the previous files" if site_info(outdir) else f"failed ({type(e).__name__}: {str(e)[:80]})"
