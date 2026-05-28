from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class BrokerOrder:
    symbol: str
    side: str
    quantity: int
    price: float | None = None
    price_type: str = "LIMIT"
    strategy: str = "manual"
    remark: str = ""

    def normalized(self) -> "BrokerOrder":
        symbol = "".join(ch for ch in str(self.symbol) if ch.isdigit()).zfill(6)
        side = self.side.upper().strip()
        price_type = self.price_type.upper().strip()
        return BrokerOrder(
            symbol=symbol,
            side=side,
            quantity=int(self.quantity),
            price=float(self.price) if self.price is not None else None,
            price_type=price_type,
            strategy=self.strategy or "manual",
            remark=self.remark or "",
        )


class BrokerAdapter:
    name = "manual"

    def status(self) -> dict[str, Any]:
        raise NotImplementedError

    def realtime_quote(self, symbol: str) -> dict[str, Any]:
        raise NotImplementedError

    def account_snapshot(self) -> dict[str, Any]:
        raise NotImplementedError

    def place_order(self, order: BrokerOrder) -> dict[str, Any]:
        raise NotImplementedError


class ManualBroker(BrokerAdapter):
    name = "manual"

    def status(self) -> dict[str, Any]:
        return {
            "adapter": self.name,
            "connected": False,
            "configured": False,
            "live_enabled": False,
            "mode": "半自动：平台只生成订单，用户在券商客户端人工确认",
            "requirements": ["开通券商量化权限", "确认订单参数", "人工在同花顺/券商客户端下单"],
        }

    def realtime_quote(self, symbol: str) -> dict[str, Any]:
        return {
            "available": False,
            "adapter": self.name,
            "symbol": normalize_symbol(symbol),
            "message": "当前为手动模式，未连接券商实时行情。",
            "requirements": self.status()["requirements"],
        }

    def account_snapshot(self) -> dict[str, Any]:
        return {
            "available": False,
            "adapter": self.name,
            "message": "当前为手动模式，未连接券商账户。",
            "asset": {},
            "positions": [],
            "orders": [],
            "trades": [],
        }

    def place_order(self, order: BrokerOrder) -> dict[str, Any]:
        normalized = order.normalized()
        return {
            "submitted": False,
            "mode": "manual",
            "ticket": f"MANUAL-{int(time.time())}",
            "message": "已生成半自动交易指令，请在券商客户端人工确认下单。",
            "order": asdict(normalized),
            "qmt_symbol": qmt_symbol(normalized.symbol),
        }


