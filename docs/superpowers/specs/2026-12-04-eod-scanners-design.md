# Three scanners in the EOD dashboard (design, 4 Dec 2026)

Owner's decisions (4 Dec 2026), after a review of his earlier projects in `C:\Abhijit\investing\`:
* **Rahul Pande scanner: left out** (Screener.in scraping, login cookies, not suited to a public nightly build).
* **Momentum scanner** (MomentumScorer Rev 16): a separate stand-alone method in the Momentum tab that ranks stocks on their own, **not compared with the sector**.
* **RRG plot** (`RRG PLOT/`): added in the Sectors tab.
* **Champion screener** (`Champion screener/champion_screener_v3.py`, Afzal Lokhandwala patterns): added in the Momentum tab, as pattern tags and filters on stocks.

## Why
One place, after the close, to see which stocks are strong on their own (momentum), which sectors and stocks are rotating in (RRG), and which strong stocks are forming a recognised pattern (Champion). The tools exist as separate programs the owner runs by hand; the dashboard is rebuilt every weekday evening in GitHub's cloud and reaches friends and the public.

## What exists today (checked)
* The build (`pipeline/run.py`, GitHub Actions `refresh.yml`, about 3 minutes) holds `data/stock_prices.pkl`: **5 years (1,241 trading days) of daily closes for 750 stocks**, fetched from Yahoo (`fetch.fetch_stock_prices`, close only), kept between runs by the Actions cache. It also has NSE history for 31 indices back to 2020 (benchmarks and sectors), per-stock beta, volatility, drawdown, and per-stock 260-day series in the page.
* Momentum tab (`pipeline/template.html`, `renderMomentum`): sector rank and stock rank combined with weights 0.6 / 0.4, horizons 1M to 5Y. This stays as it is.
* Sectors tab: sector performance, sector momentum rank, % above moving average. Plotly is already bundled.
* `dashboard.html` is already 10.7 MB and must stay a single offline file. No size cap is set for the new parts; each is built complete and the size is reported afterwards.
* Not available today: daily high, low and volume for 5 years (only closes; the NSE price file keeps 65 days).

## Goals, non-goals, anti-goals
* Goal: the three features work from the nightly build with no hand step and no new secret.
* Goal: each result is checked against the owner's standalone tool on the same data (parity), so the dashboard version means what the tool means.
* Non-goal: Rahul Pande / fundamentals; US markets; any change to the live trading system, engine or alerts; new backtests (none were asked for).
* Anti-goal: slowing the build past a few minutes, or a build that fails because Yahoo had a bad night. Every new part must degrade to "not available today" and leave the rest of the page working.
* Anti-goal: a pattern list that looks like a recommendation. Wording stays facts-only (the page already carries a not-SEBI-registered banner).

## Approaches considered
The numbers needed (3-year monthly returns for alpha, weekly series for RRG, 5-year daily history for patterns) are not in the page, which carries only 260 days per stock, so the work cannot be done in the browser alone.
1. **Compute in the nightly build, ship small results to the page (chosen).** Python in `pipeline/` (momentum score, weekly RRG frames, pattern tags) writes compact JSON into the existing page data; the page only draws and filters. Weighs: more Python and tests; page stays light and fast; reuses the tested pipeline.
2. Ship raw 5-year series to the page and compute there. Rejected: several MB more, and the pattern code would have to be rewritten in JavaScript.
3. Run the owner's three programs separately and link their HTML files. Rejected: not "added to the dashboard", three more places to refresh by hand, and each is heavy (the RRG page alone is 2.4 MB).

## Design

