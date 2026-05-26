from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import pandas as pd
import requests

from .backtest import buy_position, calculate_metrics, history_until, mark_to_market, sell_position
from .ai_clients import local_policy_summary
from .config import DEFAULT_SETTINGS, DEFAULT_UNIVERSE, UniverseItem
from .data_provider import DataProvider, call_akshare
from .strategy import add_indicators, market_regime, score_symbol


ETF_PREFIXES = ("510", "511", "512", "513", "515", "516", "517", "518", "588", "159")


def normalize_symbol(value: str) -> str:
    symbol = "".join(ch for ch in str(value).strip() if ch.isdigit())
    if len(symbol) > 6:
        symbol = symbol[-6:]
    return symbol.zfill(6)


def infer_asset_type(symbol: str) -> str:
    return "etf" if normalize_symbol(symbol).startswith(ETF_PREFIXES) else "stock"


def default_name(symbol: str) -> str:
    for item in DEFAULT_UNIVERSE:
        if item.symbol == symbol:
            return item.name
    return symbol


def analyze_symbol(
    provider: DataProvider,
    raw_symbol: str,
    settings: dict[str, Any] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    run_backtest_enabled: bool = True,
) -> dict[str, Any]:
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    symbol = normalize_symbol(raw_symbol)
    asset_type = infer_asset_type(symbol)
    name = default_name(symbol)
    item = UniverseItem(symbol=symbol, name=name, asset_type=asset_type)
    start_date = start_date or (date.today() - timedelta(days=365 * 3)).strftime("%Y%m%d")
    end_date = end_date or date.today().strftime("%Y%m%d")

    history = provider.get_daily_history(symbol, asset_type, start_date, end_date, force=False)
    if history.empty:
        history = provider.get_daily_history(symbol, asset_type, start_date, end_date, force=True)
    if history.empty:
        raise ValueError(f"没有获取到 {symbol} 的有效历史数据")

    intraday = fetch_intraday(symbol, asset_type, history)
    analysis_history = merge_intraday_into_history(history, intraday)
    benchmark = provider.get_daily_history("510300", "etf", start_date, end_date, force=False)
    market = market_regime(benchmark if not benchmark.empty else analysis_history)
    signal = score_symbol(item, analysis_history, market, settings)
    daily_chart = chart_payload(analysis_history)
    weekly_chart = chart_payload(resample_ohlcv(analysis_history, "W-FRI"))
    monthly_chart = chart_payload(resample_ohlcv(analysis_history, "ME"))
    backtest = (
        run_symbol_backtest(provider, item, settings, start_date, end_date)
        if run_backtest_enabled
        else {"available": False, "reason": "本次分析未启用回测"}
    )
    public_info = fetch_public_market_info(symbol, asset_type, analysis_history)
    policy_summary = local_policy_summary(public_info["news"].get("rows", []))
    latest = daily_chart[-1] if daily_chart else {}
    data_freshness = build_data_freshness(intraday, latest)

    return {
        "symbol": symbol,
        "name": name,
        "asset_type": asset_type,
        "settings": settings,
        "latest": latest,
        "data_freshness": data_freshness,
        "market": market,
        "signal": signal,
        "advice": build_advice(signal, market, backtest),
        "stats": symbol_stats(analysis_history),
        "backtest": backtest,
        "chart": daily_chart,
        "charts": {
            "daily": daily_chart,
            "weekly": weekly_chart,
            "monthly": monthly_chart,
        },
        "intraday": intraday,
        "capital": public_info["capital"],
        "order_book": public_info["order_book"],
        "chips": public_info["chips"],
        "news": public_info["news"],
        "policy_summary": policy_summary,
        "main_force": infer_main_force(signal, public_info["capital"], public_info["chips"], analysis_history),
    }


