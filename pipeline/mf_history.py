"""Mutual Funds tab, step 2: each fund's NAV history, kept between runs in data/bhav/mf/nav.pkl (a folder the Actions cache already holds).

First load: one request per fund to mfapi.in (resumable, stops at a time budget, saves as it goes). After that the daily AMFI file adds one NAV a day.
A failure never raises out of here: the funds that could not be loaded are simply left out of the ranking until the next run.
"""
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path
import pandas as pd
from config import DATA

MFAPI_URL = "https://api.mfapi.in/mf/{code}"
DEFAULT_PATH = DATA / "bhav" / "mf" / "nav.pkl"


class NavStore:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)
        self.data = {}
        self.loaded = set()          # funds whose full history was fetched once (young funds never reach 60 months, so months alone cannot say)

    def load(self):
        if self.path.exists():
            try:
                blob = pd.read_pickle(self.path, compression="gzip")
                self.data, self.loaded = dict(blob["nav"]), set(blob["loaded"])
            except Exception:                         # a damaged file is treated as empty: the loader refills it
                self.data, self.loaded = {}, set()
        return self

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        pd.to_pickle({"nav": self.data, "loaded": sorted(self.loaded)}, tmp, compression="gzip")
        tmp.replace(self.path)                        # a crash never leaves half a file

    def codes(self):
        return set(self.data)

    def series(self, code):
        return self.data.get(code, pd.Series(dtype=float))

    def add_points(self, code, s):
        s = pd.Series(s, dtype=float)
        s = s[s > 0]
        old = self.data.get(code)
        if old is not None and len(old):
            s = pd.concat([old, s[~s.index.isin(old.index)]])
        self.data[code] = s.sort_index()

    def update_from_daily(self, rows):
        """Add each fund's latest NAV from the AMFI daily file (rows from mf_universe). Returns how many new points were added."""
        n = 0
        for r in rows:
            d, v = r.get("nav_date") or r.get("date"), r.get("nav")
            if d is None or not v or v <= 0:
                continue
            ts = pd.Timestamp(d)
            cur = self.data.get(r["code"])
            if cur is not None and ts in cur.index:
                continue
            self.add_points(r["code"], pd.Series([float(v)], index=[ts]))
            n += 1
        return n

    def months_of_history(self, code):
        s = self.data.get(code)
        if s is None or len(s) < 2:
            return 0
        return (s.index[-1].year - s.index[0].year) * 12 + s.index[-1].month - s.index[0].month


def _parse_date(s):
    for f in ("%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(str(s).strip(), f)
        except ValueError:
            pass
    return None


def fetch_scheme_history(code, start="2015-12-01", timeout=30, opener=urllib.request.urlopen):
    """One fund's daily NAV from mfapi.in as a Series (ascending dates). Raises ValueError if the answer is not the expected shape."""
    req = urllib.request.Request(MFAPI_URL.format(code=code), headers={"User-Agent": "Mozilla/5.0"})
    body = json.loads(opener(req, timeout=timeout).read().decode("utf-8", "ignore"))
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise ValueError("unexpected mfapi shape")
    cut = pd.Timestamp(start)
    pts = {}
    for r in rows:
        d, v = _parse_date(r.get("date")), r.get("nav")
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if d is None or v <= 0 or pd.Timestamp(d) < cut:
            continue
        pts[pd.Timestamp(d)] = v
    return pd.Series(pts, dtype=float).sort_index()


def backfill(store, codes, fetcher=fetch_scheme_history, min_months=60, max_seconds=900, pause=0.4, backoff=5.0, save_every=25,
             clock=time.monotonic, sleep=time.sleep):
    """Fill the history of funds that have less than `min_months`. Stops at the time budget (the next run carries on) and saves as it goes.
    Returns {"loaded","skipped","failed","left"}."""
    t0 = clock()
    out = {"loaded": 0, "skipped": 0, "failed": 0, "left": 0}
    saved_at = 0
    todo = []
    for c in codes:
        if c in store.loaded or store.months_of_history(c) >= min_months:
            out["skipped"] += 1
        else:
            todo.append(c)
    try:
        for i, c in enumerate(todo):
            if clock() - t0 > max_seconds:
                out["left"] = len(todo) - i
                break
            try:
                s = fetcher(c)
                if len(s):
                    store.add_points(c, s)
                    store.loaded.add(c)
                    out["loaded"] += 1
                else:
                    out["failed"] += 1
            except Exception:
                out["failed"] += 1
                sleep(backoff)
            if out["loaded"] - saved_at >= save_every:
                store.save()
                saved_at = out["loaded"]
            sleep(pause)
    finally:
        if out["loaded"]:
            store.save()
    return out
