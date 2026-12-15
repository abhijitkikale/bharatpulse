# Rank screens in the EOD dashboard (design, 15 Dec 2026)

Status: **draft for the owner's approval. Nothing built.**

## Why
The owner looked at a public momentum screener (momoindiascreener.in) and wants the same kind of "rank a list of stocks by one factor, then filter" screens in the nightly EOD dashboard. The site is one screen builder with six public example screens; its paid parts (custom screens, backtests) are not copied. The owner's two asks for the layout: keep the **strategies we built ourselves separate** from these rank screens, and make each scanner a **tile that opens its own page: inputs on top, results below** (the owner's phone screenshot of the site's tile list is the model for the tiles).

## Owner's decisions (15 Dec 2026)
* Design all six presets.
* **Do not use the site's person-named screen name** anywhere (page, code, docs). The blended momentum screen is called "Blended Momentum".
* Layout: tiles, click opens that scanner's inputs and then its outputs; our own scanners kept apart from the rank screens.
* Out of scope (unchanged): backtests (none were asked for), the paid-site features we cannot see, any change to live trading, engine or alerts.

## What exists today (checked 15 Dec)
* `data/stock_prices.pkl`: 5 years of adjusted daily closes, 750 stocks (Nifty 500 + Microcap 250, `config.UNIVERSE_FILES`). `data/stock_ohlcv.pkl`: the same stocks with open, high, low, close and **volume** (Yahoo, adjusted). Both are cached between nightly runs.
* `pipeline/compute.build_stocks` already gives each stock beta, volatility (1 year), max drawdown, 1-year high and low, free-float market cap, 50/200-day averages and a 260-day price series. `pipeline/momentum_scorer.py` already ranks on return / volatility and its page code recomputes on the page from raw numbers stored per stock. The same pattern is used here.
* Index files in `data/idx/` carry P/E, P/B and dividend yield (not needed for this work).
* Not held: ETF prices, stocks outside the 750 (the BE-series), price-band (circuit) data, full price history before 5 years.

## The six presets (names are ours)
All six start from the same screen shape: **list of stocks, one ranking factor, a few filters.** Starting values are the public example screens' saved settings, read on 15 Dec.

| # | Name | List | Ranked by | Starting filters |
|---|---|---|---|---|
| 1 | Sharpe Momentum | our 750 (about the Nifty Total Market) | 1-year Sharpe, highest first | 1-year return above 6.5%, median daily traded value at least ₹1 crore, above 200-day average, within 25% of the 1-year high, series EQ or BE |
| 2 | Low Volatility | all-cap list (see below) | 1-year volatility, lowest first | median traded value at least ₹1 crore |
| 3 | Low Beta | all-cap list | beta, lowest first | median traded value at least ₹1 crore, above 200-day average, series EQ |
| 4 | Blended Momentum | all-cap list | average Sharpe over 12, 6 and 3 months, highest first | 1-year return above 6%, median traded value at least ₹1 crore, above 200-day EMA, within 25% of the all-time high, market cap at least ₹900 crore, price at least ₹90, beta at most 1.25, series EQ |
| 5 | Trade-to-Trade (BE) stocks | BE-series stocks | 1-year absolute return, highest first | median traded value at least ₹1 lakh, series BE |
| 6 | ETF Momentum | ETFs | average Sharpe over 12, 9, 6 and 3 months, highest first | 1-year return above 6%, median traded value at least ₹2 crore, within 25% of the all-time high, optional "one ETF per underlying index" |