def chart_payload(history: pd.DataFrame) -> list[dict[str, Any]]:
    df = add_indicators(history).copy()
    df = df.tail(260)
    rows: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        rows.append(
            {
                "date": row["date"],
                "open": safe_round(row.get("open")),
                "high": safe_round(row.get("high")),
                "low": safe_round(row.get("low")),
                "close": safe_round(row.get("close")),
                "volume": safe_round(row.get("volume"), 0),
                "amount": safe_round(row.get("amount"), 0),
                "pct_change": safe_round(row.get("pct_change"), 3),
                "turnover": safe_round(row.get("turnover"), 3),
                "ma5": safe_round(row.get("ma5")),
                "ma20": safe_round(row.get("ma20")),
                "ma60": safe_round(row.get("ma60")),
                "ma120": safe_round(row.get("ma120")),
                "macd": safe_round(row.get("macd"), 5),
                "macd_signal": safe_round(row.get("macd_signal"), 5),
                "macd_hist": safe_round(row.get("macd_hist"), 5),
                "rsi14": safe_round(row.get("rsi14"), 2),
            }
        )
    return rows


def symbol_stats(history: pd.DataFrame) -> dict[str, Any]:
    df = history.copy()
    latest = df.iloc[-1]
    close = df["close"]
    high_52w = close.tail(252).max()
    low_52w = close.tail(252).min()
    return {
        "latest_date": latest["date"],
        "latest_close": safe_round(latest["close"]),
        "return_5d": safe_round(close.pct_change(5).iloc[-1] * 100, 2),
        "return_20d": safe_round(close.pct_change(20).iloc[-1] * 100, 2),
        "return_60d": safe_round(close.pct_change(60).iloc[-1] * 100, 2),
        "high_52w": safe_round(high_52w),
        "low_52w": safe_round(low_52w),
        "distance_to_52w_high": safe_round((latest["close"] / high_52w - 1) * 100, 2) if high_52w else None,
        "distance_to_52w_low": safe_round((latest["close"] / low_52w - 1) * 100, 2) if low_52w else None,
    }


def resample_ohlcv(history: pd.DataFrame, rule: str) -> pd.DataFrame:
    if history.empty:
        return pd.DataFrame()
    df = history.copy()
    df["date_dt"] = pd.to_datetime(df["date"])
    df = df.set_index("date_dt")
    agg = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
        "amount": "sum",
        "turnover": "mean",
    }
    out = df.resample(rule).agg(agg).dropna(subset=["open", "high", "low", "close"])
    out["pct_change"] = out["close"].pct_change() * 100
    out = out.reset_index()
    out["date"] = out["date_dt"].dt.strftime("%Y-%m-%d")
    return out[["date", "open", "high", "low", "close", "volume", "amount", "pct_change", "turnover"]]


def fetch_public_market_info(symbol: str, asset_type: str, history: pd.DataFrame) -> dict[str, Any]:
    return {
        "order_book": fetch_order_book(symbol, history),
        "capital": fetch_capital_flow(symbol, asset_type, history),
        "chips": fetch_chip_profile(symbol, asset_type, history),
        "news": fetch_symbol_news(symbol),
    }


def fetch_intraday(symbol: str, asset_type: str, history: pd.DataFrame) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    error = ""
    source = "东方财富1分钟分时"
    quote: dict[str, Any] = {}
    try:
        import akshare as ak

        if asset_type == "etf":
            raw = call_akshare(ak.fund_etf_hist_min_em, symbol=symbol, period="1", adjust="")
        else:
            raw = call_akshare(ak.stock_zh_a_hist_min_em, symbol=symbol, period="1", adjust="")
        rows = normalize_intraday_records(raw)
    except Exception as exc:
        error = str(exc)[:220]

    if not rows:
        quote = fetch_realtime_quote(symbol)
        if quote:
            rows = estimate_intraday_from_quote(history, quote)
            source = "新浪实时行情估算分时"
    if not rows:
        rows = estimate_intraday_from_daily(history)
        source = "本地日K估算分时"

    latest_date = rows[-1]["date"] if rows else ""
    latest_rows = [row for row in rows if row["date"] == latest_date]
    realtime = source.startswith(("东方财富", "新浪", "腾讯"))
    return {
        "available": bool(rows) and source.startswith("东方财富"),
        "realtime": bool(rows) and realtime,
        "estimated": bool(rows) and "估算" in source,
        "source": source,
        "error": error,
        "quote": quote,
        "latest": latest_rows[-260:],
        "five_day": rows[-1300:],
    }


