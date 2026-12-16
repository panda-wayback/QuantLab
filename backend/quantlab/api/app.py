from __future__ import annotations

import sys
import time
from dataclasses import asdict
from datetime import date
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from quantlab.adapter import (
    Adapter,
    RangeTooLargeError,
    SourceError,
    StockNotFoundError,
    TaskCancelledError,
    TaskInfo,
)
from quantlab.backfill import BackfillService, StockNotFoundError as BackfillStockNotFound
from quantlab.models import MINUTE_FREQS, InvalidFreqError, InvalidSymbolError, StockInfo

_ADJUSTS = ("none", "qfq", "hfq")
FetchMode = Literal["none", "background", "wait"]


def _stock_json(s: StockInfo) -> dict:
    d = asdict(s)
    for key in ("list_date", "delist_date"):
        d[key] = d[key].isoformat() if d[key] is not None else None
    return d


def _records(df: pd.DataFrame) -> list[dict]:
    out = df.astype(object).where(df.notna(), None)
    return out.to_dict("records")


def _daily_json(df: pd.DataFrame) -> list[dict]:
    df = df.copy()
    df["trade_date"] = df["trade_date"].dt.strftime("%Y-%m-%d")
    return _records(df)


def _minute_json(df: pd.DataFrame) -> list[dict]:
    df = df.copy()
    df["bar_time"] = df["bar_time"].dt.strftime("%Y-%m-%d %H:%M:%S")
    return _records(df)


def _task_json(t: TaskInfo) -> dict:
    return {
        "id": t.id,
        "symbol": t.symbol,
        "dataset": t.dataset,
        "start": t.start.isoformat(),
        "end": t.end.isoformat(),
        "state": t.state,
        "done": t.done,
        "total": t.total,
        "error": t.error,
    }


def _result_json(bars: list[dict], result) -> dict:
    return {
        "bars": bars,
        "missing": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in result.missing],
        "tasks": [_task_json(t) for t in result.tasks],
    }


def _check_adjust(adjust: str) -> None:
    if adjust not in _ADJUSTS:
        raise HTTPException(400, f"adjust 必须是 {list(_ADJUSTS)} 之一: {adjust!r}")


def _dt_json(v) -> str | None:
    return v.strftime("%Y-%m-%d %H:%M:%S") if v is not None else None


def _unit_json(u) -> dict:
    return {
        "dataset": u.dataset,
        "state": u.state,
        "attempts": u.attempts,
        "error": u.error,
        "next_try_at": _dt_json(u.next_try_at),
    }


def _failure_json(u) -> dict:
    return {
        "dataset": u.dataset,
        "key": u.key,
        "state": u.state,
        "attempts": u.attempts,
        "error": u.error,
        "next_try_at": _dt_json(u.next_try_at),
        "updated_at": _dt_json(u.updated_at),
    }


def _stock_row_json(r) -> dict:
    return {
        "symbol": r.symbol,
        "name": r.name,
        "exchange": r.exchange,
        "board": r.board,
        "list_status": r.list_status,
        "status": r.status,
        "done": r.done,
        "total": r.total,
        "daily_progress": r.daily_progress,
    }


def _dataset_json(d) -> dict:
    return {
        "dataset": d.dataset,
        "label": d.label,
        "total": d.total,
        "done": d.done,
        "running": d.running,
        "pending": d.pending,
        "failed": d.failed,
    }


def _activity_json(item: dict) -> dict:
    start, end = item.get("start"), item.get("end")
    return {
        "id": item.get("id"),
        "source": item.get("source"),
        "priority": item.get("priority"),
        "dataset": item.get("dataset"),
        "symbol": item.get("symbol"),
        "start": start.isoformat() if start is not None else None,
        "end": end.isoformat() if end is not None else None,
        "state": item.get("state"),
        "error": item.get("error"),
        "elapsed_seconds": item.get("elapsed_seconds"),
        "at": _dt_json(item.get("at")),
    }