**Sharpe here means return divided by annualised volatility, with no risk-free rate** (the site's top stock on 14 Dec: 434.62 / 58.39 = 7.44, which matches). The average-Sharpe factors are the mean of that value over each period; the exact volatility window per period is fixed by the parity check below.

### Phasing, because of data
* **Phase 1 (buildable from data we hold):** presets 1, 2, 3 and 4. Preset 4's circuit-count filter is left out (no price-band data); it is shown as "not available" in the input box rather than silently ignored.
* **Phase 2 (needs new data, separate go-ahead):** preset 5 needs the full NSE daily price file for about 2,000 stocks and a way to know each stock's series; preset 6 needs an ETF list and ETF prices. Their tiles are built now but show "data not loaded yet" so the layout is final, and are switched on when the data arrives.
* **All-cap list:** presets 2, 3, 4 use NSE's all-cap list if the archive has it (builder checks); if not, they use our 750 and the page says so on the tile.

## Page layout

### Home of the tab (name: "Scanners")
Two clearly separated groups of tiles, so what we built stays apart from the rank screens:

```
SCANNERS

Our scanners                               (what we built)
+----------------+ +----------------+ +----------------+
| Stand-alone    | | Champion       | | RRG            |
| momentum       | | patterns       | | rotation       |
| 750 stocks     | | 139 setups     | | sectors+stocks |
| rank: score    | | rank: score    | | weekly         |
+----------------+ +----------------+ +----------------+

Rank screens                               (list + factor + filters)
+----------------+ +----------------+ +----------------+
| Sharpe         | | Low            | | Low Beta       |
| Momentum       | | Volatility     | |                |
| List  Total... | | List  All-cap  | | List  All-cap  |
| Rank  Sharpe 1Y| | Rank  Vol 1Y   | | Rank  Beta     |
| Order high-low | | Order low-high | | Order low-high |
+----------------+ +----------------+ +----------------+
| Blended        | | Trade-to-Trade | | ETF Momentum   |
| Momentum       | | (BE) stocks    | | (data later)   |
+----------------+ +----------------+ +----------------+
```

Each tile shows the same three lines as the site's tiles (list, ranking factor, order), plus the as-of date and the number of stocks that pass today. A tile whose data is missing is greyed with the reason.

### A scanner's page (opened by a tile)
```
< All scanners          Sharpe Momentum            as of 11 Dec 2026
[ Inputs ]  collapsed to one summary line once you scroll to results
  List:  [Our 750 v]   Rank by: [Sharpe 1Y v]  Order: [High to low v]
  Filters:  1Y return > [6.5]%   Median traded value >= [1] crore
            Above 200-day average [on]   Within [25]% of 1Y high
            Series [EQ,BE]   ...                    [Reset] [Save]
[ Results ]   188 stocks pass                  [Search] [Export CSV]
  Rank | Symbol | Name | Sharpe 1Y | 1Y return | Vol | Beta | From high | Value cr | Mcap
```
* Inputs are editable boxes saved in the browser with a Reset button (same as the stand-alone momentum scanner). The page re-ranks instantly, because the build stores each stock's raw numbers and the page does filters and ranks.
* Results columns can be sorted and filtered by sector; the screen rank stays visible when you sort another column.
* The momentum and Champion scanners keep their current content; they move to their own tile pages the same way. This design only fixes the tab's structure; the colours, spacing and look come from action 2 (the dashboard redesign with the /ui skill), so nothing here fixes a palette.

## Data and calculation
* **Build (Python, `pipeline/rank_screens.py`)** stores per stock, as small numbers: returns and annualised volatility for 12, 9, 6, 3 months; Sharpe for each; 200-day average and EMA; distance below the 1-year and (5-year) all-time high; share of positive days for 12, 9, 6, 3, 1 months; median daily traded value over a year (adjusted close times volume, Yahoo, approximate); market cap; beta; price; series where known.
* **Page (JavaScript)** applies filters, ranks, builds the table. Python and JavaScript are tested against each other on the same numbers, as the stand-alone momentum scanner already does.
* **Degrades, never fails:** if volume or the all-cap list is missing, that scanner shows "not available today" and the rest of the page and the build still work.
* **Page size:** the 750 stocks times roughly 30 numbers is small (under 1 MB); size is reported after the build.

## Checking against the site (before anything is published)
The six example screens publish their full result tables (Sharpe, volatility, beta, 200-day average, median volume, market cap per stock, as of the same day). The builder compares our numbers against them stock by stock: **Sharpe, volatility, beta and 200-day average must agree closely**; known differences are our free-float market cap, our own all-time high (5 years, not full history) and Yahoo-based traded value. Every difference is either explained on the page's notes line or fixed. The 14 Dec table is the reference; it is fetched once for the test and not shipped or redistributed. The existing tests must stay green (the cloud build runs `pytest tests` first).

## Constraints and risks
* The 5-year history means "all-time high" is really "5-year high"; the filter's label says so.
* Traded value from Yahoo's adjusted close is approximate (the site uses NSE's own price file); ranks near the ₹1 crore line can differ.
* Facts only: the tab carries the not-SEBI-registered banner already on the page; no "buy" wording.
* The working tree holds many uncommitted live-trading changes; this work is committed separately (dashboard files only) and never pushed without the owner's go-ahead. `refresh.yml` changes (if the all-cap list or volume needs them) are reviewed with the owner first.

## Approaches considered
1. **Compute raw numbers in the build, filter and rank in the page (chosen).** Same as the stand-alone scanner: instant re-ranking, small page, one tested pattern.
2. Compute the finished ranked lists in the build for each preset. Rejected: fixed results, the input boxes could not work.
3. Link out to a separate tool. Rejected: the owner wants it in the dashboard.

## Left to the builder
Field names; exact volatility window for the average-Sharpe factors (settled by the parity check); whether the all-cap list exists in the NSE archive; column order; tile wording.

## Calls made by me (the owner can overrule)
Names "Sharpe Momentum", "Blended Momentum", "Trade-to-Trade (BE) stocks"; the tab name "Scanners"; phasing (four now, two when data arrives); circuit filter omitted; the page's "Save" stores in the browser only.

## Status (15 Dec 2026, evening): phases 1 and 2 built locally, nothing committed or pushed
* All six presets are live in the new Scanners tab (tiles; inputs on top, results below; our own scanners in a separate group). Backup of the original dashboard, pipeline, tests and workflow: `backups/pre-rank-screens-20261215/`.
* **Lists:** core 749 stocks; 150 BE-series stocks and 288 ETFs read from NSE's own files (BE = series BE on the newest day; ETF = EQ-series symbols not in NSE's equity list). No all-cap file exists at NSE; its Total Market list is the same 750.
* **Checked against the reference site** (75 stocks of its published 14 Dec table): 12M return median difference 0.003 points, average Sharpe median difference 0.011 (72 of 75 within 0.05; rank correlation 0.999), beta median 0.016, 200-day average 0.3%, traded value median 1.4%. Differences come from Yahoo's dividend-adjusted prices and our beta benchmark (Nifty 50).
* **Left out on purpose:** circuit-count filter and "one ETF per underlying index" (no data). All-time high is a 5-year high.
* **Added by me:** a "Leave out liquid, overnight and gilt funds" box on the ETF screen (on by default), because those funds top any Sharpe ranking.
* Tests: 304 pass (17 new, including the page's JavaScript against a Python reference). Page 12.4 -> 12.7 MB.
* `refresh.yml` gains the cache path `data/bhav/rank_extra_ohlcv.pkl` (the first cloud run downloads about 440 symbols x 5 years once). It is not pushed; reviewed with the owner first.