def merge_intraday_into_history(history: pd.DataFrame, intraday: dict[str, Any]) -> pd.DataFrame:
    if history.empty or not intraday.get("realtime"):
        return history
    latest_rows = intraday.get("latest") or []
    bar = intraday_daily_bar(latest_rows, history)
    if not bar:
        return history
    df = history.copy()
    last_date = str(df.iloc[-1]["date"])
    if bar["date"] < last_date:
        return df
    if bar["date"] == last_date:
        df = df[df["date"] != bar["date"]]
    return pd.concat([df, pd.DataFrame([bar])], ignore_index=True)


def intraday_daily_bar(rows: list[dict[str, Any]], history: pd.DataFrame) -> dict[str, Any] | None:
    valid = [row for row in rows if to_float(row.get("close")) is not None]
    if not valid:
        return None
    date_text = str(valid[-1].get("date") or "")
    previous_close = None
    if not history.empty:
        if str(history.iloc[-1]["date"]) == date_text and len(history) > 1:
            previous_close = to_float(history.iloc[-2].get("close"))
        else:
            previous_close = to_float(history.iloc[-1].get("close"))
    open_ = to_float(valid[0].get("open")) or to_float(valid[0].get("close"))
    close = to_float(valid[-1].get("close"))
    highs = [to_float(row.get("high")) or to_float(row.get("close")) for row in valid]
    lows = [to_float(row.get("low")) or to_float(row.get("close")) for row in valid]
    volume = sum(to_float(row.get("volume")) or 0 for row in valid)
    amount = sum(to_float(row.get("amount")) or 0 for row in valid)
    pct_change = ((close / previous_close - 1) * 100) if previous_close else 0
    return {
        "date": date_text,
        "open": safe_round(open_),
        "high": safe_round(max(value for value in highs if value is not None)),
        "low": safe_round(min(value for value in lows if value is not None)),
        "close": safe_round(close),
        "volume": safe_round(volume, 0),
        "amount": safe_round(amount, 0),
        "pct_change": safe_round(pct_change, 3),
        "turnover": None,
    }


def build_data_freshness(intraday: dict[str, Any], latest: dict[str, Any]) -> dict[str, Any]:
    rows = intraday.get("latest") or []
    last_row = rows[-1] if rows else {}
    realtime = bool(intraday.get("realtime"))
    estimated = bool(intraday.get("estimated"))
    date_text = last_row.get("date") or latest.get("date") or ""
    time_text = last_row.get("time") or ""
    source = intraday.get("source") or "日线数据"
    return {
        "realtime": realtime,
        "estimated": estimated,
        "source": source,
        "date": date_text,
        "time": time_text,
        "datetime": last_row.get("datetime") or f"{date_text} {time_text}".strip(),
        "message": "实时分钟数据" if realtime and not estimated else "实时行情估算分时" if realtime else "非实时估算/日线缓存",
        "error": intraday.get("error", ""),
    }


def fetch_realtime_quote(symbol: str) -> dict[str, Any]:
    prefix = "sh" if symbol.startswith(("5", "6", "9")) else "sz"
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(
            f"https://hq.sinajs.cn/list={prefix}{symbol}",
            timeout=8,
            headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"},
        )
        text = response.text
        if '="' not in text:
            return {}
        payload = text.split('="', 1)[1].rsplit('";', 1)[0]
        values = payload.split(",")
        if len(values) < 32:
            return {}
        price = to_float(values[3])
        if price is None or price <= 0:
            return {}
        date_text = values[30]
        time_text = values[31][:5]
        return {
            "source": "新浪实时行情",
            "name": values[0],
            "date": date_text,
            "time": time_text,
            "datetime": f"{date_text} {time_text}",
            "open": to_float(values[1]),
            "previous_close": to_float(values[2]),
            "price": price,
            "high": to_float(values[4]),
            "low": to_float(values[5]),
            "bid": to_float(values[6]),
            "ask": to_float(values[7]),
            "volume": to_float(values[8]),
            "amount": to_float(values[9]),
            "levels": sina_levels(values),
        }
    except Exception:
        return {}


def sina_levels(values: list[str]) -> list[dict[str, Any]]:
    levels: list[dict[str, Any]] = []
    buy_start = 10
    sell_start = 20
    for index in range(5, 0, -1):
        offset = sell_start + (index - 1) * 2
        levels.append({"item": f"卖{index}", "value": to_float(values[offset + 1]), "volume": to_float(values[offset])})
    for index in range(1, 6):
        offset = buy_start + (index - 1) * 2
        levels.append({"item": f"买{index}", "value": to_float(values[offset + 1]), "volume": to_float(values[offset])})
    return levels


