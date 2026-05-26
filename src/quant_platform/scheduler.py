from __future__ import annotations

from datetime import datetime
from typing import Callable

from apscheduler.schedulers.background import BackgroundScheduler


def build_scheduler(
    update_data: Callable[[], None],
    run_signals: Callable[[], None],
) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    scheduler.add_job(
        update_data,
        trigger="cron",
        day_of_week="mon-fri",
        hour=8,
        minute=30,
        id="pre_market_data_update",
        replace_existing=True,
        misfire_grace_time=60 * 20,
    )
    scheduler.add_job(
        run_signals,
        trigger="cron",
        day_of_week="mon-fri",
        hour=9,
        minute=15,
        id="pre_market_signal_scan",
        replace_existing=True,
        misfire_grace_time=60 * 20,
    )
    scheduler.add_job(
        update_data,
        trigger="cron",
        day_of_week="mon-fri",
        hour=15,
        minute=25,
        id="post_market_data_update",
        replace_existing=True,
        misfire_grace_time=60 * 30,
    )
    scheduler.add_job(
        run_signals,
        trigger="cron",
        day_of_week="mon-fri",
        hour=15,
        minute=35,
        id="post_market_signal_scan",
        replace_existing=True,
        misfire_grace_time=60 * 30,
    )
    return scheduler


def scheduler_status(scheduler: BackgroundScheduler | None) -> dict:
    if scheduler is None:
        return {"running": False, "jobs": []}
    jobs = []
    for job in scheduler.get_jobs():
        jobs.append(
            {
                "id": job.id,
                "name": job.name,
                "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
            }
        )
    return {
        "running": scheduler.running,
        "server_time": datetime.now().isoformat(timespec="seconds"),
        "jobs": jobs,
    }

