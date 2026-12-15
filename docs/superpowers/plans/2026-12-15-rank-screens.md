# Rank screens (Scanners tab) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native, one session). Steps use checkbox syntax.

**Goal:** A "Scanners" tab in the EOD dashboard: tiles that open six rank screens (inputs on top, results below), kept separate from our own scanners.

**Architecture:** The nightly build (Python) stores raw per-stock numbers; the page (JavaScript) filters and ranks, so every input re-ranks instantly. Same pattern as the stand-alone momentum scanner.

**Tech Stack:** pandas, yfinance (already used), NSE archive files, vanilla JS in `pipeline/template.html`, pytest + node for the Python-vs-JS check.

**Spec:** `docs/superpowers/specs/2026-12-15-rank-screens-design.md`

## Global Constraints
* Names: "Sharpe Momentum", "Low Volatility", "Low Beta", "Blended Momentum", "Trade-to-Trade (BE) stocks", "ETF Momentum". **No person's name anywhere** (page, code, docs, tests).
* Backup of the original dashboard, pipeline, tests and workflow: `backups/pre-rank-screens-20261215/` (done before any change).
* Never fail the build: every new part returns `None` / "not available today" on any error; the rest of the page stays.
* Facts-only wording; the existing banner already says not investment advice. No backtests. No change to live trading, engine or alerts.
* Return windows are **calendar** windows (last date minus N months, first close on or after that date; checked exactly against the reference site). Volatility = std of daily **log** returns (ddof 1) x sqrt(252) x 100 over the same window. Sharpe = return % / volatility %. Average Sharpe = mean of the per-window Sharpes.
* Only the existing 750-stock list for presets 1-4 (NSE has no all-cap file; its Total Market list is the same 750). Nothing is committed or pushed without the owner's go-ahead.

## Review Focus
* A stock with fewer closes than a window needs gets `None` for that window and is excluded only from presets that rank on it (test: short-history stock).
* Zero-volatility or flat price series (ETFs that barely move): no divide-by-zero (test).
* Missing volume / missing market cap: the stock fails a filter that needs it rather than silently passing (test).
* Inputs left blank or non-numeric on the page behave as "no filter" (node test).
* A preset whose data is absent (BE / ETF) shows a greyed tile with the reason, never an empty table with no explanation (page check).

## File structure
* Create `pipeline/rank_screens.py`: raw metrics, row layout, universes, `build_page`.
* Create `tests/test_rank_screens.py`: Python tests and the node check of the page's JS.
* Modify `pipeline/fetch.py`: `fetch_rank_extra(symbols)` (BE and ETF price cache, EQUITY_L list).
* Modify `pipeline/compute.py` (`assemble`) and `pipeline/run.py`: add `rank` to the page data.
* Modify `.github/workflows/refresh.yml`: cache path for the new price file.
* Modify `pipeline/template.html`: Scanners tab, tiles, scanner page, `/*RK-BEGIN*/ ... /*RK-END*/` pure functions.

### Task 1: Raw metrics (`pipeline/rank_screens.py`)
**Interfaces — Produces:**
* `WINDOWS = {"12M":12,"9M":9,"6M":6,"3M":3,"1M":1}` (calendar months; order fixed, the page uses it)
* `raw_metrics(close: pd.Series, volume: pd.Series|None, bench_ret: pd.Series|None, asof) -> dict|None` with keys: `price, ret{w}, vol{w}, sharpe{w}, pos{w}, beta, ma200, ema200, below_hi1y, below_hi5y, medval_cr`
* `ROW_COLS` (list of column names in the stored array order) and `to_row(raw, name, industry, mcap_cr, series) -> list`
- [ ] Test: `test_return_window_is_calendar` (synthetic closes, 12M return equals `close[last]/first close on/after last-12 months - 1`), `test_vol_is_log_std`, `test_short_history_gives_none_for_long_windows`, `test_flat_series_no_crash`, `test_positive_days_share`, `test_below_high`, `test_median_traded_value_crore` (close*volume/1e7), `test_row_json_serialisable`
- [ ] Implement; run `pytest tests/test_rank_screens.py -q`, expect all pass.

### Task 2: Universes and data (`fetch.py`, `rank_screens.py`)
**Interfaces — Produces:** `fetch.fetch_rank_extra(be_syms, etf_syms) -> (ohlcv_frame|None, status)` cached in `data/bhav/rank_extra_ohlcv.pkl` (first run 5 years, later runs last 10 days); `rank_screens.extra_universes(bhav, equity_l) -> {"BE": [...], "ETF": [...]}` (BE = series BE on the newest day; ETF = EQ-series symbols in the price file that are not in NSE's equity list).
- [ ] Test `test_extra_universes` with small frames: BE picked, ETF = EQ not in equity list, symbols with no volume dropped.
- [ ] Implement; EQUITY_L fetched from the NSE archive with a saved copy `data/cons/EQUITY_L.csv`.

### Task 3: Page data and build wiring
**Interfaces — Produces:** `rank_screens.build_page(px, ohlcv, extra_ohlcv, bench, stocks, mcap, bhav, equity_l) -> dict|None` = `{"cols": ROW_COLS, "windows": [...], "rows": {sym: row}, "uni": {"core": [syms], "BE": [syms], "ETF": [syms]}, "asof": "..."}`; `compute.assemble(..., rank=...)` adds `"rank"` to the payload.
- [ ] Test `test_build_page_never_raises` (empty inputs return None), `test_build_page_rows_match_raw`.
- [ ] Wire in `run.py` (fetch extra, pass into assemble); add the cache path to `refresh.yml`.

### Task 4: The page
- [ ] Add nav tab "Scanners" before "Momentum Stocks". Tab has two tile groups: **Our scanners** (stand-alone momentum, Champion patterns, RRG; a tile jumps to the existing tab and card) and **Rank screens** (the six presets).
- [ ] Pure functions between `/*RK-BEGIN*/` and `/*RK-END*/`: `rkSharpeAvg(row, windows)`, `rkRun(rowsObj, uni, cfg) -> [{k, rank, value, ...}]` applying filters and ranking; blanks mean "no filter".
- [ ] Scanner page: summary header, inputs (list, factor, order, each filter; Reset; saved in the browser per screen), results table (rank, symbol, name, factor value, 1Y return, vol, beta, from 1Y high, traded value, mcap), search box, sector filter, CSV export.
- [ ] Greyed tile with reason when a preset's data is missing.
- [ ] Test `test_page_matches_python` (node): `rkRun` and a Python reference give the same ranks for each preset on the same random rows; `test_blank_filters_mean_no_filter`.

### Task 5: Check, build, report
- [ ] Compare our numbers with the reference site's published tables for the same day (scratch script, outside the repo); list the differences.
- [ ] Full test run (`pytest tests`), local build, look at the tab on a wide and a narrow screen, report page size.
- [ ] Update the spec status, memory; leave everything uncommitted and report.