def estimate_intraday_from_quote(history: pd.DataFrame, quote: dict[str, Any]) -> list[dict[str, Any]]:
    if not quote:
        return []
    trading_times = a_share_trading_times()
    quote_time = str(quote.get("time") or "15:00")
    current_index = max((index for index, value in enumerate(trading_times) if value <= quote_time), default=0)
    times = trading_times[: current_index + 1]
    if not times:
        return []
    total = max(1, len(times))
    open_ = to_float(quote.get("open")) or to_float(quote.get("previous_close")) or to_float(quote.get("price"))
    close = to_float(quote.get("price"))
    high = max(value for value in [to_float(quote.get("high")), open_, close] if value is not None)
    low = min(value for value in [to_float(quote.get("low")), open_, close] if value is not None)
    volume_total = to_float(quote.get("volume")) or 0
    amount_total = to_float(quote.get("amount")) or 0
    date_text = str(quote.get("date") or date.today().strftime("%Y-%m-%d"))
    rows = []
    cumulative_price = 0.0
    for index, time_text in enumerate(times):
        t = index / max(1, total - 1)
        trend = open_ + (close - open_) * t
        wave = math.sin(math.pi * t) * (high + low - open_ - close) * 0.10
        pulse = math.sin(2 * math.pi * t) * (high - low) * 0.06
        price = min(max(trend + wave + pulse, low), high)
        if index == 0:
            price = open_
        elif index == total - 1:
            price = close
        cumulative_price += price
        rows.append(
            {
                "datetime": f"{date_text} {time_text}",
                "date": date_text,
                "time": time_text,
                "open": safe_round(price),
                "close": safe_round(price),
                "high": safe_round(price),
                "low": safe_round(price),
                "volume": safe_round(volume_total / total, 0),
                "amount": safe_round(amount_total / total, 0),
                "avg": safe_round(cumulative_price / (index + 1)),
            }
        )
    return rows


def a_share_trading_times() -> list[str]:
    trading_times = []
    for hour, minute_start, minute_end in [(9, 30, 59), (10, 0, 59), (11, 0, 30), (13, 0, 59), (14, 0, 59), (15, 0, 0)]:
        for minute in range(minute_start, minute_end + 1):
            trading_times.append(f"{hour:02d}:{minute:02d}")
    return trading_times


def normalize_intraday_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    rows: list[dict[str, Any]] = []
    columns = list(df.columns)
    for _, row in df.iterrows():
        time_value = row[columns[0]]
        dt = pd.to_datetime(time_value, errors="coerce")
        if pd.isna(dt):
            continue
        # AkShare minute interfaces currently return: time, open, close, high, low, volume, amount, avg.
        open_ = to_float(row[columns[1]]) if len(columns) > 1 else None
        close = to_float(row[columns[2]]) if len(columns) > 2 else None
        high = to_float(row[columns[3]]) if len(columns) > 3 else close
        low = to_float(row[columns[4]]) if len(columns) > 4 else close
        volume = to_float(row[columns[5]]) if len(columns) > 5 else 0
        amount = to_float(row[columns[6]]) if len(columns) > 6 else 0
        avg = to_float(row[columns[7]]) if len(columns) > 7 else close
        rows.append(
            {
                "datetime": dt.strftime("%Y-%m-%d %H:%M"),
                "date": dt.strftime("%Y-%m-%d"),
                "time": dt.strftime("%H:%M"),
                "open": safe_round(open_),
                "close": safe_round(close),
                "high": safe_round(high),
                "low": safe_round(low),
                "volume": safe_round(volume, 0),
                "amount": safe_round(amount, 0),
                "avg": safe_round(avg),
            }
        )
    return rows


