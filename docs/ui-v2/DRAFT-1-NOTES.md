# BharatPulse UI v2: first draft (19 Dec 2026)

Branch `ui-v2-draft` in the clean worktree. Not committed, not pushed, live site untouched.
Preview of the draft (my PC only): http://localhost:8765/_preview/index.html

## What changed
- **Look**: colours taken from the logo. Orange = brand, selected, "you are here". Green / red = up / down only. Ground is a green-black ink. Heading font Bricolage Grotesque (same as the medical app, embedded in the page, 55 KB); tables and body use the system font.
- **One heading scale** on every tab (root size grows 14px phone to 16px wide screen):
  section heading (Breadth & Trend...) > card title > sub-block title (tiles, rank tiles, group labels) > body/table > label/hint > micro. Section headings are now larger than card titles (before, they were smaller).
- **Contrast**: all body, secondary and muted text is 4.5:1 or better on every surface (muted 5.2-7.3, secondary 8.6-12, main 12.5-17.5). White text in heat-map cells re-checked: 5.0 (green), 5.9 (red), 13.8 (middle).
- **Movement** (all switch off with the About page switch or the phone's "reduce motion" setting): header colour line sweeps in once, tab content rises, cards enter in sequence, charts draw in left to right, charts morph when you change period, tile numbers count up the first time a tab opens, sliding marker under the current tab, press/hover feedback, slide-in drawer, sheet-style pop-outs.
- **About page** (gear icon, top right): data health (13/14 sources, warnings first), build times, display switches (motion, clear saved choices), the read-this-first notice, sources, credit. The old footer table and the yellow banner are gone; a small "Being verified" pill in the header opens the same page.
- **Layouts**: laptop (one-row header, 12-column grid), tablet (two-column pairs kept down to 860px, bigger touch targets), phone portrait (bottom tab bar with icons, header scrolls away, 2-column tiles, pop-outs open as bottom sheets, safe-area spacing).
- Series colours remapped to the new palette; Brent line is now blue so it is not confused with orange Nifty.

## Health check (is the page heavy?)
Measured on the draft with live data:
- File: 12.9 MB (about 4.4 MB over the wire with gzip). Plotly 4.8 MB (1.5 gz). Data 7.7 MB (2.7 gz). Our own code 0.2 MB.
- Inside the data: stocks 58%, RRG 22%, indices 11%, everything else under 10%.
- Runtime: page ready in 0.9 s on this PC; 74 MB script memory; 4,900 page elements at start, 10,100 after visiting every tab. Slowest tabs to draw: Sectors 0.5 s, Options 0.34 s, Activity 0.19 s. (A phone will be 3-5x slower.)
### Ways to lighten (not done yet, need your OK)
1. Load the big data blocks only when needed, like the Mutual Funds files: RRG (1.7 MB) and per-stock history (4.5 MB) into separate files fetched on first use. Start-up download drops from 12.9 MB to roughly 5 MB.
2. Smaller Plotly: a charts-only build is about 1 MB instead of 4.8 MB (needs a download, so I will ask first).
3. Trim stock history to the longest period any chart really shows.
4. Draw the Sectors tab's RRG only when scrolled to (already done for Breadth and Flows).
Together these should take the first open on a phone from "slow" to a few seconds.

## Not done in this draft
- Light theme. Chart series colours beyond the main ones, per-chart colour tuning. Fund page, drawer and Options page layout polish on phone. Independent design review (the skill's finish reviewer) and DESIGN.md. Real-phone testing.


## Update 19 Dec (after owner answers)
Owner: dark only; header text beside logo reads "Based on <date> data"; scroll-away header on phones; consistent chart colours; go ahead with lightening, without breaking the flow; Remote Control on.
- Header now says "Based on 17 Dec 2026 data" (two dates shown only if indices and stocks differ). The "Being verified" pill stays (opens About).
- **Colours made consistent**: every chart, table cell and marker now draws from one set: green up, red down, orange brand/primary, blue second series, violet third, yellow caution, grey neutral. 63 stray colours replaced (RRG quadrants, advance/decline, golden cross tables, options lines and so on).
- **Lightening (done)**:
  1. Charts-only Plotly 4.1.1 (same version, from the official Plotly CDN, 1.5 MB instead of 4.8 MB). Every chart type we draw (bar, line, candlestick) is covered; a test fails if a new type is added.
  2. Per-stock price lines (4.1 MB) and the rotation-graph data (1.7 MB) are now separate files (`/d/stockpx.json`, `/d/rrg.json`) fetched in the background about 2.5 s after the page draws, or the moment a stock pop-up / the Sectors rotation chart needs them ("Loading..." text, then the chart; a clear message if the file cannot be fetched).
  3. First download: 12.9 MB -> 3.8 MB (about 1.4 MB gzipped). The rest arrives silently after the first screen.
  - The cloud build (GitHub Actions) makes the split; a build on the owner's PC keeps everything inline so a double-clicked dashboard.html still works. `refresh.yml` has one new line to copy `data/site_data` to `_site/d` (cache list untouched).
  - Checked: all tabs draw the same number of charts as before, no console errors, stock pop-up, quick open/close/open during loading, simulated slow and failed loads, rotation chart, and the inline build.