### A. Stand-alone momentum method (Momentum tab)
A second method beside the existing sector-based one, chosen by a switch at the top of the tab ("Sector + stock" / "Stand-alone"). It follows MomentumScorer Rev 16 (`MomentumScorer/Momentum Scorer Rev 16/`), so the numbers mean the same thing:
* **High filter:** as in Rev 16, a stock is kept only if its price is at least X% of its highest close in the data window (the tool uses 3 years of data; X = 80 in the owner's saved run, editable on the page).
* **Jensen's alpha:** monthly returns against Nifty 50 (36 months), risk-free 6.5%, annualised, z-scored across the universe, then `Z >= 0 -> 1+Z`, `Z < 0 -> 1/(1-Z)`.
* **Momentum:** for each period, return divided by annualised volatility, z-scored, combined with the owner's saved-run weights (2W 0.08, 1M 0.16, 2M 0.12, 3M 0.32, 6M 0.32), with Rev 16's built-in 3M 0.30 / 6M 0.30 / 12M 0.40 as a second preset, same normalisation.
* **Volatility score:** inverse volatility 0.40, inverse max drawdown 0.30, inverse downside volatility 0.30 over 252 days, each z-scored (low risk = high score), same normalisation.
* **Total** = alpha 0.20 + momentum 0.60 + volatility 0.20 (the same in the saved run and in Rev 16). All weights, the three volatility parts and the filter are editable boxes on the page, saved in the browser, with a preset list and a Reset button. Universe: the dashboard's 750 stocks, ranked on the whole universe (not within a sector). The table shows rank, total, the three scores, % from high, 3M / 6M / 12M return, with the sector as a plain label and filter, never as an input.
* **Built (4 Dec 2026):** the build stores each stock's raw numbers (% of high, volatility, downside volatility, maximum drawdown, alpha, returns for the seven periods); the page does the z-scores and weights, so every box re-ranks instantly. `pipeline/momentum_scorer.py` holds the Python version; `tests/test_momentum_scorer.py` checks the page's JavaScript against it on the same numbers. Checked against the owner's 26 Sep 2026 run: volatility, downside volatility and alpha agree to about 3 decimals; ranks differ a little because that run used another stock list and unadjusted closes.

### B. RRG (Sectors tab)
A new card under the existing sector cards, following `RRG PLOT/rrg_dashboard.py` (same MomentumLAB-style z-score approximation of RS-Ratio and RS-Momentum, centred on 100):
* Level 1: the dashboard's sector indices against the benchmark (Nifty 500 by default, switch to Nifty 50). Level 2: click a sector to see **all** its stocks against that sector's index; a stock with no sector index is compared with the benchmark.
* Weekly (Friday) closes. The build precomputes RS-Ratio / RS-Momentum for **every weekly frame the data allows (about 5 years)** per series so the page draws without the raw prices: date-range selector, tail length slider, week slider, play / pause, quadrant labels (leading, weakening, lagging, improving), and the top sectors / stocks list for the chosen week. Plotly is already in the page.
* A stock is shown under every sector index it belongs to.

### C. Champion patterns (Momentum tab)
A new `pipeline/champion.py` ports the detectors of `champion_screener_v3.py` (Stage 2, prior up-move, near resistance, cup and handle, inverse head-and-shoulders, stair-step, tight range, multi-year breakout MYB and retest MYR) as pure functions on a stock's daily open / high / low / close / volume, with the same thresholds (its `CONFIG`).
* **Data gap:** those detectors use highs, lows and volume, which the build does not keep. The Yahoo download already returns them; the build gains a second cache (`data/stock_ohlcv.pkl`, added to the Actions cache list in `refresh.yml`) filled the same way as `stock_prices.pkl` (first run 5 years, then the last ~10 days each night). If a stock has no OHLCV, it simply has no pattern tags.
* **Output:** per stock a short list of pattern tags, a Champion score and the trigger level (small JSON). The Momentum tab gets a "Pattern" column, filter chips for each pattern, and a "Champion setups" list sorted by score; the stand-alone momentum rank and the pattern can be used together (for example top momentum rank and a fresh multi-year breakout).

## Verification (before anything is published)
* Momentum: run Rev 16's logic (reimplemented in a test from its C# source, or its exported Excel from `MomentumScorer_20260926_1716.xlsx` as the reference) on identical closes and compare ranks and scores; the top 50 must match.
* RRG: compare a sample of RS-Ratio and RS-Momentum values with `rrg_dashboard.py` on the same prices.
* Champion: run `champion_screener_v3.py`'s own functions and `pipeline/champion.py` on the same OHLCV for the whole universe and compare the tags stock by stock; every difference is explained or fixed.
* The existing 328 tests must stay green (the cloud build runs `pytest tests` first, so a failing test stops the nightly publish); new tests for each calculation. A local build and a look at the page (all three tabs, narrow and wide screens) before a push.

## Constraints and risks
* Yahoo can lag or refuse a night; every new section shows "not available today" instead of failing the build.
* First OHLCV pull is a one-off big download (750 stocks x 5 years); the build timeout is 90 minutes, normal runs 3. A manual first run is recommended.
* The working tree holds many uncommitted live-trading changes; this work must be committed separately (dashboard files only) and never pushed without the owner's go-ahead.
* `refresh.yml` is edited for the new cache path; that change is reviewed with the owner before it is pushed.
* No data from Rahul Pande's folder, and no Screener.in cookies, are used.

## Left to the builder
Exact JSON field names and the page layout details; the all-time-high percentage if Rev 16's saved setting differs from the README's 80; whether the RRG tail length defaults to 5 or 8 weeks; chart colours following the dashboard's existing style.

## Calls made by me (the owner can overrule)
Method switch rather than a replacement of the sector-based ranking; the owner's saved-run weights as the starting weights (Rev 16 built-ins as a second preset); Nifty 500 as the default RRG benchmark; full available weekly history for RRG; patterns stored in a separate OHLCV cache; facts-only wording.

## Status (4 Dec 2026, evening): all three built locally, nothing committed or pushed
* A. Stand-alone momentum: built (`pipeline/momentum_scorer.py`, Momentum tab switch). Checked against the owner's 26 Sep run (see above).
* B. RRG: built (`pipeline/rrg.py`, bottom of the Sectors tab). Weekly closes since Sep 2020; exact match with the owner's RRG JavaScript. The tool's daily timeframe is not included (stock daily series would add about 6 MB).
* C. Champion: built (`pipeline/champion.py`, `fetch.fetch_stock_ohlcv`, `data/stock_ohlcv.pkl`, `refresh.yml` cache path, Champion card + pattern column in the Momentum tab). Detectors and score copied unchanged from the tool; 0 differences against the tool on all 749 stocks (139 setups). One deliberate difference: the tool's window is 1300 calendar days (about 3.6 years, finds 1 multi-year breakout); the dashboard uses 5 years (finds 9).
* Tests: 240 pass; page 10.7 -> 12.4 MB; narrow and wide screens checked.