def estimate_intraday_from_daily(history: pd.DataFrame) -> list[dict[str, Any]]:
    if history.empty:
        return []
    trading_times = a_share_trading_times()
    total = max(1, len(trading_times))
    rows = []
    for _, daily in history.tail(5).iterrows():
        open_ = float(daily["open"])
        close = float(daily["close"])
        high = float(daily["high"])
        low = float(daily["low"])
        volume_total = float(daily.get("volume", 0) or 0)
        amount_total = float(daily.get("amount", 0) or 0)
        date_text = str(daily["date"])
        cumulative_price = 0.0
        for index, time_text in enumerate(trading_times):
            t = index / max(1, total - 1)
            trend = open_ + (close - open_) * t
            midday_wave = math.sin(math.pi * t)
            pulse = math.sin(2 * math.pi * t) * (high - low) * 0.08
            price = trend + midday_wave * (high + low - open_ - close) * 0.12 + pulse
            if index == 0:
                price = open_
            elif index == total - 1:
                price = close
            price = min(max(price, low), high)
            cumulative_price += price
            avg = cumulative_price / (index + 1)
            volume_shape = 1.15 + 0.65 * abs(t - 0.5)
            rows.append(
                {
                    "datetime": f"{date_text} {time_text}",
                    "date": date_text,
                    "time": time_text,
                    "open": safe_round(price),
                    "close": safe_round(price),
                    "high": safe_round(price),
                    "low": safe_round(price),
                    "volume": safe_round(volume_total / total * volume_shape, 0),
                    "amount": safe_round(amount_total / total * volume_shape, 0),
                    "avg": safe_round(avg),
                }
            )
    return rows


def fetch_order_book(symbol: str, history: pd.DataFrame) -> dict[str, Any]:
    try:
        import akshare as ak

        df = call_akshare(ak.stock_bid_ask_em, symbol=symbol)
        rows = dataframe_records(df)
        return {
            "available": True,
            "source": "东方财富盘口",
            "rows": rows[:80],
            "fallback": False,
        }
    except Exception as exc:
        quote = fetch_realtime_quote(symbol)
        if quote.get("levels"):
            return {
                "available": True,
                "source": "新浪五档盘口",
                "rows": [
                    {"item": row["item"], "value": row["value"], "volume": row["volume"]}
                    for row in quote["levels"]
                ],
                "fallback": False,
            }
        latest = history.iloc[-1] if not history.empty else {}
        previous = history.iloc[-2] if len(history) > 1 else latest
        price = safe_round(latest.get("close"))
        pct = safe_round(latest.get("pct_change"), 2)
        return {
            "available": False,
            "source": "盘口接口暂不可用",
            "error": str(exc)[:220],
            "fallback": True,
            "rows": [
                {"item": "参考收盘价", "value": price},
                {"item": "当日涨跌幅", "value": f"{pct}%"},
                {"item": "昨收", "value": safe_round(previous.get("close"))},
                {"item": "成交量", "value": safe_round(latest.get("volume"), 0)},
                {"item": "成交额", "value": safe_round(latest.get("amount"), 0)},
            ],
        }


def fetch_capital_flow(symbol: str, asset_type: str, history: pd.DataFrame) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    available = False
    source = "本地量价估算"
    error = ""
    if asset_type == "stock":
        try:
            import akshare as ak

            market = "sh" if symbol.startswith("6") else "sz"
            df = call_akshare(ak.stock_individual_fund_flow, stock=symbol, market=market)
            rows = normalize_fund_flow_records(df)
            available = bool(rows)
            source = "东方财富个股资金流"
        except Exception as exc:
            error = str(exc)[:220]
    if not rows:
        rows = estimate_fund_flow(history)
    summary = summarize_capital_flow(rows)
    return {
        "available": available,
        "source": source,
        "error": error,
        "summary": summary,
        "rows": rows[-30:],
    }


def fetch_chip_profile(symbol: str, asset_type: str, history: pd.DataFrame) -> dict[str, Any]:
    eastmoney_rows: list[dict[str, Any]] = []
    error = ""
    if asset_type == "stock":
        try:
            import akshare as ak

            df = call_akshare(ak.stock_cyq_em, symbol=symbol, adjust="")
            eastmoney_rows = dataframe_records(df.tail(30))
        except Exception as exc:
            error = str(exc)[:220]
    profile = estimate_chip_profile(history)
    return {
        "available": bool(eastmoney_rows),
        "source": "东方财富筹码分布" if eastmoney_rows else "本地成交量价格分布估算",
        "error": error,
        "rows": eastmoney_rows,
        "profile": profile,
        "peaks": profile[:5],
    }


