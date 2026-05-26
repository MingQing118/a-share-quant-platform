from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "quant_platform.sqlite3"

INITIAL_CAPITAL = 15_000.0
MAX_DRAWDOWN = 0.15
RISK_PROFILE = "aggressive"

MAIN_BOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")


@dataclass(frozen=True)
class UniverseItem:
    symbol: str
    name: str
    asset_type: str


DEFAULT_UNIVERSE: list[UniverseItem] = [
    UniverseItem("510300", "沪深300ETF", "etf"),
    UniverseItem("510500", "中证500ETF", "etf"),
    UniverseItem("512100", "中证1000ETF", "etf"),
    UniverseItem("510050", "上证50ETF", "etf"),
    UniverseItem("512880", "证券ETF", "etf"),
    UniverseItem("512800", "银行ETF", "etf"),
    UniverseItem("512660", "军工ETF", "etf"),
    UniverseItem("515790", "光伏ETF", "etf"),
    UniverseItem("159928", "消费ETF", "etf"),
    UniverseItem("159995", "芯片ETF", "etf"),
    UniverseItem("600036", "招商银行", "stock"),
    UniverseItem("601318", "中国平安", "stock"),
    UniverseItem("600900", "长江电力", "stock"),
    UniverseItem("601899", "紫金矿业", "stock"),
    UniverseItem("601088", "中国神华", "stock"),
    UniverseItem("600276", "恒瑞医药", "stock"),
    UniverseItem("600030", "中信证券", "stock"),
    UniverseItem("000001", "平安银行", "stock"),
    UniverseItem("000333", "美的集团", "stock"),
    UniverseItem("002475", "立讯精密", "stock"),
]


DEFAULT_SETTINGS = {
    "initial_cash": INITIAL_CAPITAL,
    "max_drawdown": MAX_DRAWDOWN,
    "max_positions": 3,
    "max_single_position_pct": 0.35,
    "target_gross_exposure": 0.90,
    "rebalance_interval_days": 5,
    "commission_rate": 0.00025,
    "min_commission": 5.0,
    "stamp_tax_rate": 0.0005,
    "slippage_rate": 0.0005,
    "buy_score_threshold": 68.0,
    "watch_score_threshold": 58.0,
    "sell_score_threshold": 45.0,
}

