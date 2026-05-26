from __future__ import annotations

from dataclasses import asdict
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from .config import DEFAULT_SETTINGS, DEFAULT_UNIVERSE, UniverseItem
from .data_provider import DataProvider
from .strategy import market_regime, score_symbol


def run_backtest(
    provider: DataProvider,
    universe: list[UniverseItem] | None = None,
    settings: dict[str, Any] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    universe = universe or DEFAULT_UNIVERSE
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    start_date = start_date or (date.today() - timedelta(days=365 * 2)).strftime("%Y%m%d")
    end_date = end_date or date.today().strftime("%Y%m%d")

    histories = {
        item.symbol: provider.get_daily_history(item.symbol, item.asset_type, start_date, end_date, force=False)
        for item in universe
    }
    histories = {symbol: df for symbol, df in histories.items() if not df.empty and len(df) >= 90}
    if not histories:
        raise RuntimeError("没有可用于回测的历史数据")

    item_map = {item.symbol: item for item in universe}
    trading_dates = sorted(set().union(*[set(df["date"]) for df in histories.values()]))
    trading_dates = [d for d in trading_dates if d >= pd.to_datetime(start_date).strftime("%Y-%m-%d")]

    cash = float(settings["initial_cash"])
    initial_cash = cash
    holdings: dict[str, dict[str, Any]] = {}
    equity_curve: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    high_water = initial_cash
    halted = False

    rebalance_interval = int(settings["rebalance_interval_days"])
    max_positions = int(settings["max_positions"])
    target_exposure = float(settings["target_gross_exposure"])

    for i, current_date in enumerate(trading_dates):
        equity = cash + mark_to_market(holdings, histories, current_date)
        high_water = max(high_water, equity)
        drawdown = (equity / high_water - 1) if high_water > 0 else 0
        equity_curve.append({"date": current_date, "equity": round(equity, 2), "drawdown": round(drawdown, 4)})

        if i < 90 or i % rebalance_interval != 0:
            continue

        if drawdown <= -float(settings["max_drawdown"]):
            halted = True

        benchmark_history = history_until(histories.get("510300", next(iter(histories.values()))), current_date)
        market = market_regime(benchmark_history)
        if halted:
            market = {"risk_score": 0, "state": "risk_off", "reason": "组合回撤触发风控，进入现金保护"}

        scores = []
        for item in universe:
            df = histories.get(item.symbol)
            if df is None:
                continue
            hist = history_until(df, current_date)
            if len(hist) < 90:
                continue
            scores.append(score_symbol(item, hist, market, settings))

        scores.sort(key=lambda row: row["score"], reverse=True)
        candidates = [
            row
            for row in scores
            if row["action"] == "BUY" and row["affordable"] and row["score"] >= settings["buy_score_threshold"]
        ][:max_positions]
        target_symbols = set() if market["state"] == "risk_off" else {row["symbol"] for row in candidates}

        for symbol in list(holdings):
            score = next((row for row in scores if row["symbol"] == symbol), None)
            should_sell = symbol not in target_symbols or (score and score["score"] <= settings["sell_score_threshold"])
            if should_sell or market["state"] == "risk_off":
                trade = sell_position(
                    symbol,
                    item_map[symbol],
                    holdings,
                    histories,
                    current_date,
                    settings,
                    reason=market["reason"] if market["state"] == "risk_off" else "调仓或分数走弱",
                )
                if trade:
                    cash += trade["amount"] - trade["fee"] - trade["tax"]
                    trades.append(trade)

        if target_symbols and not halted:
            equity = cash + mark_to_market(holdings, histories, current_date)
            target_value = equity * target_exposure / max(1, len(target_symbols))
            for row in candidates:
                symbol = row["symbol"]
                if symbol in holdings:
                    continue
                budget = min(target_value, cash)
                trade = buy_position(
                    symbol,
                    item_map[symbol],
                    histories,
                    current_date,
                    budget,
                    settings,
                    reason=row["reason"],
                )
                if trade:
                    cash -= trade["amount"] + trade["fee"]
                    holdings[symbol] = {
                        "shares": trade["shares"],
                        "avg_price": trade["price"],
                        "name": trade["name"],
                        "buy_date": current_date,
                    }
                    trades.append(trade)

    final_date = trading_dates[-1]
    final_equity = cash + mark_to_market(holdings, histories, final_date)
    metrics = calculate_metrics(equity_curve, initial_cash, final_equity, trades)
    result = {
        "name": "multi_factor_a_share_v1",
        "start_date": trading_dates[0],
        "end_date": final_date,
        "initial_cash": round(initial_cash, 2),
        "final_equity": round(final_equity, 2),
        "cash": round(cash, 2),
        "holdings": holdings,
        "settings": settings,
        "universe": [asdict(item) for item in universe],
        "equity_curve": equity_curve,
        "trades": trades,
        **metrics,
    }
    return sanitize(result)


def history_until(df: pd.DataFrame, current_date: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    return df[df["date"] <= current_date].copy()


def row_on_date(df: pd.DataFrame, current_date: str) -> pd.Series | None:
    rows = df[df["date"] == current_date]
    if rows.empty:
        return None
    return rows.iloc[-1]


def previous_close(df: pd.DataFrame, current_date: str) -> float | None:
    hist = df[df["date"] < current_date]
    if hist.empty:
        return None
    return float(hist.iloc[-1]["close"])


def mark_to_market(holdings: dict[str, dict[str, Any]], histories: dict[str, pd.DataFrame], current_date: str) -> float:
    value = 0.0
    for symbol, pos in holdings.items():
        df = histories.get(symbol)
        if df is None or df.empty:
            continue
        hist = df[df["date"] <= current_date]
        if hist.empty:
            continue
        price = float(hist.iloc[-1]["close"])
        value += price * int(pos["shares"])
    return value


def buy_position(
    symbol: str,
    item: UniverseItem,
    histories: dict[str, pd.DataFrame],
    current_date: str,
    budget: float,
    settings: dict[str, Any],
    reason: str,
) -> dict[str, Any] | None:
    df = histories.get(symbol)
    if df is None:
        return None
    row = row_on_date(df, current_date)
    prev_close = previous_close(df, current_date)
    if row is None or prev_close is None:
        return None
    if float(row["open"]) >= prev_close * 1.095 and item.asset_type == "stock":
        return None
    price = float(row["open"]) * (1 + float(settings["slippage_rate"]))
    shares = int(budget / price / 100) * 100
    if shares <= 0:
        return None
    amount = price * shares
    fee = calc_fee(amount, settings)
    if amount + fee > budget:
        shares = int((budget - fee) / price / 100) * 100
        amount = price * shares
        fee = calc_fee(amount, settings)
    if shares <= 0:
        return None
    return {
        "date": current_date,
        "symbol": symbol,
        "name": item.name,
        "side": "BUY",
        "price": round(price, 3),
        "shares": int(shares),
        "amount": round(amount, 2),
        "fee": round(fee, 2),
        "tax": 0.0,
        "reason": reason,
    }


def sell_position(
    symbol: str,
    item: UniverseItem,
    holdings: dict[str, dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    current_date: str,
    settings: dict[str, Any],
    reason: str,
) -> dict[str, Any] | None:
    pos = holdings.get(symbol)
    df = histories.get(symbol)
    if not pos or df is None:
        return None
    row = row_on_date(df, current_date)
    prev_close = previous_close(df, current_date)
    if row is None or prev_close is None:
        return None
    if float(row["open"]) <= prev_close * 0.905 and item.asset_type == "stock":
        return None
    price = float(row["open"]) * (1 - float(settings["slippage_rate"]))
    shares = int(pos["shares"])
    amount = price * shares
    fee = calc_fee(amount, settings)
    tax = amount * float(settings["stamp_tax_rate"]) if item.asset_type == "stock" else 0.0
    holdings.pop(symbol, None)
    return {
        "date": current_date,
        "symbol": symbol,
        "name": item.name,
        "side": "SELL",
        "price": round(price, 3),
        "shares": int(shares),
        "amount": round(amount, 2),
        "fee": round(fee, 2),
        "tax": round(tax, 2),
        "reason": reason,
    }


def calc_fee(amount: float, settings: dict[str, Any]) -> float:
    if amount <= 0:
        return 0.0
    return max(float(settings["min_commission"]), amount * float(settings["commission_rate"]))


def calculate_metrics(
    equity_curve: list[dict[str, Any]],
    initial_cash: float,
    final_equity: float,
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    curve = pd.DataFrame(equity_curve)
    curve["ret"] = curve["equity"].pct_change().fillna(0)
    days = max(1, len(curve))
    total_return = final_equity / initial_cash - 1
    annual_return = (final_equity / initial_cash) ** (252 / days) - 1 if final_equity > 0 else -1
    max_drawdown = float(curve["drawdown"].min()) if not curve.empty else 0.0
    vol = curve["ret"].std()
    sharpe = float(curve["ret"].mean() / vol * np.sqrt(252)) if vol and not np.isnan(vol) else 0.0
    sell_trades = [trade for trade in trades if trade["side"] == "SELL"]
    win_rate = estimate_win_rate(trades)
    return {
        "total_return": round(float(total_return), 4),
        "annual_return": round(float(annual_return), 4),
        "max_drawdown": round(max_drawdown, 4),
        "sharpe": round(sharpe, 3),
        "trade_count": len(trades),
        "sell_count": len(sell_trades),
        "win_rate": round(win_rate, 4),
    }


def estimate_win_rate(trades: list[dict[str, Any]]) -> float:
    buys: dict[str, list[float]] = {}
    wins = 0
    closes = 0
    for trade in trades:
        symbol = trade["symbol"]
        if trade["side"] == "BUY":
            buys.setdefault(symbol, []).append(float(trade["price"]))
        elif trade["side"] == "SELL" and buys.get(symbol):
            buy_price = buys[symbol].pop(0)
            closes += 1
            if float(trade["price"]) > buy_price:
                wins += 1
    return wins / closes if closes else 0.0


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: sanitize(val) for key, val in value.items()}
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, float) and (np.isnan(value) or np.isinf(value)):
        return None
    return value
