"""One-off helper: load (or resume loading) every in-scope mutual fund's NAV history from mfapi.in, then write the page's data files.
Safe to run again: funds already loaded are skipped and it saves as it goes.   python tools/mf_first_load.py [minutes]   (default 25)
The nightly build does the same thing within a 15-minute budget, so on the cloud a fresh cache simply fills in over a couple of nights."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import mf_universe, mf_history, mf_site

minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 25
store = mf_history.NavStore().load()
uni = mf_universe.build_universe(mf_universe.fetch_navall())
print(f"{len(uni)} funds in scope; {len(store.loaded)} already loaded", flush=True)
added = store.update_from_daily(uni)
live = mf_site.active(uni, store)
bf = mf_history.backfill(store, [f["code"] for f in live], max_seconds=minutes * 60, pause=0.3)
store.save()
print("history:", bf, "| new NAV points from the daily file:", added, flush=True)
print("site:", mf_site.build_mf(uni, store, loading={"left": bf["left"] + bf["failed"], "total": len(live)}), flush=True)