class QmtBroker(BrokerAdapter):
    name = "qmt"

    def __init__(self) -> None:
        self.path = os.getenv("QMT_USER_PATH", "").strip()
        self.account_id = os.getenv("QMT_ACCOUNT_ID", "").strip()
        self.account_type = os.getenv("QMT_ACCOUNT_TYPE", "STOCK").strip().upper()
        self.live_enabled = os.getenv("BROKER_ENABLE_LIVE", "").lower() == "true"

    def status(self) -> dict[str, Any]:
        xtquant_available = self._xtquant_available()
        xtdata_available = self._xtdata_available()
        ready = bool(self.path and self.account_id and xtquant_available)
        return {
            "adapter": self.name,
            "connected": False,
            "configured": ready,
            "live_enabled": self.live_enabled,
            "xtquant_available": xtquant_available,
            "xtdata_available": xtdata_available,
            "qmt_user_path_set": bool(self.path),
            "account_id_set": bool(self.account_id),
            "account_type": self.account_type,
            "mode": "QMT 只读信息接口" if not self.live_enabled else "QMT 实盘接口已开启",
            "requirements": [
                "安装并登录券商提供的 QMT / miniQMT 客户端",
                "开通中信建投量化交易权限",
                "安装 xtquant Python 包",
                "配置 QMT_USER_PATH、QMT_ACCOUNT_ID、BROKER_ENABLE_LIVE",
            ],
        }

    def realtime_quote(self, symbol: str) -> dict[str, Any]:
        code = qmt_symbol(normalize_symbol(symbol))
        try:
            from xtquant import xtdata
        except Exception as exc:
            return {
                "available": False,
                "adapter": self.name,
                "symbol": code,
                "message": f"xtdata 不可用：{exc}",
            }
        try:
            if self.path:
                xtdata.data_dir = self.path
            connect = getattr(xtdata, "connect", None)
            if callable(connect):
                connect()
            raw = xtdata.get_full_tick([code])
            tick = raw.get(code, {}) if isinstance(raw, dict) else {}
            if not tick:
                return {
                    "available": False,
                    "adapter": self.name,
                    "symbol": code,
                    "message": "QMT 未返回 tick。请确认 miniQMT 已启动、已登录，且该标的有行情权限。",
                    "raw": safe_value(raw),
                }
            return {
                "available": True,
                "adapter": self.name,
                "source": "QMT xtdata.get_full_tick",
                "symbol": code,
                "quote": normalize_tick(tick),
                "raw": safe_value(tick),
            }
        except Exception as exc:
            return {
                "available": False,
                "adapter": self.name,
                "symbol": code,
                "message": f"QMT 行情读取失败：{exc}",
            }

    def account_snapshot(self) -> dict[str, Any]:
        if not self.path or not self.account_id:
            return {
                "available": False,
                "adapter": self.name,
                "message": "QMT_USER_PATH 或 QMT_ACCOUNT_ID 未配置。",
                "asset": {},
                "positions": [],
                "orders": [],
                "trades": [],
            }
        try:
            trader, account = self._connect_trader()
            asset = safe_query(trader, "query_stock_asset", account)
            positions = safe_query(trader, "query_stock_positions", account) or []
            orders = safe_query(trader, "query_stock_orders", account) or []
            trades = safe_query(trader, "query_stock_trades", account) or []
            return {
                "available": True,
                "adapter": self.name,
                "source": "QMT XtQuantTrader",
                "asset": object_to_dict(asset),
                "positions": [object_to_dict(item) for item in ensure_list(positions)],
                "orders": [object_to_dict(item) for item in ensure_list(orders)],
                "trades": [object_to_dict(item) for item in ensure_list(trades)],
            }
        except Exception as exc:
            return {
                "available": False,
                "adapter": self.name,
                "message": f"QMT 账户读取失败：{exc}",
                "asset": {},
                "positions": [],
                "orders": [],
                "trades": [],
            }

    def place_order(self, order: BrokerOrder) -> dict[str, Any]:
        normalized = order.normalized()
        if not self.live_enabled:
            return {
                "submitted": False,
                "mode": "qmt_locked",
                "message": "QMT 实盘下单未启用。请先完成权限、客户端、环境变量配置，并再次确认开启。",
                "order": asdict(normalized),
                "qmt_symbol": qmt_symbol(normalized.symbol),
            }
        if not self.path or not self.account_id:
            raise RuntimeError("QMT_USER_PATH 或 QMT_ACCOUNT_ID 未配置")
        try:
            from xtquant import xtconstant
        except Exception as exc:
            raise RuntimeError(f"xtquant 不可用：{exc}") from exc

        trader, account = self._connect_trader()
        order_type = xtconstant.STOCK_BUY if normalized.side == "BUY" else xtconstant.STOCK_SELL
        price_type = xtconstant.FIX_PRICE if normalized.price_type == "LIMIT" else xtconstant.LATEST_PRICE
        order_id = trader.order_stock(
            account,
            qmt_symbol(normalized.symbol),
            order_type,
            normalized.quantity,
            price_type,
            normalized.price or 0,
            normalized.strategy,
            normalized.remark,
        )
        return {
            "submitted": True,
            "mode": "qmt_live",
            "order_id": order_id,
            "order": asdict(normalized),
            "qmt_symbol": qmt_symbol(normalized.symbol),
        }

    def _connect_trader(self) -> tuple[Any, Any]:
        try:
            from xtquant.xttrader import XtQuantTrader
            from xtquant.xttype import StockAccount
        except Exception as exc:
            raise RuntimeError(f"xtquant 交易模块不可用：{exc}") from exc
        trader = XtQuantTrader(self.path, int(time.time()))
        trader.start()
        connect_result = trader.connect()
        if connect_result != 0:
            raise RuntimeError(f"QMT 连接失败，返回码：{connect_result}")
        account = StockAccount(self.account_id, self.account_type)
        trader.subscribe(account)
        return trader, account

    @staticmethod
    def _xtquant_available() -> bool:
        try:
            import xtquant  # noqa: F401

            return True
        except Exception:
            return False

    @staticmethod
    def _xtdata_available() -> bool:
        try:
            from xtquant import xtdata  # noqa: F401

            return True
        except Exception:
            return False


