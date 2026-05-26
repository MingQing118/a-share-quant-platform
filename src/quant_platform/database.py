from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .config import DATA_DIR, DB_PATH


def utc_now() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat() + "Z"


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(
            """
            create table if not exists settings (
                key text primary key,
                value text not null,
                updated_at text not null
            );

            create table if not exists signals (
                id integer primary key autoincrement,
                created_at text not null,
                symbol text not null,
                name text not null,
                asset_type text not null,
                action text not null,
                score real not null,
                price real,
                reason text,
                payload_json text not null
            );

            create table if not exists backtest_runs (
                id integer primary key autoincrement,
                created_at text not null,
                name text not null,
                start_date text not null,
                end_date text not null,
                initial_cash real not null,
                final_equity real not null,
                total_return real not null,
                annual_return real not null,
                max_drawdown real not null,
                sharpe real not null,
                win_rate real not null,
                payload_json text not null
            );

            create table if not exists trades (
                id integer primary key autoincrement,
                run_id integer,
                trade_date text not null,
                symbol text not null,
                name text not null,
                side text not null,
                price real not null,
                shares integer not null,
                amount real not null,
                fee real not null,
                tax real not null,
                reason text,
                foreign key(run_id) references backtest_runs(id)
            );

            create table if not exists portfolio_positions (
                id integer primary key autoincrement,
                symbol text not null unique,
                name text not null,
                asset_type text not null,
                shares integer not null,
                avg_price real not null,
                updated_at text not null
            );
            """
        )


@contextmanager
def connect(path: Path = DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_setting(key: str, default: Any = None) -> Any:
    with connect() as conn:
        row = conn.execute("select value from settings where key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return row["value"]


def set_setting(key: str, value: Any) -> None:
    payload = json.dumps(value, ensure_ascii=False)
    with connect() as conn:
        conn.execute(
            """
            insert into settings(key, value, updated_at)
            values (?, ?, ?)
            on conflict(key) do update set value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, payload, utc_now()),
        )


def save_signals(signals: Iterable[dict[str, Any]]) -> None:
    created_at = utc_now()
    with connect() as conn:
        for signal in signals:
            conn.execute(
                """
                insert into signals(
                    created_at, symbol, name, asset_type, action, score, price, reason, payload_json
                )
                values (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    signal["symbol"],
                    signal.get("name", ""),
                    signal.get("asset_type", ""),
                    signal.get("action", ""),
                    float(signal.get("score", 0)),
                    nullable_float(signal.get("price")),
                    signal.get("reason", ""),
                    json.dumps(signal, ensure_ascii=False),
                ),
            )


def latest_signals(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            select payload_json
            from signals
            where created_at = (select max(created_at) from signals)
            order by score desc
            limit ?
            """,
            (limit,),
        ).fetchall()
    return [json.loads(row["payload_json"]) for row in rows]


def save_backtest(result: dict[str, Any]) -> int:
    with connect() as conn:
        cursor = conn.execute(
            """
            insert into backtest_runs(
                created_at, name, start_date, end_date, initial_cash, final_equity,
                total_return, annual_return, max_drawdown, sharpe, win_rate, payload_json
            )
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now(),
                result.get("name", "multi_factor_v1"),
                result.get("start_date", ""),
                result.get("end_date", ""),
                float(result.get("initial_cash", 0)),
                float(result.get("final_equity", 0)),
                float(result.get("total_return", 0)),
                float(result.get("annual_return", 0)),
                float(result.get("max_drawdown", 0)),
                float(result.get("sharpe", 0)),
                float(result.get("win_rate", 0)),
                json.dumps(result, ensure_ascii=False),
            ),
        )
        run_id = int(cursor.lastrowid)
        for trade in result.get("trades", []):
            conn.execute(
                """
                insert into trades(
                    run_id, trade_date, symbol, name, side, price, shares, amount, fee, tax, reason
                )
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    trade.get("date", ""),
                    trade.get("symbol", ""),
                    trade.get("name", ""),
                    trade.get("side", ""),
                    float(trade.get("price", 0)),
                    int(trade.get("shares", 0)),
                    float(trade.get("amount", 0)),
                    float(trade.get("fee", 0)),
                    float(trade.get("tax", 0)),
                    trade.get("reason", ""),
                ),
            )
    return run_id


def latest_backtest() -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "select payload_json from backtest_runs order by id desc limit 1"
        ).fetchone()
    if not row:
        return None
    return json.loads(row["payload_json"])


def list_backtests(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            select id, created_at, name, start_date, end_date, initial_cash, final_equity,
                   total_return, annual_return, max_drawdown, sharpe, win_rate
            from backtest_runs
            order by id desc
            limit ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def nullable_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None

