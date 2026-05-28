from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .analysis import analyze_symbol
from .ai_clients import ai_status
from .backtest import run_backtest
from .broker import BrokerOrder, build_broker, preview_order
from .config import DEFAULT_SETTINGS, DEFAULT_UNIVERSE
from .data_provider import DataProvider
from .database import (
    init_db,
    latest_backtest,
    latest_signals,
    list_backtests,
    save_backtest,
    save_signals,
)
from .scheduler import build_scheduler, scheduler_status
from .strategy import rank_universe


STATIC_DIR = Path(__file__).resolve().parent / "static"
provider = DataProvider()
scheduler = None


class BacktestRequest(BaseModel):
    start_date: str | None = Field(default=None, description="YYYYMMDD 或 YYYY-MM-DD")
    end_date: str | None = Field(default=None, description="YYYYMMDD 或 YYYY-MM-DD")
    settings: dict[str, Any] = Field(default_factory=dict)


class SettingsRequest(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)


class BrokerOrderRequest(BaseModel):
    symbol: str = Field(description="6 位股票或 ETF 代码")
    side: str = Field(description="BUY 或 SELL")
    quantity: int = Field(gt=0, description="委托数量")
    price: float | None = Field(default=None, gt=0, description="限价")
    price_type: str = Field(default="LIMIT", description="LIMIT 或 MARKET")
    strategy: str = Field(default="manual")
    remark: str = Field(default="")
    dry_run: bool = Field(default=True, description="默认只生成指令，不实盘下单")
    confirm_live: bool = Field(default=False, description="实盘下单二次确认")


def merged_settings(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **(extra or {})}


def strategy_settings(initial_cash: float | None = None, strategy: str = "balanced") -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    if initial_cash and initial_cash > 0:
        settings["initial_cash"] = float(initial_cash)

    profiles = {
        "conservative": {
            "strategy_name": "稳健趋势",
            "buy_score_threshold": 72.0,
            "watch_score_threshold": 62.0,
            "max_single_position_pct": 0.25,
            "target_gross_exposure": 0.60,
            "max_drawdown": 0.10,
        },
        "balanced": {
            "strategy_name": "均衡多因子",
            "buy_score_threshold": 68.0,
            "watch_score_threshold": 58.0,
            "max_single_position_pct": 0.35,
            "target_gross_exposure": 0.90,
            "max_drawdown": 0.15,
        },
        "aggressive": {
            "strategy_name": "激进动量",
            "buy_score_threshold": 63.0,
            "watch_score_threshold": 54.0,
            "max_single_position_pct": 0.50,
            "target_gross_exposure": 1.00,
            "max_drawdown": 0.18,
        },
    }
    settings.update(profiles.get(strategy, profiles["balanced"]))
    settings["strategy_key"] = strategy if strategy in profiles else "balanced"
    return settings


def update_data_job() -> None:
    provider.update_default_universe(years=3, force=True)


