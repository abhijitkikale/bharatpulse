"""Rolling return screener: month-level NAV figures for every open-ended growth scheme, refreshed each evening.

Store (data/bhav/mf/roll.pkl, inside the folder the Actions cache already keeps), one entry per scheme:
  s = first month (year*12 + month-1), c = month-end NAV, h / l = month high / low, d = worst fall inside the month (None = no NAV that month),
  last = date of the newest NAV.
A scheme's history is fetched from mfapi.in once; after that AMFI's daily file adds one NAV a day, with no extra requests.

Files for the page, under data/bhav/mf/site/:
  schemes.json                 every scheme: code, name, category, plan, launch month
  roll/<category>-<d|r>.json   per scheme [first month, month-end NAVs, worst fall from each month onwards]
"""
import csv
import gzip
import io
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
import pandas as pd
from config import DATA
import mf_universe
import mf_history

DEFAULT_PATH = DATA / "bhav" / "mf" / "roll.pkl"
MASTER_URL = "https://portal.amfiindia.com/DownloadSchemeData_Po.aspx?mf=0"
SCHEMES_MIN = 500          # fewer schemes than this means AMFI's file was cut short: keep the previous files
GAP_DAYS = 10              # a longer hole than this in a scheme's NAVs means a missed stretch: load its history again
SAVE_EVERY = 200           # histories fetched between saves
UNIT_JUMP = 4.5            # a NAV this many times higher or lower than the one before is a change of unit size, not a return
UNIT_STEPS = (5, 10, 20, 50, 100, 1000)


def month(d):
    return d.year * 12 + d.month - 1


def unit_factor(old, new):
    """1 for an ordinary day; otherwise what earlier NAVs must be multiplied by (a face value change or unit split: 10x, 100x, 1/10 ...).
    Real losses, even a debt fund writing off half its value in a day, stay below the threshold and are left alone."""
    r = new / old
    if 1 / UNIT_JUMP < r < UNIT_JUMP:
        return 1
    return next((g for f in UNIT_STEPS for g in (f, 1 / f) if abs(r / g - 1) < 0.1), r)


def add(e, date, nav):
    """Add one NAV to an entry (in date order; older or repeated dates are ignored)."""
    date = pd.Timestamp(date)
    if e is None:
        return {"s": month(date), "c": [nav], "h": [nav], "l": [nav], "d": [0.0], "last": date}
    if date <= e["last"]:
        return e
    factor = unit_factor(next(v for v in reversed(e["c"]) if v is not None), nav)
    if factor != 1:
        for key in ("c", "h", "l"):
            e[key] = [None if v is None else v * factor for v in e[key]]
    i = month(date) - e["s"]
    if i >= len(e["c"]):
        gap = i - len(e["c"])
        for key in ("c", "h", "l", "d"):
            e[key].extend([None] * gap)
        e["c"].append(nav), e["h"].append(nav), e["l"].append(nav), e["d"].append(0.0)
    else:
        e["c"][i] = nav
        e["h"][i] = max(e["h"][i], nav)
        e["l"][i] = min(e["l"][i], nav)
        e["d"][i] = min(e["d"][i], nav / e["h"][i] - 1)
    e["last"] = date
    return e


def drop_spikes(s):
    """Leave out a single wrong NAV: more than 10% away from the day before and the day after, which agree with each other."""
    if len(s) < 3:
        return s
    before, after = s.shift(1), s.shift(-1)
    bad = ((s / before - 1).abs() > 0.1) & ((s / after - 1).abs() > 0.1) & ((after / before - 1).abs() < 0.03)
    return s[~bad]


def pack(series):
    """An entry from a daily NAV series (ascending dates)."""
    e = None
    series = drop_spikes(series)
    for d, v in series.items():
        e = add(e, d, float(v))
    return e


def falls_from(e):
    """For each month, the worst peak-to-trough fall (daily NAV) from the start of that month to today."""
    out, low_later, worst = [None] * len(e["c"]), None, 0.0
    for i in range(len(e["c"]) - 1, -1, -1):
        if e["c"][i] is None:
            continue
        worst = min(worst, e["d"][i], 0.0 if low_later is None else low_later / e["h"][i] - 1)
        out[i] = worst
        low_later = e["l"][i] if low_later is None else min(low_later, e["l"][i])
    return out


def parse_master(raw):
    """{scheme code: launch month} from AMFI's scheme master (CSV, sometimes gzipped)."""
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")))
    out = {}
    for r in rows:
        r = {(k or "").strip(): v for k, v in r.items()}
        d = mf_history._parse_date(r.get("Launch Date"))
        code = str(r.get("Code") or "").strip()
        if d and code.isdigit():
            out[int(code)] = month(d)
    return out


