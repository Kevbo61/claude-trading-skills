---
name: free-data-bridge
description: Run FMP-based skills (FTD Detector, VCP Screener, Market Top Detector, IBD Distribution Day Monitor, Stockbee screeners and others) on free data instead of a paid FMP subscription. Use when a skill needs FMP_API_KEY and the user has no FMP plan, or asks to use TradeStation, Yahoo Finance or TradingView data. Prices come from the user's read-only TradeStation tool or Yahoo Finance; the economic calendar and stock universes can come from the TradingView connector.
---

# Free Data Bridge

## Overview

Many skills in this repository read market data from the Financial Modeling Prep (FMP) API, which needs a paid key for most uses. This skill runs those skills unchanged on free data:

- `scripts/run_with_free_data.py` starts the target skill's script and answers every FMP request from a local cache folder (the "data pack"). With `--source yahoo` it downloads any missing or stale daily prices from Yahoo Finance and saves them in the pack.
- With `--source tradestation` it reads daily bars through a local read-only TradeStation data tool (`tradestation.py`, found via `TRADESTATION_TOOL_DIR` or the `tradestation` command on PATH) and falls back to Yahoo for anything TradeStation cannot serve. Only `/marketdata/barcharts` is ever requested; credentials stay inside that tool.
- `scripts/tv_pack.py` converts TradingView connector output (economic calendar, screener universe, short price histories) into the same pack.

No order is ever placed: the bridge only answers read requests and refuses anything else.

## When to Use

- A price-based FMP skill is requested and `FMP_API_KEY` is not set.
- The user asks to run a screener or market-timing skill on Yahoo Finance or TradingView data.

## What Works and What Does Not

| Data the skill asks FMP for | Free source | Status |
|---|---|---|
| Daily price history, quotes (derived from the latest bar), 50/200-day averages, 52-week range | TradeStation (read-only tool) or Yahoo Finance | Works |
| Company profile (sector, industry, market cap) | Yahoo Finance | Works, one request per symbol |
| Economic calendar | TradingView connector → `tv_pack.py add-econ` | Works |
| Stock universe (S&P 500 list, screener rows) | TradingView connector → `tv_pack.py add-universe` | Works |
| Fundamentals, earnings calendar, 13F ownership, COT reports | None | Returns "no data"; the skill degrades or stops |

Skills that run fully: `ftd-detector`, `ibd-distribution-day-monitor` (core path), `market-top-detector` (with breadth inputs), `vcp-screener`, `stockbee-momentum-burst-screener`, `stockbee-exhaustion-hammer-screener`, `downtrend-duration-analyzer`, `pair-trade-screener`, `news-reaction-failure-analyzer`, `economic-calendar-fetcher`.
Skills that need fundamentals or earnings data (`canslim-screener`, `earnings-trade-analyzer`, `pead-screener`, `institutional-flow-tracker`, `cot-contrarian-detector`, `value-dividend-screener`, `dividend-growth-pullback-screener`) do not get that data from this bridge.

## Workflow

1. Install dependencies once: `pip install -r skills/free-data-bridge/requirements.txt` plus the target skill's `requirements.txt`.
2. If the target skill needs a stock universe (for example `vcp-screener` default S&P 500, or `--fmp-universe` flags), build it with the TradingView connector:
   - Call `run_screener` with `filters={"index": "S&P 500"}`, `columns=["name","close","volume"]`, `limit=600`.
   - Save the raw JSON response to a file and run `python3 skills/free-data-bridge/scripts/tv_pack.py add-universe --pack market-data --input <file> --sp500`.
3. If the target skill is `economic-calendar-fetcher`, call the TradingView `get_economic_calendar` tool for the window, save the response, and run `tv_pack.py add-econ --pack market-data --input <file>`.
4. Run the target skill through the bridge:
   ```bash
   python3 skills/free-data-bridge/scripts/run_with_free_data.py --source tradestation --pack market-data \
     --script skills/ftd-detector/scripts/ftd_detector.py
   ```
   Use `--source tradestation` when the read-only TradeStation tool is installed and signed in (check with `tradestation status`); otherwise use `--source yahoo`. If an index symbol fails on TradeStation, set `TRADESTATION_SYMBOL_MAP` (for example `^IXIC=$COMPX`) or let the Yahoo fallback serve it.
   Add `--` followed by the target script's own options (for example its output directory); everything after `--` is passed to the target script unchanged.
5. Read the `[free-data-bridge]` lines at the end of stderr. They list which data was served, which endpoints had no free equivalent, and which symbols could not be found. State any gaps in the final report.

## Notes

- The pack is a cache: later runs reuse fresh prices and only download what is missing or older than the previous trading day. Delete `market-data/prices/` to force a full refresh.
- Yahoo Finance data is free and unofficial. It can be delayed or briefly unavailable, and the latest bar during market hours is still forming. Prices are split-adjusted; `adjClose` is also dividend-adjusted.
- TradingView price history passes through the conversation, so use `tv_pack.py add-ohlcv` only for a few symbols with short windows. Use Yahoo for anything larger.
- Yahoo Finance is not reachable from some cloud sandboxes; run on the user's own computer when downloads fail.