def fetch_symbol_news(symbol: str) -> dict[str, Any]:
    try:
        import akshare as ak

        df = call_akshare(ak.stock_news_em, symbol=symbol)
        rows = []
        for item in dataframe_records(df.head(12)):
            title = first_value(item, ["新闻标题", "标题", "title"]) or pick_by_position(item, 1)
            content = first_value(item, ["新闻内容", "内容", "content"]) or pick_by_position(item, 2)
            time = first_value(item, ["发布时间", "时间", "time"]) or pick_by_position(item, 3)
            source = first_value(item, ["文章来源", "来源", "source"]) or pick_by_position(item, 4)
            url = first_value(item, ["新闻链接", "链接", "url"]) or pick_by_position(item, 5)
            rows.append(
                {
                    "title": title,
                    "content": content,
                    "time": time,
                    "source": source,
                    "url": url,
                    "sentiment": rough_news_sentiment(f"{title} {content}"),
                }
            )
        return {"available": True, "source": "东方财富个股新闻", "rows": rows}
    except Exception as exc:
        return {"available": False, "source": "新闻接口暂不可用", "error": str(exc)[:220], "rows": []}


def normalize_fund_flow_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for item in dataframe_records(df):
        values = list(item.values())
        rows.append(
            {
                "date": pick_named_or_position(item, ["日期"], values, 0),
                "close": to_float(pick_named_or_position(item, ["收盘价", "收盘"], values, 1)),
                "pct_change": to_float(pick_named_or_position(item, ["涨跌幅"], values, 2)),
                "main_net": to_float(pick_named_or_position(item, ["主力净流入-净额", "主力净流入净额"], values, 3)),
                "main_net_pct": to_float(pick_named_or_position(item, ["主力净流入-净占比", "主力净流入净占比"], values, 4)),
                "super_net": to_float(pick_named_or_position(item, ["超大单净流入-净额", "超大单净流入净额"], values, 5)),
                "big_net": to_float(pick_named_or_position(item, ["大单净流入-净额", "大单净流入净额"], values, 7)),
                "mid_net": to_float(pick_named_or_position(item, ["中单净流入-净额", "中单净流入净额"], values, 9)),
                "small_net": to_float(pick_named_or_position(item, ["小单净流入-净额", "小单净流入净额"], values, 11)),
            }
        )
    return rows


def estimate_fund_flow(history: pd.DataFrame) -> list[dict[str, Any]]:
    df = history.tail(30).copy()
    rows = []
    for _, row in df.iterrows():
        pct = to_float(row.get("pct_change")) or 0
        amount = to_float(row.get("amount")) or 0
        volume_bias = 1 if pct >= 0 else -1
        main_net = amount * min(abs(pct) / 100, 0.08) * volume_bias
        rows.append(
            {
                "date": row["date"],
                "close": safe_round(row.get("close")),
                "pct_change": safe_round(pct, 2),
                "main_net": safe_round(main_net, 0),
                "main_net_pct": safe_round(main_net / amount * 100, 2) if amount else 0,
                "super_net": safe_round(main_net * 0.35, 0),
                "big_net": safe_round(main_net * 0.45, 0),
                "mid_net": safe_round(-main_net * 0.20, 0),
                "small_net": safe_round(-main_net * 0.60, 0),
            }
        )
    return rows


def summarize_capital_flow(rows: list[dict[str, Any]]) -> dict[str, Any]:
    recent = rows[-5:]
    main_sum = sum(to_float(row.get("main_net")) or 0 for row in recent)
    super_sum = sum(to_float(row.get("super_net")) or 0 for row in recent)
    direction = "净流入" if main_sum > 0 else "净流出" if main_sum < 0 else "平衡"
    return {
        "five_day_main_net": safe_round(main_sum, 0),
        "five_day_super_net": safe_round(super_sum, 0),
        "direction": direction,
        "strength": min(100, round(abs(main_sum) / 50_000_000 * 100, 1)),
    }


