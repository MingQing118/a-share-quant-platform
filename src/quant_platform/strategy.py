from __future__ import annotations

from dataclasses import asdict
from typing import Any

import numpy as np
import pandas as pd

from .config import DEFAULT_SETTINGS, UniverseItem


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["close"]
    volume = out["volume"].replace(0, np.nan)

    out["ma5"] = close.rolling(5).mean()
    out["ma20"] = close.rolling(20).mean()
    out["ma60"] = close.rolling(60).mean()
    out["ma120"] = close.rolling(120).mean()
    out["ret1"] = close.pct_change()
    out["mom20"] = close.pct_change(20)
    out["mom60"] = close.pct_change(60)
    out["vol20"] = out["ret1"].rolling(20).std() * np.sqrt(252)
    out["vol_ratio"] = volume.rolling(5).mean() / volume.rolling(20).mean()
    out["amount20"] = out["amount"].rolling(20).mean()
    out["rsi14"] = rsi(close, 14)
    macd_line, signal_line, hist = macd(close)
    out["macd"] = macd_line
    out["macd_signal"] = signal_line
    out["macd_hist"] = hist
    return out


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def macd(close: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    line = ema12 - ema26
    signal = line.ewm(span=9, adjust=False).mean()
    hist = line - signal
    return line, signal, hist


def market_regime(benchmark: pd.DataFrame) -> dict[str, Any]:
    if benchmark.empty or len(benchmark) < 80:
        return {
            "risk_score": 0.50,
            "state": "unknown",
            "reason": "市场基准数据不足，采用中性仓位",
        }
    df = add_indicators(benchmark).dropna().copy()
    if df.empty:
        return {"risk_score": 0.50, "state": "unknown", "reason": "市场指标不足"}
    latest = df.iloc[-1]
    trend_points = [
        latest["close"] > latest["ma20"],
        latest["ma20"] > latest["ma60"],
        latest["ma60"] > latest["ma120"] if not pd.isna(latest["ma120"]) else latest["ma20"] > latest["ma60"],
        latest["mom20"] > 0,
        latest["macd_hist"] > 0,
    ]
    score = sum(1 for item in trend_points if item) / len(trend_points)
    vol_penalty = clamp((latest["vol20"] - 0.18) / 0.30, 0, 0.25)
    risk_score = clamp(score - vol_penalty, 0, 1)
    if risk_score >= 0.72:
        state = "risk_on"
        reason = "指数趋势向上，允许较高仓位"
    elif risk_score >= 0.45:
        state = "neutral"
        reason = "指数状态中性，控制单票仓位"
    else:
        state = "risk_off"
        reason = "指数趋势偏弱，优先保留现金"
    return {"risk_score": round(float(risk_score), 3), "state": state, "reason": reason}


def score_symbol(
    item: UniverseItem,
    history: pd.DataFrame,
    market: dict[str, Any],
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    if history.empty or len(history) < 80:
        return empty_score(item, "历史数据不足 80 个交易日")

    df = add_indicators(history).dropna().copy()
    if df.empty:
        return empty_score(item, "指标数据不足")

    latest = df.iloc[-1]
    price = float(latest["close"])
    min_lot_cash = price * 100
    max_single_cash = float(settings["initial_cash"]) * float(settings["max_single_position_pct"])
    affordable = min_lot_cash <= max_single_cash

    trend_score = np.mean(
        [
            latest["close"] > latest["ma20"],
            latest["ma20"] > latest["ma60"],
            latest["close"] > latest["ma60"],
            latest["macd_hist"] > 0,
        ]
    )
    momentum_score = clamp((latest["mom20"] + 0.08) / 0.22, 0, 1) * 0.65 + clamp(
        (latest["mom60"] + 0.12) / 0.35, 0, 1
    ) * 0.35
    risk_score = 1 - clamp((latest["vol20"] - 0.12) / 0.45, 0, 1)
    volume_score = clamp((latest["vol_ratio"] - 0.75) / 0.9, 0, 1)
    liquidity_score = clamp((latest["amount20"] - 50_000_000) / 250_000_000, 0, 1)
    timing_score = float(market.get("risk_score", 0.5))

    rsi_value = latest.get("rsi14", np.nan)
    if not pd.isna(rsi_value) and rsi_value > 78:
        momentum_score *= 0.72
    if not pd.isna(rsi_value) and rsi_value < 28 and latest["mom20"] < 0:
        trend_score *= 0.75

    cost_score = 1.0 if affordable else 0.25
    etf_bonus = 3.0 if item.asset_type == "etf" else 0.0

    total = (
        100
        * (
            0.26 * trend_score
            + 0.20 * momentum_score
            + 0.16 * risk_score
            + 0.12 * volume_score
            + 0.12 * liquidity_score
            + 0.10 * timing_score
            + 0.04 * cost_score
        )
        + etf_bonus
    )
    total = round(float(clamp(total, 0, 100)), 2)

    action = "HOLD"
    if market.get("state") == "risk_off":
        action = "WATCH" if total >= 78 and affordable else "SELL"
    elif total >= float(settings["buy_score_threshold"]) and affordable:
        action = "BUY"
    elif total >= float(settings["watch_score_threshold"]):
        action = "WATCH"
    elif total <= float(settings["sell_score_threshold"]):
        action = "SELL"

    reasons = build_reasons(latest, affordable, market, total, action)
    return {
        "symbol": item.symbol,
        "name": item.name,
        "asset_type": item.asset_type,
        "action": action,
        "score": total,
        "price": round(price, 3),
        "min_lot_cash": round(float(min_lot_cash), 2),
        "affordable": bool(affordable),
        "reason": "；".join(reasons),
        "factors": {
            "trend": round(float(trend_score * 100), 1),
            "momentum": round(float(momentum_score * 100), 1),
            "risk": round(float(risk_score * 100), 1),
            "volume": round(float(volume_score * 100), 1),
            "liquidity": round(float(liquidity_score * 100), 1),
            "market_timing": round(float(timing_score * 100), 1),
            "rsi14": round(float(rsi_value), 2) if not pd.isna(rsi_value) else None,
            "vol20": round(float(latest["vol20"]), 4),
            "mom20": round(float(latest["mom20"]), 4),
            "mom60": round(float(latest["mom60"]), 4),
        },
    }


def rank_universe(
    universe: list[UniverseItem],
    histories: dict[str, pd.DataFrame],
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    benchmark = histories.get("510300")
    if benchmark is None:
        first = next(iter(histories.values()), pd.DataFrame())
        benchmark = first
    market = market_regime(benchmark)
    signals = [
        score_symbol(item, histories.get(item.symbol, pd.DataFrame()), market, settings)
        for item in universe
    ]
    signals.sort(key=lambda row: row["score"], reverse=True)
    return {"market": market, "signals": signals}


def empty_score(item: UniverseItem, reason: str) -> dict[str, Any]:
    payload = asdict(item)
    payload.update(
        {
            "action": "WAIT",
            "score": 0.0,
            "price": None,
            "min_lot_cash": None,
            "affordable": False,
            "reason": reason,
            "factors": {},
        }
    )
    return payload


def build_reasons(
    latest: pd.Series,
    affordable: bool,
    market: dict[str, Any],
    total: float,
    action: str,
) -> list[str]:
    reasons = [f"综合分 {total:.1f}，动作 {action}"]
    reasons.append(str(market.get("reason", "市场状态中性")))
    if latest["close"] > latest["ma20"] > latest["ma60"]:
        reasons.append("价格处于中短期上升结构")
    elif latest["close"] < latest["ma20"]:
        reasons.append("价格跌破 20 日均线")
    if latest["mom20"] > 0.08:
        reasons.append("20 日动量较强")
    if latest["macd_hist"] > 0:
        reasons.append("MACD 动能为正")
    if latest["vol_ratio"] > 1.2:
        reasons.append("近期量能放大")
    if latest["vol20"] > 0.38:
        reasons.append("波动偏高，需压低仓位")
    if not affordable:
        reasons.append("按当前资金和单票上限，一手成本偏高")
    return reasons


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))
