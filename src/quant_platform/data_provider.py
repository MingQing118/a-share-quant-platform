from __future__ import annotations

import math
import os
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import CACHE_DIR, DEFAULT_UNIVERSE, MAIN_BOARD_PREFIXES, UniverseItem


PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")

for key in PROXY_ENV_KEYS:
    os.environ[key] = ""


@contextmanager
def without_proxy_env():
    previous = {key: os.environ.get(key) for key in PROXY_ENV_KEYS}
    for key in PROXY_ENV_KEYS:
        os.environ[key] = ""
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def has_local_proxy_env() -> bool:
    return any(
        value and ("127.0.0.1" in value or "localhost" in value)
        for key in PROXY_ENV_KEYS
        for value in [os.environ.get(key)]
    )


def call_akshare(func: Any, *args: Any, **kwargs: Any) -> Any:
    direct_error: Exception | None = None
    for attempt in range(2):
        try:
            with without_proxy_env():
                return func(*args, **kwargs)
        except Exception as exc:
            direct_error = exc
            if attempt == 0:
                time.sleep(0.4)
    try:
        return func(*args, **kwargs)
    except Exception as exc:
        message = str(exc).lower()
        if "proxy" not in message and "127.0.0.1" not in message and "localhost" not in message:
            raise
        if direct_error:
            raise direct_error
        raise


