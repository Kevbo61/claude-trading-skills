#!/usr/bin/env python3
"""Run an FMP-based skill script on free data instead of the paid FMP API.

The skill's own script runs unchanged. Every HTTP request to
financialmodelingprep.com is answered from a local data pack. With
``--source yahoo`` any price history the pack lacks (or holds stale) is
downloaded from Yahoo Finance and saved into the pack. Endpoints with no free
equivalent (fundamentals, earnings, 13F, COT) get an HTTP 404, which the FMP
clients treat as "no data", and are listed in a summary on stderr. Other HTTP
requests made with ``requests`` are blocked.

Usage::

    run_with_free_data.py --source yahoo --pack market-data \
        --script skills/ftd-detector/scripts/ftd_detector.py -- --output-dir reports/
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from yahoo_source import is_stale as _is_stale  # noqa: E402

FMP_HOST = "financialmodelingprep.com"
PLACEHOLDER_KEY = "free-data-bridge"


class FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, status_code: int, payload: Any, url: str):
        self.status_code = status_code
        self._payload = payload
        self.url = url
        self.text = json.dumps(payload)
        self.content = self.text.encode()
        self.headers = {"Content-Type": "application/json"}
        self.ok = status_code < 400
        self.reason = "OK" if self.ok else "Not Found"
        self.encoding = "utf-8"

    def json(self, **_kw: Any) -> Any:
        return json.loads(self.text)

    def raise_for_status(self) -> None:
        if not self.ok:
            import requests

            raise requests.exceptions.HTTPError(
                f"{self.status_code} {self.reason}: {self.url}", response=self
            )

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_a: Any) -> None:
        pass


class DataPack:
    """Answers FMP endpoints from a pack directory."""

    def __init__(self, root: Path, source: Any = None):
        self.root = root
        self.source = source
        self.served: dict[str, int] = {}
        self.missing: dict[str, int] = {}
        self.unknown_symbols: set[str] = set()
        self._bars: dict[str, list[dict] | None] = {}

    # ---------- data access ----------
    def bars(self, symbol: str) -> list[dict] | None:
        """Bars oldest first, or None when the pack has no file for the symbol."""
        key = symbol.strip().upper()
        if key not in self._bars:
            candidates = {key, key.replace(".", "-"), key.replace("-", ".")}
            found = None
            for c in candidates:
                f = self.root / "prices" / f"{c}.json"
                if f.exists():
                    found = json.loads(f.read_text(encoding="utf-8"))["bars"]
                    break
            if self.source is not None and _is_stale(found):
                found = self._download(key) or found
            self._bars[key] = found
            if found is None:
                self.unknown_symbols.add(key)
        return self._bars[key]

    def _download(self, key: str) -> list[dict] | None:
        """Fetch from the source; batch the whole universe on the first miss."""
        wanted = [key]
        uni = self._json("universe.json")
        if uni and not getattr(self, "_universe_prefetched", False):
            self._universe_prefetched = True
            names = [r["symbol"] for r in uni["rows"]]
            if key in names:
                wanted = [n for n in names if _is_stale(self._cached(n))] or [key]
        fetched = self.source.fetch_bars(wanted)
        source_of = getattr(self.source, "source_of", None)
        (self.root / "prices").mkdir(parents=True, exist_ok=True)
        for sym, bars in fetched.items():
            (self.root / "prices" / f"{sym}.json").write_text(
                json.dumps(
                    {
                        "symbol": sym,
                        "source": source_of(sym)
                        if source_of
                        else getattr(self.source, "name", "unknown"),
                        "bars": bars,
                    }
                ),
                encoding="utf-8",
            )
            if sym != key:
                self._bars[sym] = bars
        return fetched.get(key)

    def _profile(self, symbol: str) -> dict | None:
        f = self.root / "profiles" / f"{symbol.upper()}.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
        prof = self.source.profile(symbol.upper())
        if prof:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(prof), encoding="utf-8")
        return prof

    def _cached(self, symbol: str) -> list[dict] | None:
        f = self.root / "prices" / f"{symbol}.json"
        return json.loads(f.read_text(encoding="utf-8"))["bars"] if f.exists() else None

    def _window(self, symbol: str, params: dict) -> list[dict]:
        rows = self.bars(symbol) or []
        frm, to = params.get("from"), params.get("to")
        if frm:
            rows = [r for r in rows if r["date"] >= frm]
        if to:
            rows = [r for r in rows if r["date"] <= to]
        rows = list(reversed(rows))  # FMP returns most recent first
        ts = params.get("timeseries")
        if ts:
            rows = rows[: int(ts)]
        return rows

    def quote(self, symbol: str) -> dict | None:
        bars = self.bars(symbol)
        if not bars:
            return None
        last = bars[-1]
        prev = bars[-2]["close"] if len(bars) > 1 else last["open"]
        year = bars[-252:]
        closes = [b["close"] for b in bars]
        vols = [b["volume"] for b in bars[-50:]]

        def sma(n: int) -> float | None:
            return round(sum(closes[-n:]) / n, 4) if len(closes) >= n else None

        return {
            "symbol": symbol.upper(),
            "name": symbol.upper(),
            "price": last["close"],
            "open": last["open"],
            "dayHigh": last["high"],
            "dayLow": last["low"],
            "previousClose": prev,
            "change": round(last["close"] - prev, 4),
            "changesPercentage": round((last["close"] / prev - 1) * 100, 4) if prev else 0.0,
            "changePercentage": round((last["close"] / prev - 1) * 100, 4) if prev else 0.0,
            "volume": last["volume"],
            "avgVolume": round(sum(vols) / len(vols)) if vols else 0,
            "yearHigh": max(b["high"] for b in year),
            "yearLow": min(b["low"] for b in year),
            "priceAvg50": sma(50),
            "priceAvg200": sma(200),
            "timestamp": int(
                datetime.fromisoformat(last["date"]).replace(tzinfo=timezone.utc).timestamp()
            ),
            "asOfDate": last["date"],
        }

    def _json(self, name: str) -> Any:
        f = self.root / name
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    # ---------- routing ----------
    def route(self, url: str, params: dict) -> FakeResponse:
        parts = urlsplit(url)
        q = dict(parse_qsl(parts.query))
        q.update({k: str(v) for k, v in (params or {}).items() if v is not None})
        q.pop("apikey", None)
        path = unquote(parts.path).strip("/")
        for prefix in ("stable/", "api/v3/", "api/v4/"):
            if path.startswith(prefix):
                version, rest = prefix.rstrip("/"), path[len(prefix) :]
                break
        else:
            return self._miss(path, url)
        payload = self._dispatch(version, rest, q)
        if payload is None:
            return self._miss(f"{version}/{rest.split('/')[0]}", url)
        self.served[f"{version}/{rest.split('/')[0]}"] = (
            self.served.get(f"{version}/{rest.split('/')[0]}", 0) + 1
        )
        return FakeResponse(200, payload, url)

    def _miss(self, endpoint: str, url: str) -> FakeResponse:
        self.missing[endpoint] = self.missing.get(endpoint, 0) + 1
        return FakeResponse(
            404, {"Error Message": f"'{endpoint}' is not available from TradingView data"}, url
        )

    def _symbols(self, rest: str, q: dict) -> list[str]:
        tail = rest.split("/", 1)[1] if "/" in rest else ""
        raw = q.get("symbol") or q.get("symbols") or tail
        return [s for s in raw.split(",") if s]

    def _dispatch(self, version: str, rest: str, q: dict) -> Any:
        head = rest.split("/")[0]
        if version == "stable" and rest.startswith("historical-price-eod/"):
            return self._stable_history(rest.split("/", 1)[1], q)
        if version == "api/v3" and head in ("historical-price-full", "historical-price"):
            return self._v3_history(rest, q)
        handler = {
            "quote": self._quotes,
            "quote-short": self._quotes,
            "batch-quote": self._quotes,
            "economic-calendar": self._econ,
            "economic_calendar": self._econ,
            "company-screener": self._screener,
            "stock-screener": self._screener,
            "stock_screener": self._screener,
            "profile": self._profiles,
            "profile-bulk": self._profiles,
            "sp500-constituent": self._sp500,
            "sp500_constituent": self._sp500,
        }.get(head)
        return handler(rest, q) if handler else None

    @staticmethod
    def _shape_bar(kind: str, sym: str, r: dict) -> dict | None:
        if kind == "light":
            return {"symbol": sym, "date": r["date"], "price": r["close"], "volume": r["volume"]}
        if kind in ("dividend-adjusted", "non-split-adjusted"):
            return {
                "symbol": sym,
                "date": r["date"],
                "adjOpen": r["open"],
                "adjHigh": r["high"],
                "adjLow": r["low"],
                "adjClose": r.get("adjClose", r["close"]),
                "volume": r["volume"],
            }
        if kind == "full":
            return {"symbol": sym, "adjClose": r["close"], **r}
        return None

    def _stable_history(self, kind: str, q: dict) -> list | None:
        if kind not in ("light", "full", "dividend-adjusted", "non-split-adjusted"):
            return None
        return [
            self._shape_bar(kind, sym, r)
            for sym in self._symbols("x", q)
            for r in self._window(sym, q)
        ]

    def _v3_history(self, rest: str, q: dict) -> dict:
        hist = []
        for sym in self._symbols(rest, q):
            rows = [{"adjClose": r["close"], **r} for r in self._window(sym, q)]
            if rows:
                hist.append({"symbol": sym, "historical": rows})
        if len(hist) == 1:
            return hist[0]
        return {"historicalStockList": hist} if hist else {}

    def _quotes(self, rest: str, q: dict) -> list:
        return [qt for qt in (self.quote(s) for s in self._symbols(rest, q)) if qt]

    def _econ(self, _rest: str, q: dict) -> list | None:
        rows = self._json("econ_calendar.json")
        if rows is None:
            return None
        frm, to = q.get("from", "0000"), q.get("to", "9999") + " 99"
        return [r for r in rows if frm <= r["date"] <= to]

    def _screener(self, _rest: str, q: dict) -> list | None:
        uni = self._json("universe.json")
        if uni is None:
            return None
        rows = uni["rows"]
        for param, field in (("priceMoreThan", "price"), ("volumeMoreThan", "volume")):
            if q.get(param):
                rows = [r for r in rows if (r.get(field) or 0) > float(q[param])]
        return rows[: int(q["limit"])] if q.get("limit") else rows

    def _profiles(self, rest: str, q: dict) -> list | None:
        if self.source is None:
            return None
        return [p for p in (self._profile(s) for s in self._symbols(rest, q)) if p]

    def _sp500(self, _rest: str, _q: dict) -> list | None:
        uni = self._json("universe.json")
        if not uni or not uni.get("is_sp500"):
            return None
        return [{"symbol": r["symbol"], "name": r["companyName"]} for r in uni["rows"]]

    def summary(self) -> str:
        lines = [
            "",
            "[free-data-bridge] data served from pack: "
            + (", ".join(f"{k} x{v}" for k, v in sorted(self.served.items())) or "none"),
        ]
        if self.missing:
            lines.append(
                "[free-data-bridge] NOT available from free data (skill saw 'no data'): "
                + ", ".join(f"{k} x{v}" for k, v in sorted(self.missing.items()))
            )
        if self.unknown_symbols:
            lines.append(
                "[free-data-bridge] symbols missing from the pack: "
                + ", ".join(sorted(self.unknown_symbols))
            )
        return "\n".join(lines)


def install(pack: DataPack) -> None:
    """Route requests' HTTP calls to the pack; block other hosts except Yahoo."""
    import requests

    real_request = requests.sessions.Session.request

    def fake_request(
        self_or_method: Any, method_or_url: Any = None, url: Any = None, **kwargs: Any
    ):
        # Session.request(self, method, url, ...) and requests.request(method, url, ...)
        if url is None:
            method, url = self_or_method, method_or_url
        else:
            method = method_or_url
        host = urlsplit(str(url)).hostname or ""
        if pack.source is not None and (host == "yahoo.com" or host.endswith(".yahoo.com")):
            with requests.Session() as session:
                return real_request(session, method, url, **kwargs)
        if FMP_HOST not in str(url):
            raise RuntimeError(f"free-data-bridge blocks non-FMP HTTP request: {url}")
        if str(method).upper() != "GET":
            return FakeResponse(405, {"Error Message": "read-only"}, str(url))
        return pack.route(str(url), kwargs.get("params") or {})

    requests.sessions.Session.request = fake_request  # type: ignore[assignment]
    requests.request = lambda method, url, **kw: fake_request(method, url, **kw)  # type: ignore[assignment]
    requests.get = lambda url, params=None, **kw: fake_request("GET", url, params=params, **kw)  # type: ignore[assignment]
    requests.api.request = requests.request  # type: ignore[attr-defined]
    requests.api.get = requests.get  # type: ignore[attr-defined]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    passthrough: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, passthrough = argv[:i], argv[i + 1 :]
    p = argparse.ArgumentParser(description="Run an FMP-based skill script on free data.")
    p.add_argument("--pack", default="market-data", help="Data pack directory (cache)")
    p.add_argument("--script", required=True, help="Path to the skill's Python script")
    p.add_argument(
        "--source",
        choices=("pack", "yahoo", "tradestation"),
        default="pack",
        help=(
            "pack: only what the pack holds; yahoo: download missing or stale prices; "
            "tradestation: read-only TradeStation bars via your local tool, Yahoo as backup"
        ),
    )
    p.add_argument("--history-years", type=int, default=3, help="Years of history to download")
    args = p.parse_args(argv)

    pack_dir, script = Path(args.pack).resolve(), Path(args.script).resolve()
    source = None
    if args.source in ("yahoo", "tradestation"):
        from yahoo_source import YahooSource

        source = YahooSource(years=args.history_years)
        if args.source == "tradestation":
            from tradestation_source import TradeStationSource

            source = TradeStationSource(years=args.history_years, fallback=source)
        pack_dir.mkdir(parents=True, exist_ok=True)
    elif not (pack_dir / "prices").is_dir() and not (pack_dir / "econ_calendar.json").exists():
        print(
            f"ERROR: {pack_dir} is not a data pack; build one with tv_pack.py or use --source yahoo",
            file=sys.stderr,
        )
        return 2
    if not script.is_file():
        print(f"ERROR: script not found: {script}", file=sys.stderr)
        return 2

    os.environ.setdefault("FMP_API_KEY", PLACEHOLDER_KEY)
    pack = DataPack(pack_dir, source)
    install(pack)
    atexit.register(lambda: print(pack.summary(), file=sys.stderr))
    sys.argv = [str(script), *passthrough]
    sys.path.insert(0, str(script.parent))
    runpy.run_path(str(script), run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