def run_signals_job() -> None:
    histories = provider.load_cached_universe(DEFAULT_UNIVERSE)
    ranked = rank_universe(DEFAULT_UNIVERSE, histories, DEFAULT_SETTINGS)
    save_signals(ranked["signals"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    global scheduler
    init_db()
    scheduler = build_scheduler(update_data_job, run_signals_job)
    scheduler.start()
    try:
        yield
    finally:
        if scheduler and scheduler.running:
            scheduler.shutdown(wait=False)


app = FastAPI(
    title="A 股量化交易辅助平台",
    description="本地运行的 A 股/ETF 选股、择时、回测、盯盘和半自动交易平台。",
    version="0.1.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "akshare_available": provider.akshare_available,
        "akshare_error": provider.akshare_error,
        "scheduler": scheduler_status(scheduler),
        "risk_notice": "平台用于研究和交易辅助，不保证盈利；实盘请人工确认并控制风险。",
    }


@app.get("/api/ai/status")
def get_ai_status() -> dict[str, Any]:
    return ai_status()


@app.get("/api/universe")
def universe() -> list[dict[str, Any]]:
    return [item.__dict__ for item in DEFAULT_UNIVERSE]


@app.get("/api/settings")
def settings() -> dict[str, Any]:
    return {
        "settings": DEFAULT_SETTINGS,
        "profile": {
            "capital": 15_000,
            "market": "沪深主板 + ETF",
            "risk": "偏激进",
            "max_drawdown": "15%",
            "trade_mode": "半自动信号，人工下单",
        },
    }


@app.get("/api/broker/status")
def broker_status() -> dict[str, Any]:
    broker = build_broker()
    return broker.status()


@app.get("/api/broker/realtime/{symbol}")
async def broker_realtime(symbol: str) -> dict[str, Any]:
    broker = build_broker()
    return await asyncio.to_thread(broker.realtime_quote, symbol)


@app.get("/api/broker/account")
async def broker_account() -> dict[str, Any]:
    broker = build_broker()
    return await asyncio.to_thread(broker.account_snapshot)


@app.post("/api/broker/order/preview")
def broker_order_preview(request: BrokerOrderRequest) -> dict[str, Any]:
    return preview_order(
        BrokerOrder(
            symbol=request.symbol,
            side=request.side,
            quantity=request.quantity,
            price=request.price,
            price_type=request.price_type,
            strategy=request.strategy,
            remark=request.remark,
        )
    )


@app.post("/api/broker/order/submit")
async def broker_order_submit(request: BrokerOrderRequest) -> dict[str, Any]:
    order = BrokerOrder(
        symbol=request.symbol,
        side=request.side,
        quantity=request.quantity,
        price=request.price,
        price_type=request.price_type,
        strategy=request.strategy,
        remark=request.remark,
    )
    preview = preview_order(order)
    if not preview["ok"]:
        raise HTTPException(status_code=400, detail=preview)
    broker = build_broker()
    if request.dry_run:
        return {
            "submitted": False,
            "mode": "dry_run",
            "message": "已完成订单校验；dry_run=true，未提交到券商。",
            "preview": preview,
            "broker": broker.status(),
        }
    if not request.confirm_live:
        raise HTTPException(status_code=400, detail="实盘下单需要 confirm_live=true 进行二次确认")
    return await asyncio.to_thread(broker.place_order, order)


@app.post("/api/data/update")
async def update_data() -> dict[str, Any]:
    result = await asyncio.to_thread(provider.update_default_universe, 3, True)
    return result


@app.get("/api/data/snapshot")
async def snapshot() -> dict[str, Any]:
    rows = await asyncio.to_thread(provider.get_spot_snapshot, DEFAULT_UNIVERSE)
    return {"rows": rows}


@app.get("/api/symbol/{symbol}/analysis")
async def symbol_analysis(
    symbol: str,
    initial_cash: float | None = Query(default=None, ge=1000),
    strategy: str = Query(default="balanced"),
    run_backtest: bool = Query(default=True),
) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            analyze_symbol,
            provider,
            symbol,
            strategy_settings(initial_cash, strategy),
            None,
            None,
            run_backtest,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/market/hot")
def hot_symbols() -> dict[str, Any]:
    signals = latest_signals()
    if signals:
        rows = [
            {
                "symbol": row.get("symbol"),
                "name": row.get("name"),
                "asset_type": row.get("asset_type"),
                "score": row.get("score"),
                "action": row.get("action"),
                "reason": row.get("reason", "")[:80],
            }
            for row in signals
            if row.get("symbol")
        ][:8]
    else:
        preferred = ["510300", "159995", "515790", "512100", "600036", "600900", "000001", "601899"]
        rows = [
            {
                "symbol": item.symbol,
                "name": item.name,
                "asset_type": item.asset_type,
                "score": None,
                "action": "HOT",
                "reason": "默认热门候选",
            }
            for code in preferred
            for item in DEFAULT_UNIVERSE
            if item.symbol == code
        ]
    return {"rows": rows[:8], "source": "最新策略热榜 / 默认候选"}


@app.post("/api/signals/run")
async def run_signals(request: SettingsRequest | None = None) -> dict[str, Any]:
    req_settings = request.settings if request else {}
    settings_payload = merged_settings(req_settings)
    histories = await asyncio.to_thread(provider.load_cached_universe, DEFAULT_UNIVERSE)
    ranked = await asyncio.to_thread(rank_universe, DEFAULT_UNIVERSE, histories, settings_payload)
    save_signals(ranked["signals"])
    return ranked


@app.get("/api/signals/latest")
def get_latest_signals() -> dict[str, Any]:
    return {"signals": latest_signals()}


@app.post("/api/backtest/run")
async def run_backtest_api(request: BacktestRequest | None = None) -> dict[str, Any]:
    request = request or BacktestRequest()
    settings_payload = merged_settings(request.settings)
    result = await asyncio.to_thread(
        run_backtest,
        provider,
        DEFAULT_UNIVERSE,
        settings_payload,
        normalize_date(request.start_date),
        normalize_date(request.end_date),
    )
    result["id"] = save_backtest(result)
    return result


@app.get("/api/backtests/latest")
def get_latest_backtest() -> dict[str, Any]:
    return {"backtest": latest_backtest()}


@app.get("/api/backtests")
def get_backtests() -> dict[str, Any]:
    return {"items": list_backtests()}


@app.get("/api/portfolio/plan")
def portfolio_plan() -> dict[str, Any]:
    signals = latest_signals()
    buys = [row for row in signals if row.get("action") == "BUY" and row.get("affordable")]
    max_positions = int(DEFAULT_SETTINGS["max_positions"])
    cash_per_position = DEFAULT_SETTINGS["initial_cash"] * DEFAULT_SETTINGS["target_gross_exposure"] / max_positions
    plan = []
    for row in buys[:max_positions]:
        price = float(row["price"] or 0)
        shares = int(cash_per_position / price / 100) * 100 if price > 0 else 0
        if shares <= 0:
            continue
        plan.append(
            {
                "symbol": row["symbol"],
                "name": row["name"],
                "asset_type": row["asset_type"],
                "action": "BUY",
                "price_ref": row["price"],
                "shares": shares,
                "estimated_cash": round(shares * price, 2),
                "reason": row["reason"],
            }
        )
    return {
        "mode": "半自动：请在同花顺或券商客户端人工确认",
        "cash_per_position": round(cash_per_position, 2),
        "max_positions": max_positions,
        "plan": plan,
    }


def normalize_date(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace("-", "")
