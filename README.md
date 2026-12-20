# BharatPulse — India Markets Dashboard

Live: https://abhijitkikale.github.io/bharatpulse/ (rebuilt every weekday evening by GitHub Actions)

An end-of-day dashboard for Indian markets. For information only, not investment advice.

## What it shows
- **Overview, Sectors, Market Activity:** index and sector performance, breadth, FII / DII flows, valuation and a sector rotation graph.
- **Stock Scanners:** momentum, pattern and rank screens.
- **Mutual Funds:** fund ratings and model portfolios.
- **Risk Monitor, Options:** risk gauges, option open interest and gamma levels.

## How it works
- **Nightly build:** `pipeline/` gets public market data, works everything out and publishes one page.
- **Live helper, stream page, journal, alerts, order automation, snap video:** private tools that run only on the owner's PC and are not documented here.
- **TradingView indicators:** Pine scripts in `tradingview/` that draw the levels on a chart.
- **Tests:** `python -m pytest tests`.