def fetch_master(timeout=60):
    req = urllib.request.Request(MASTER_URL, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=timeout).read()


def full_history(code):
    return mf_history.fetch_scheme_history(code, start="2000-01-01", timeout=15)


def load(path):
    if Path(path).exists():
        try:
            return pd.read_pickle(path, compression="gzip")
        except Exception:                          # a damaged file is treated as empty: the loader refills it
            pass
    return {"f": {}, "launch": {}}


def save(store, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    pd.to_pickle(store, tmp, compression="gzip")
    tmp.replace(path)


def slug(cat, regular):
    return re.sub(r"[^a-z0-9]+", "-", cat.lower()).strip("-") + ("-r" if regular else "-d")


def write_files(store, listing, outdir):
    """schemes.json and one file per category and plan. Returns how many schemes have history."""
    cats, groups, have = listing["cats"], {}, 0
    for code, name, ci, reg in listing["s"]:
        e = store["f"].get(code)
        g = groups.setdefault(slug(cats[ci], reg), {})
        if e:
            have += 1
            g[str(code)] = [e["s"], [None if v is None else round(v, 4) for v in e["c"]],
                            [None if v is None else round(v, 4) for v in falls_from(e)]]
    (outdir / "roll").mkdir(parents=True, exist_ok=True)
    for name, body in groups.items():
        (outdir / "roll" / f"{name}.json").write_text(json.dumps({"f": body}, separators=(",", ":")), encoding="utf-8")
    for old in (outdir / "roll").glob("*.json"):
        if old.stem not in groups:
            old.unlink()
    index = {"asof": listing["asof"], "cats": cats, "slugs": [[slug(c, 0), slug(c, 1)] for c in cats],
             "s": [[code, name, ci, reg, store["launch"].get(code)] for code, name, ci, reg in listing["s"]]}
    (outdir / "schemes.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return have


def refresh(rows, outdir, store_path=None, fetcher=None, master=None, max_seconds=900, workers=6, clock=time.monotonic):
    """The nightly step. `rows` = mf_universe.parse_navall() of today's AMFI file. Returns a short status text; raises if the list is unusable."""
    listing = mf_universe.all_schemes(rows)
    n = len(listing["s"]) if listing else 0
    if n < SCHEMES_MIN:
        raise ValueError(f"only {n} schemes")
    path = store_path or DEFAULT_PATH
    store = load(path)
    try:
        store["launch"].update(parse_master((master or fetch_master)()))
    except Exception:
        pass                                       # last known launch dates stay; a scheme without one is judged by its NAV history
    today = {r["code"]: (r["date"], r["nav"]) for r in rows if r["date"] and r["nav"] and r["nav"] > 0}
    want = []
    for code, *_ in listing["s"]:
        e, now = store["f"].get(code), today.get(code)
        if e is None or (now and (pd.Timestamp(now[0]) - e["last"]).days > GAP_DAYS):
            want.append(code)
        elif now:
            store["f"][code] = add(e, *now)

    # Direct plans first, oldest first: a first load that runs out of time still has the funds that get ranked
    reg = {code: r for code, _, _, r in listing["s"]}
    want.sort(key=lambda c: (reg[c], store["launch"].get(c, 10**6)))

    def one(code):
        for _ in range(2):                         # the service now and then leaves a request hanging; a second ask usually answers
            try:
                return code, pack((fetcher or full_history)(code))
            except Exception:
                pass
        return code, None

    # a few requests in flight at a time, each handled as soon as it answers, so one slow scheme never holds up the rest
    t0, loaded, failed, queue, running = clock(), 0, 0, list(want), set()
    with ThreadPoolExecutor(workers) as pool:
        while queue or running:
            while queue and len(running) < workers and clock() - t0 <= max_seconds:
                running.add(pool.submit(one, queue.pop(0)))
            if not running:
                break                              # out of time: the rest is for the next run
            done, running = wait(running, return_when=FIRST_COMPLETED)
            for f in done:
                code, e = f.result()
                if e is None:
                    failed += 1
                    continue
                if code in today:
                    e = add(e, *today[code])
                store["f"][code] = e
                loaded += 1
                if loaded % SAVE_EVERY == 0:
                    save(store, path)
    left = len(queue)
    save(store, path)
    have = write_files(store, listing, Path(outdir))
    return f"{have} of {n} schemes; history loaded {loaded}, failed {failed}, left {left}"
