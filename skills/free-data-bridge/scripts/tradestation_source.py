"""Daily prices from TradeStation, through the user's existing read-only tool.

``run_with_free_data.py --source tradestation`` imports a local read-only
``tradestation.py`` data tool (the folder in ``TRADESTATION_TOOL_DIR``, or the
folder of the ``tradestation`` command on PATH) and uses only its ``api_get`` helper
for ``/marketdata/barcharts`` requests. The tool's own sign-in handles tokens;
this module never reads credentials and never calls account or order endpoints.

Symbols TradeStation cannot serve fall back to another source (Yahoo by
default), and so do company profiles.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import urllib.parse
from pathlib import Path
from typing import Any

READ_ONLY_PREFIX = "/marketdata/barcharts/"

# FMP index symbols -> TradeStation symbols. Override or extend with
# TRADESTATION_SYMBOL_MAP="^IXIC=$COMPX,^DJI=$INDU". ($COMPQ is refused as an invalid
# symbol; TradeStation lists the Nasdaq Composite as $COMPX and the Russell 2000 as $RUT.)
INDEX_MAP = {
    "^GSPC": "$SPX.X",
    "^VIX": "$VIX.X",
    "^NDX": "$NDX.X",
    "^IXIC": "$COMPX",
    "^DJI": "$INDU",
    "^RUT": "$RUT",
}


def ts_symbol(fmp_symbol: str, overrides: dict[str, str] | None = None) -> str:
    sym = fmp_symbol.strip().upper()
    table = {**INDEX_MAP, **(overrides or {})}
    if sym in table:
        return table[sym]
    return sym.replace("-", ".")


def parse_overrides(text: str | None) -> dict[str, str]:
    out = {}
    for part in (text or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().upper()] = v.strip()
    return out


def _tool_from_command() -> Path:
    """Find tradestation.py behind the `tradestation` command (symlink or wrapper script)."""
    command = shutil.which("tradestation")
    if not command:
        return Path("tradestation-command-not-on-PATH") / "tradestation.py"
    real = Path(command).resolve()
    if real.suffix == ".py":
        return real
    if (real.parent / "tradestation.py").is_file():
        return real.parent / "tradestation.py"
    try:  # a small shell wrapper that names the script
        for word in real.read_text(errors="replace").split():
            word = os.path.expanduser(os.path.expandvars(word.strip("\"'")))
            if word.endswith("tradestation.py") and Path(word).is_file():
                return Path(word)
    except OSError:
        pass
    return real.parent / "tradestation.py"


def load_tool(tool_dir: Path | None = None) -> Any:
    """Import the user's tradestation.py without running its CLI."""
    folder = tool_dir or os.environ.get("TRADESTATION_TOOL_DIR")
    path = Path(folder) / "tradestation.py" if folder else _tool_from_command()
    if not path.is_file():
        print(
            f"ERROR: TradeStation tool not found at {path}. Set TRADESTATION_TOOL_DIR "
            "to the folder holding tradestation.py, or use --source yahoo.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    spec = importlib.util.spec_from_file_location("_kgk_tradestation_tool", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "api_get", None)):
        print(f"ERROR: {path} has no api_get(); cannot read TradeStation data.", file=sys.stderr)
        raise SystemExit(2)
    return module


def bars_from_tradestation(raw: list[dict]) -> list[dict]:
    rows = []
    for b in raw or []:
        try:
            rows.append(
                {
                    "date": str(b["TimeStamp"])[:10],
                    "open": float(b["Open"]),
                    "high": float(b["High"]),
                    "low": float(b["Low"]),
                    "close": float(b["Close"]),
                    "volume": float(b.get("TotalVolume") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    rows.sort(key=lambda r: r["date"])
    return rows


class TradeStationSource:
    """Read-only TradeStation daily bars with a fallback source for the rest."""

    name = "tradestation"

    def __init__(self, years: int = 3, fallback: Any = None, tool: Any = None):
        self.years = years
        self.fallback = fallback
        self._tool = tool
        self.overrides = parse_overrides(os.environ.get("TRADESTATION_SYMBOL_MAP"))
        self.served = 0
        self.failed: set[str] = set()
        self.fell_back: set[str] = set()

    @property
    def tool(self) -> Any:
        if self._tool is None:
            self._tool = load_tool()
        return self._tool

    def _get(self, path: str, params: dict) -> Any:
        if not path.startswith(READ_ONLY_PREFIX):  # belt and braces: market data only
            raise RuntimeError(f"refusing non-market-data path {path}")
        return self.tool.api_get(path, params)

    def fetch_bars(self, symbols: list[str]) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        missing: list[str] = []
        barsback = max(60, int(self.years * 252))
        for sym in dict.fromkeys(symbols):
            ts = ts_symbol(sym, self.overrides)
            try:
                data = self._get(
                    READ_ONLY_PREFIX + urllib.parse.quote(ts),
                    {"interval": 1, "unit": "Daily", "barsback": barsback},
                )
                bars = bars_from_tradestation((data or {}).get("Bars", []))
            except (RuntimeError, OSError) as exc:
                print(f"[free-data-bridge] TradeStation {ts}: {exc}", file=sys.stderr)
                bars = []
            if bars:
                out[sym] = bars
                self.served += 1
            else:
                missing.append(sym)
        if missing and self.fallback is not None:
            got = self.fallback.fetch_bars(missing)
            out.update(got)
            self.fell_back.update(got)
            missing = [m for m in missing if m not in got]
        self.failed.update(missing)
        if out or missing:
            print(
                f"[free-data-bridge] TradeStation served {len(out) - len(self.fell_back & set(out))}, "
                f"fallback served {len(self.fell_back & set(out))}, missing {len(missing)}",
                file=sys.stderr,
            )
        return out

    def source_of(self, symbol: str) -> str:
        """Which source actually served a symbol's bars (for the pack's label)."""
        if symbol in self.fell_back and self.fallback is not None:
            return getattr(self.fallback, "name", "fallback")
        return self.name

    def profile(self, symbol: str) -> dict | None:
        return self.fallback.profile(symbol) if self.fallback is not None else None