def estimate_chip_profile(history: pd.DataFrame) -> list[dict[str, Any]]:
    df = history.tail(120).copy()
    if df.empty:
        return []
    low = float(df["low"].min())
    high = float(df["high"].max())
    if high <= low:
        return []
    bins = 28
    step = (high - low) / bins
    buckets = [{"price": low + step * (i + 0.5), "volume": 0.0} for i in range(bins)]
    for _, row in df.iterrows():
        price = float(row["close"])
        volume = float(row.get("volume", 0) or 0)
        index = max(0, min(bins - 1, int((price - low) / step)))
        buckets[index]["volume"] += volume
    max_volume = max(bucket["volume"] for bucket in buckets) or 1
    return [
        {
            "price": safe_round(bucket["price"]),
            "volume": safe_round(bucket["volume"], 0),
            "weight": safe_round(bucket["volume"] / max_volume * 100, 2),
        }
        for bucket in sorted(buckets, key=lambda row: row["volume"], reverse=True)
    ]


def infer_main_force(
    signal: dict[str, Any],
    capital: dict[str, Any],
    chips: dict[str, Any],
    history: pd.DataFrame,
) -> dict[str, Any]:
    score = 0.0
    reasons = []
    summary = capital.get("summary", {})
    main_net = to_float(summary.get("five_day_main_net")) or 0
    if main_net > 0:
        score += 25
        reasons.append("近5日主力资金偏净流入")
    elif main_net < 0:
        reasons.append("近5日主力资金偏净流出")
    if signal.get("score", 0) >= 68:
        score += 25
        reasons.append("策略综合分达到买入区")
    latest = add_indicators(history).dropna().tail(1)
    if not latest.empty:
        row = latest.iloc[0]
        if row.get("vol_ratio", 0) > 1.15:
            score += 15
            reasons.append("近期量能放大")
        if row.get("close", 0) > row.get("ma20", 0) > row.get("ma60", 0):
            score += 20
            reasons.append("价格站上 20/60 日均线")
        if row.get("macd_hist", 0) > 0:
            score += 10
            reasons.append("MACD 动能为正")
    if chips.get("peaks"):
        score += 5
        reasons.append("已有筹码峰估算，可观察压力/支撑区")
    score = min(100, round(score, 1))
    if score >= 70:
        label = "明盘资金与量价共振偏强"
    elif score >= 45:
        label = "主力行为推断中性"
    else:
        label = "未发现强主力共振"
    return {
        "score": score,
        "label": label,
        "reasons": reasons or ["公开数据不足，暂不做强判断"],
        "notice": "暗盘不可直接观测，本项仅基于公开盘口、资金流、量价和筹码分布推断。",
    }


