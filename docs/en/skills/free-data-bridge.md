---
layout: default
title: "Free Data Bridge"
grand_parent: English
parent: Skill Guides
nav_order: 33
lang_peer: /ja/skills/free-data-bridge/
permalink: /en/skills/free-data-bridge/
generated: true
---

# Free Data Bridge
{: .no_toc }

Run FMP-based skills (FTD Detector, VCP Screener, Market Top Detector, IBD Distribution Day Monitor, Stockbee screeners and others) on free data instead of a paid FMP subscription. Use when a skill needs FMP_API_KEY and the user has no FMP plan, or asks to use TradeStation, Yahoo Finance or TradingView data. Prices come from the user's read-only TradeStation tool or Yahoo Finance; the economic calendar and stock universes can come from the TradingView connector.
{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[Download Skill Package (.skill)](https://github.com/tradermonty/claude-trading-skills/raw/main/skill-packages/free-data-bridge.skill){: .btn .btn-primary .fs-5 .mb-4 .mb-md-0 .mr-2 }
[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/free-data-bridge){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

Many skills in this repository read market data from the Financial Modeling Prep (FMP) API, which needs a paid key for most uses. This skill runs those skills unchanged on free data:

- `scripts/run_with_free_data.py` starts the target skill's script and answers every FMP request from a local cache folder (the "data pack"). With `--source yahoo` it downloads any missing or stale daily prices from Yahoo Finance and saves them in the pack.
- With `--source tradestation` it reads daily bars through a local read-only TradeStation data tool (`tradestation.py`, found via `TRADESTATION_TOOL_DIR` or the `tradestation` command on PATH) and falls back to Yahoo for anything TradeStation cannot serve. Only `/marketdata/barcharts` is ever requested; credentials stay inside that tool.
- `scripts/tv_pack.py` converts TradingView connector output (economic calendar, screener universe, short price histories) into the same pack.

No order is ever placed: the bridge only answers read requests and refuses anything else.

---

## 2. When to Use

- A price-based FMP skill is requested and `FMP_API_KEY` is not set.
- The user asks to run a screener or market-timing skill on Yahoo Finance or TradingView data.

---

## 3. Prerequisites

- Free Yahoo Finance daily prices and profiles via yfinance; no key; Read-only TradeStation daily bars via the user's local tradestation tool; Yahoo fallback; TradingView connector output converted with tv_pack.py (economic calendar, screener universe)
- Python 3.9+ recommended

---

## 4. Quick Start

```bash
python3 skills/free-data-bridge/scripts/run_with_free_data.py --source tradestation --pack market-data \
     --script skills/ftd-detector/scripts/ftd_detector.py
```

---

## 5. Workflow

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

---

## 6. Resources

**Scripts:**

- `skills/free-data-bridge/scripts/run_with_free_data.py`
- `skills/free-data-bridge/scripts/tradestation_source.py`
- `skills/free-data-bridge/scripts/tv_pack.py`
- `skills/free-data-bridge/scripts/yahoo_source.py`