def _consumer_json(info: dict) -> dict:
    current = info.get("current")
    return {
        "state": info["state"],
        "cooldown_until": _dt_json(info.get("cooldown_until")),
        "requests_today": info.get("requests_today", 0),
        "budget_remaining": info.get("budget_remaining"),
        "claimable": info.get("claimable", 0),
        "current": None if current is None else _activity_json(current),
    }


def create_app(adapter: Adapter, backfill: BackfillService | None = None, sync=None) -> FastAPI:
    app = FastAPI(title="QuantLab", description="A 股 K 线数据查询接口")

    def error_handler(status: int):
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=status, content={"detail": str(exc)})

        return handler

    def backfill_or_404():
        if backfill is None:
            raise HTTPException(404, "后台补全未启用")
        return backfill

    app.add_exception_handler(InvalidSymbolError, error_handler(400))
    app.add_exception_handler(InvalidFreqError, error_handler(400))
    app.add_exception_handler(RangeTooLargeError, error_handler(400))
    app.add_exception_handler(StockNotFoundError, error_handler(404))
    app.add_exception_handler(BackfillStockNotFound, error_handler(404))
    app.add_exception_handler(SourceError, error_handler(502))
    app.add_exception_handler(TaskCancelledError, error_handler(503))

    @app.middleware("http")
    async def timing(request: Request, call_next):
        t0 = time.perf_counter()
        response = await call_next(request)
        print(
            f"[timing] {request.url.path} total={1000*(time.perf_counter()-t0):.0f}ms",
            file=sys.stderr,
            flush=True,
        )
        return response

    @app.get("/stocks")
    def list_stocks(
        status: Literal["L", "D"] | None = None,
        exchange: Literal["SH", "SZ"] | None = None,
        keyword: str | None = None,
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
    ):
        stocks = adapter.get_stocks(status, exchange, keyword, limit, offset)
        return [_stock_json(s) for s in stocks]

    @app.get("/stocks/{symbol}")
    def get_stock(symbol: str):
        return _stock_json(adapter.get_stock(symbol))

    @app.get("/bars/daily")
    def daily_bars(
        symbol: str,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
        fetch: FetchMode = "background",
    ):
        _check_adjust(adjust)
        r = adapter.read_daily_bars(symbol, start, end, adjust, fetch)
        return _result_json(_daily_json(r.bars), r)

    @app.get("/bars/minute")
    def minute_bars(
        symbol: str,
        freq: int,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
        limit: int = Query(5000, ge=1, le=20000),
        offset: int = Query(0, ge=0),
        fetch: FetchMode = "background",
    ):
        if freq not in MINUTE_FREQS:
            raise HTTPException(400, f"freq 必须是 {list(MINUTE_FREQS)} 之一: {freq}")
        _check_adjust(adjust)
        r = adapter.read_minute_bars(symbol, freq, start, end, adjust, limit, offset, fetch)
        return _result_json(_minute_json(r.bars), r)

    @app.get("/sync/tasks")
    def list_tasks():
        return [_task_json(t) for t in adapter.list_tasks()]

    @app.get("/sync/queue")
    def sync_queue():
        if sync is None:
            return {
                "queued_user": 0,
                "queued_backfill": 0,
                "running": 0,
                "done_today": 0,
                "failed_today": 0,
            }
        return sync.queue_summary()

    @app.get("/sync/consumers")
    def sync_consumers():
        if sync is None:
            return {}
        return {name: _consumer_json(info) for name, info in sync.consumers().items()}

    @app.get("/sync/activity")
    def sync_activity(
        kind: Literal["running", "recent", "failed"] = Query(...),
        limit: int = Query(50, ge=1, le=200),
    ):
        if sync is None:
            return {"total": 0, "items": []}
        try:
            items = sync.activity(kind, limit)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        return {"total": len(items), "items": [_activity_json(i) for i in items]}

    @app.get("/sync/view")
    def sync_view(limit: int = Query(50, ge=1, le=200)):
        if sync is None:
            return {
                "queue": {
                    "queued_user": 0,
                    "queued_backfill": 0,
                    "running": 0,
                    "done_today": 0,
                    "failed_today": 0,
                },
                "workers": {},
                "queued": [],
                "queued_total": 0,
                "running": [],
                "recent": [],
                "failed": [],
            }
        snap = sync.view(limit)
        return {
            "queue": snap["queue"],
            "workers": {
                name: _consumer_json(info) for name, info in snap["workers"].items()
            },
            "queued": [_activity_json(i) for i in snap["queued"]],
            "queued_total": snap["queued_total"],
            "running": [_activity_json(i) for i in snap["running"]],
            "recent": [_activity_json(i) for i in snap["recent"]],
            "failed": [_activity_json(i) for i in snap["failed"]],
        }

    @app.get("/sync/tasks/{task_id}")
    def get_task(task_id: int):
        t = adapter.get_task(task_id)
        if t is None:
            raise HTTPException(404, f"下载任务不存在: {task_id}")
        return _task_json(t)

    @app.delete("/sync/tasks/{task_id}")
    def cancel_task(task_id: int):
        t = adapter.cancel_task(task_id)
        if t is None:
            raise HTTPException(404, f"下载任务不存在: {task_id}")
        return _task_json(t)

    # ---- 后台补全 ----

    @app.get("/backfill/status")
    def backfill_status():
        s = backfill_or_404().status()
        return {
            "state": s.state,
            "total": s.total,
            "done": s.done,
            "running": s.running,
            "pending": s.pending,
            "failed": s.failed,
            "eta_seconds": s.eta_seconds,
            "retry_at": _dt_json(s.retry_at),
        }

    @app.get("/backfill/datasets")
    def backfill_datasets():
        return [_dataset_json(d) for d in backfill_or_404().datasets()]

    @app.get("/backfill/stocks")
    def backfill_stocks(
        keyword: str | None = None,
        status: Literal["done", "running", "queued", "failed"] | None = None,
        board: Literal["主板", "创业板", "科创板", "北交所"] | None = None,
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        items, total = backfill_or_404().stocks(keyword, status, board, limit, offset)
        return {"total": total, "items": [_stock_row_json(r) for r in items]}

    @app.get("/backfill/stocks/{symbol}")
    def backfill_stock(symbol: str):
        d = backfill_or_404().stock_detail(symbol)
        return {
            "symbol": d.symbol,
            "name": d.name,
            "status": d.status,
            "daily_progress": d.daily_progress,
            "units": [_unit_json(u) for u in d.units],
        }

    @app.get("/backfill/failures")
    def backfill_failures(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ):
        items, total = backfill_or_404().failures(limit, offset)
        return {"total": total, "items": [_failure_json(u) for u in items]}

    @app.get("/backfill/sources")
    def backfill_sources():
        return backfill_or_404().sources()

    @app.post("/backfill/pause")
    def backfill_pause():
        s = backfill_or_404().pause()
        return {
            "state": s.state, "total": s.total, "done": s.done, "running": s.running,
            "pending": s.pending, "failed": s.failed, "eta_seconds": s.eta_seconds,
            "retry_at": _dt_json(s.retry_at),
        }

    @app.post("/backfill/resume")
    def backfill_resume():
        s = backfill_or_404().resume()
        return {
            "state": s.state, "total": s.total, "done": s.done, "running": s.running,
            "pending": s.pending, "failed": s.failed, "eta_seconds": s.eta_seconds,
            "retry_at": _dt_json(s.retry_at),
        }

    @app.post("/backfill/retry")
    def backfill_retry(
        dataset: str | None = None,
        key: str | None = None,
    ):
        n = backfill_or_404().retry(dataset, key)
        return {"retried": n}

    return app