class DataProvider:
    def __init__(self, cache_dir: Path = CACHE_DIR):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._akshare = None
        self._akshare_error = ""

    @property
    def akshare_available(self) -> bool:
        try:
            self._ak()
            return True
        except Exception:
            return False

    @property
    def akshare_error(self) -> str:
        if self.akshare_available:
            return ""
        return self._akshare_error or "AkShare 未安装或不可用"

    def _ak(self):
        if self._akshare is not None:
            return self._akshare
        try:
            import akshare as ak
        except Exception as exc:  # pragma: no cover - depends on local install
            self._akshare_error = str(exc)
            raise
        self._akshare = ak
        return ak

    def cache_path(self, symbol: str, asset_type: str) -> Path:
        return self.cache_dir / f"{asset_type}_{symbol}_daily.csv"

    def get_daily_history(
        self,
        symbol: str,
        asset_type: str,
        start_date: str | None = None,
        end_date: str | None = None,
        force: bool = False,
        allow_synthetic: bool = False,
    ) -> pd.DataFrame:
        start_date = start_date or (date.today() - timedelta(days=365 * 3)).strftime("%Y%m%d")
        end_date = end_date or date.today().strftime("%Y%m%d")
        cache = self.cache_path(symbol, asset_type)

        if cache.exists() and not force:
            df = pd.read_csv(cache)
            return self._clip_dates(self._normalize_history(df), start_date, end_date)

        for attempt in range(3):
            try:
                ak = self._ak()
                if asset_type == "etf":
                    raw = call_akshare(
                        ak.fund_etf_hist_em,
                        symbol=symbol,
                        period="daily",
                        start_date=start_date,
                        end_date=end_date,
                        adjust="qfq",
                    )
                else:
                    raw = call_akshare(
                        ak.stock_zh_a_hist,
                        symbol=symbol,
                        period="daily",
                        start_date=start_date,
                        end_date=end_date,
                        adjust="qfq",
                    )
                df = self._normalize_history(raw)
                if not df.empty:
                    df.to_csv(cache, index=False, encoding="utf-8")
                return df
            except Exception as exc:
                self._akshare_error = str(exc)
                if attempt < 2:
                    time.sleep(0.6 * (attempt + 1))

        if cache.exists():
            df = pd.read_csv(cache)
            return self._clip_dates(self._normalize_history(df), start_date, end_date)
        if allow_synthetic:
            return self._synthetic_history(symbol, start_date, end_date)
        return pd.DataFrame()

    def update_default_universe(self, years: int = 3, force: bool = True) -> dict[str, Any]:
        start = (date.today() - timedelta(days=365 * years)).strftime("%Y%m%d")
        end = date.today().strftime("%Y%m%d")
        updated: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []

        for item in DEFAULT_UNIVERSE:
            try:
                df = self.get_daily_history(item.symbol, item.asset_type, start, end, force=force)
                if df.empty:
                    failed.append(
                        {
                            "symbol": item.symbol,
                            "name": item.name,
                            "error": self._akshare_error or "未获取到有效历史数据",
                        }
                    )
                    continue
                updated.append(
                    {
                        "symbol": item.symbol,
                        "name": item.name,
                        "asset_type": item.asset_type,
                        "rows": int(len(df)),
                        "latest_date": df["date"].max() if not df.empty else "",
                    }
                )
            except Exception as exc:
                failed.append({"symbol": item.symbol, "name": item.name, "error": str(exc)})

        return {"updated": updated, "failed": failed, "akshare_available": self.akshare_available}

    def get_spot_snapshot(self, universe: list[UniverseItem] | None = None) -> list[dict[str, Any]]:
        universe = universe or DEFAULT_UNIVERSE
        symbol_map = {item.symbol: item for item in universe}
        rows: list[dict[str, Any]] = []
        try:
            ak = self._ak()
            stock_spot = call_akshare(ak.stock_zh_a_spot_em)
            etf_spot = call_akshare(ak.fund_etf_spot_em)
            frames = [
                self._normalize_spot(stock_spot, "stock"),
                self._normalize_spot(etf_spot, "etf"),
            ]
            spot = pd.concat(frames, ignore_index=True)
            for _, row in spot.iterrows():
                symbol = str(row["symbol"]).zfill(6)
                item = symbol_map.get(symbol)
                if not item:
                    continue
                rows.append(
                    {
                        "symbol": symbol,
                        "name": item.name or row.get("name", ""),
                        "asset_type": item.asset_type,
                        "price": safe_float(row.get("price")),
                        "pct_change": safe_float(row.get("pct_change")),
                        "volume": safe_float(row.get("volume")),
                        "amount": safe_float(row.get("amount")),
                        "turnover": safe_float(row.get("turnover")),
                    }
                )
        except Exception as exc:
            self._akshare_error = str(exc)

        if rows:
            return rows
        return self._snapshot_from_cache(universe)

    def load_cached_universe(self, universe: list[UniverseItem] | None = None) -> dict[str, pd.DataFrame]:
        universe = universe or DEFAULT_UNIVERSE
        histories: dict[str, pd.DataFrame] = {}
        for item in universe:
            df = self.get_daily_history(item.symbol, item.asset_type, force=False)
            if not df.empty:
                histories[item.symbol] = df
        return histories

    def _snapshot_from_cache(self, universe: list[UniverseItem]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for item in universe:
            df = self.get_daily_history(item.symbol, item.asset_type, force=False)
            if df.empty:
                continue
            latest = df.iloc[-1]
            rows.append(
                {
                    "symbol": item.symbol,
                    "name": item.name,
                    "asset_type": item.asset_type,
                    "price": safe_float(latest.get("close")),
                    "pct_change": safe_float(latest.get("pct_change")),
                    "volume": safe_float(latest.get("volume")),
                    "amount": safe_float(latest.get("amount")),
                    "turnover": safe_float(latest.get("turnover")),
                }
            )
        return rows

    def _normalize_history(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        renamed = df.rename(
            columns={
                "日期": "date",
                "开盘": "open",
                "收盘": "close",
                "最高": "high",
                "最低": "low",
                "成交量": "volume",
                "成交额": "amount",
                "涨跌幅": "pct_change",
                "换手率": "turnover",
                "股票代码": "symbol",
            }
        ).copy()
        required = ["date", "open", "high", "low", "close", "volume", "amount"]
        for column in required:
            if column not in renamed.columns:
                renamed[column] = np.nan
        if "pct_change" not in renamed.columns:
            renamed["pct_change"] = renamed["close"].pct_change() * 100
        if "turnover" not in renamed.columns:
            renamed["turnover"] = np.nan

        renamed["date"] = pd.to_datetime(renamed["date"]).dt.strftime("%Y-%m-%d")
        numeric = ["open", "high", "low", "close", "volume", "amount", "pct_change", "turnover"]
        for column in numeric:
            renamed[column] = pd.to_numeric(renamed[column], errors="coerce")
        renamed = renamed.dropna(subset=["date", "open", "high", "low", "close"])
        renamed = renamed.sort_values("date").drop_duplicates("date")
        return renamed[["date", "open", "high", "low", "close", "volume", "amount", "pct_change", "turnover"]]

    def _normalize_spot(self, df: pd.DataFrame, asset_type: str) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        renamed = df.rename(
            columns={
                "代码": "symbol",
                "名称": "name",
                "最新价": "price",
                "涨跌幅": "pct_change",
                "成交量": "volume",
                "成交额": "amount",
                "换手率": "turnover",
            }
        ).copy()
        for column in ["symbol", "name", "price", "pct_change", "volume", "amount", "turnover"]:
            if column not in renamed.columns:
                renamed[column] = np.nan
        renamed["asset_type"] = asset_type
        return renamed[["symbol", "name", "asset_type", "price", "pct_change", "volume", "amount", "turnover"]]

    def _clip_dates(self, df: pd.DataFrame, start_date: str, end_date: str) -> pd.DataFrame:
        if df.empty:
            return df
        start = pd.to_datetime(start_date).strftime("%Y-%m-%d")
        end = pd.to_datetime(end_date).strftime("%Y-%m-%d")
        return df[(df["date"] >= start) & (df["date"] <= end)].copy()

    def _synthetic_history(self, symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        dates = pd.bdate_range(pd.to_datetime(start_date), pd.to_datetime(end_date))
        if len(dates) == 0:
            return pd.DataFrame()
        seed = int(symbol[-4:]) if symbol[-4:].isdigit() else 1
        rng = np.random.default_rng(seed)
        base = 1.0 + seed % 50 if symbol.startswith(("5", "1")) else 8.0 + seed % 25
        returns = rng.normal(0.0002, 0.018, len(dates))
        close = base * np.cumprod(1 + returns)
        open_ = close * (1 + rng.normal(0, 0.003, len(dates)))
        high = np.maximum(open_, close) * (1 + rng.uniform(0.001, 0.015, len(dates)))
        low = np.minimum(open_, close) * (1 - rng.uniform(0.001, 0.015, len(dates)))
        volume = rng.integers(1_000_000, 80_000_000, len(dates))
        amount = volume * close
        df = pd.DataFrame(
            {
                "date": dates.strftime("%Y-%m-%d"),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "amount": amount,
                "pct_change": pd.Series(close).pct_change().fillna(0).to_numpy() * 100,
                "turnover": rng.uniform(0.2, 5.0, len(dates)),
            }
        )
        return df.round(4)


def is_main_board_stock(symbol: str) -> bool:
    return str(symbol).zfill(6).startswith(MAIN_BOARD_PREFIXES)


def safe_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        value = float(value)
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    except (TypeError, ValueError):
        return None