def build_broker() -> BrokerAdapter:
    adapter = os.getenv("BROKER_ADAPTER", "manual").strip().lower()
    if adapter in {"qmt", "miniqmt", "xtquant"}:
        return QmtBroker()
    return ManualBroker()


def preview_order(order: BrokerOrder) -> dict[str, Any]:
    normalized = order.normalized()
    errors: list[str] = []
    warnings: list[str] = []
    if normalized.side not in {"BUY", "SELL"}:
        errors.append("side 必须是 BUY 或 SELL")
    if normalized.quantity <= 0:
        errors.append("quantity 必须大于 0")
    if normalized.quantity % 100 != 0:
        warnings.append("A股/ETF 常规委托建议按 100 股/份整数倍")
    if normalized.price_type == "LIMIT" and (normalized.price is None or normalized.price <= 0):
        errors.append("限价单必须提供大于 0 的 price")
    estimated_amount = round((normalized.price or 0) * normalized.quantity, 2)
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "order": asdict(normalized),
        "qmt_symbol": qmt_symbol(normalized.symbol),
        "estimated_amount": estimated_amount,
        "risk_notice": "实盘下单前必须人工确认价格、数量、方向和账户可用资金。",
    }


def normalize_symbol(value: str) -> str:
    symbol = "".join(ch for ch in str(value) if ch.isdigit())
    return symbol[-6:].zfill(6)


def qmt_symbol(symbol: str) -> str:
    exchange = "SH" if str(symbol).startswith(("5", "6", "9")) else "SZ"
    return f"{symbol}.{exchange}"


def normalize_tick(tick: dict[str, Any]) -> dict[str, Any]:
    bid_prices = pick_first(tick, ["bidPrice", "bid_price", "bidPrices"], [])
    ask_prices = pick_first(tick, ["askPrice", "ask_price", "askPrices"], [])
    bid_volumes = pick_first(tick, ["bidVol", "bidVolume", "bid_volumes"], [])
    ask_volumes = pick_first(tick, ["askVol", "askVolume", "ask_volumes"], [])
    return {
        "last_price": pick_first(tick, ["lastPrice", "last_price", "price", "last"]),
        "open": pick_first(tick, ["open", "openPrice"]),
        "high": pick_first(tick, ["high", "highPrice"]),
        "low": pick_first(tick, ["low", "lowPrice"]),
        "previous_close": pick_first(tick, ["lastClose", "preClose", "pre_close"]),
        "volume": pick_first(tick, ["volume", "vol"]),
        "amount": pick_first(tick, ["amount", "turnover"]),
        "time": pick_first(tick, ["time", "timetag", "datetime"]),
        "bid_price": list_like(bid_prices)[:5],
        "ask_price": list_like(ask_prices)[:5],
        "bid_volume": list_like(bid_volumes)[:5],
        "ask_volume": list_like(ask_volumes)[:5],
    }


def pick_first(row: dict[str, Any], keys: list[str], default: Any = None) -> Any:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def list_like(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    try:
        return list(value)
    except TypeError:
        return [value]


def safe_query(target: Any, method_name: str, *args: Any) -> Any:
    method = getattr(target, method_name, None)
    if not callable(method):
        return []
    return method(*args)


def ensure_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def object_to_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(key): safe_value(item) for key, item in value.items()}
    if hasattr(value, "__dict__"):
        return {str(key): safe_value(item) for key, item in vars(value).items() if not key.startswith("_")}
    result: dict[str, Any] = {}
    for name in dir(value):
        if name.startswith("_"):
            continue
        try:
            item = getattr(value, name)
        except Exception:
            continue
        if callable(item):
            continue
        result[name] = safe_value(item)
    return result


def safe_value(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [safe_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): safe_value(item) for key, item in value.items()}
    return str(value)