def run_symbol_backtest(
    provider: DataProvider,
    item: UniverseItem,
    settings: dict[str, Any],
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    history = provider.get_daily_history(item.symbol, item.asset_type, start_date, end_date, force=False)
    benchmark = provider.get_daily_history("510300", "etf", start_date, end_date, force=False)
    if history.empty or len(history) < 90:
        return {"available": False, "reason": "历史数据不足，无法做单标的策略回测"}

    dates = list(history["date"])
    cash = float(settings["initial_cash"])
    initial_cash = cash
    holdings: dict[str, dict[str, Any]] = {}
    histories = {item.symbol: history}
    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    high_water = initial_cash
    budget_limit = initial_cash * float(settings["max_single_position_pct"])
    rebalance_interval = int(settings["rebalance_interval_days"])

    for index, current_date in enumerate(dates):
        equity = cash + mark_to_market(holdings, histories, current_date)
        high_water = max(high_water, equity)
        drawdown = (equity / high_water - 1) if high_water else 0
        equity_curve.append({"date": current_date, "equity": round(equity, 2), "drawdown": round(drawdown, 4)})

        if index < 90 or index % rebalance_interval != 0:
            continue

        hist = history_until(history, current_date)
        bench_hist = history_until(benchmark, current_date) if not benchmark.empty else hist
        market = market_regime(bench_hist)
        signal = score_symbol(item, hist, market, settings)

        if item.symbol in holdings and (signal["action"] == "SELL" or market["state"] == "risk_off"):
            trade = sell_position(
                item.symbol,
                item,
                holdings,
                histories,
                current_date,
                settings,
                market["reason"] if market["state"] == "risk_off" else signal["reason"],
            )
            if trade:
                cash += trade["amount"] - trade["fee"] - trade["tax"]
                trades.append(trade)

        if item.symbol not in holdings and signal["action"] == "BUY":
            budget = min(cash, budget_limit)
            trade = buy_position(item.symbol, item, histories, current_date, budget, settings, signal["reason"])
            if trade:
                cash -= trade["amount"] + trade["fee"]
                holdings[item.symbol] = {
                    "shares": trade["shares"],
                    "avg_price": trade["price"],
                    "name": trade["name"],
                    "buy_date": current_date,
                }
                trades.append(trade)

    final_date = dates[-1]
    final_equity = cash + mark_to_market(holdings, histories, final_date)
    metrics = calculate_metrics(equity_curve, initial_cash, final_equity, trades)
    return {
        "available": True,
        "start_date": dates[0],
        "end_date": final_date,
        "initial_cash": round(initial_cash, 2),
        "final_equity": round(final_equity, 2),
        "max_position_cash": round(budget_limit, 2),
        "holdings": holdings,
        "trades": trades[-20:],
        **metrics,
    }


def build_advice(signal: dict[str, Any], market: dict[str, Any], backtest: dict[str, Any]) -> dict[str, Any]:
    action = signal.get("action", "WAIT")
    price = signal.get("price")
    score = signal.get("score", 0)
    if action == "BUY":
        summary = "策略允许纳入候选买入，但仍建议用限价和分批方式，避免追高。"
        trade = "可按交易计划小仓试入；若跌破 20 日均线或综合分跌破 45，优先退出。"
    elif action == "WATCH":
        summary = "当前值得观察，信号还不够强，不建议急着开仓。"
        trade = "等待放量站上关键均线或评分升至买入阈值后再考虑。"
    elif action == "SELL":
        summary = "当前策略不支持新开仓，已有仓位应考虑减仓或退出。"
        trade = "若持有，优先看 20 日均线、MACD 动能和市场风控状态。"
    else:
        summary = "当前数据或信号不足，暂不建议交易。"
        trade = "先补齐数据并观察至少一个调仓周期。"

    risk_notes = [
        "建议只作为交易辅助，不作为收益保证。",
        f"当前市场状态：{market.get('state')}，{market.get('reason')}",
    ]
    if backtest.get("available"):
        risk_notes.append(
            f"单标的策略回测总收益 {backtest.get('total_return', 0) * 100:.2f}%，最大回撤 {backtest.get('max_drawdown', 0) * 100:.2f}%。"
        )
    if price:
        risk_notes.append(f"参考价 {price}，请以实际盘口和成交情况为准。")
    return {"summary": summary, "trade": trade, "risk_notes": risk_notes, "score": score, "action": action}


def safe_round(value: Any, digits: int = 3) -> float | None:
    try:
        if pd.isna(value):
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def dataframe_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    out = df.copy()
    for column in out.columns:
        out[column] = out[column].map(clean_value)
    return out.to_dict("records")


def clean_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (int, float, str)):
        return value
    return str(value)


def first_value(item: dict[str, Any], names: list[str]) -> Any:
    for name in names:
        if name in item and item[name] not in (None, ""):
            return item[name]
    return None


def pick_by_position(item: dict[str, Any], index: int) -> Any:
    values = list(item.values())
    if 0 <= index < len(values):
        return values[index]
    return None


def pick_named_or_position(item: dict[str, Any], names: list[str], values: list[Any], index: int) -> Any:
    named = first_value(item, names)
    if named is not None:
        return named
    if 0 <= index < len(values):
        return values[index]
    return None


def to_float(value: Any) -> float | None:
    try:
        if value is None or value == "-":
            return None
        if isinstance(value, str):
            value = value.replace("%", "").replace(",", "")
        return float(value)
    except (TypeError, ValueError):
        return None


def rough_news_sentiment(text: str) -> str:
    positive = ["利好", "增长", "增持", "突破", "中标", "回购", "盈利", "上调", "创新高", "改善"]
    negative = ["利空", "下降", "减持", "亏损", "处罚", "风险", "下调", "退市", "诉讼", "暴跌"]
    pos = sum(word in text for word in positive)
    neg = sum(word in text for word in negative)
    if pos > neg:
        return "偏利好"
    if neg > pos:
        return "偏利空"
    return "中性"
