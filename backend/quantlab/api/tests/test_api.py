from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from quantlab.adapter import Adapter
from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.api import create_app
from quantlab.config import Settings
from quantlab.db import Database
from quantlab.models import StockInfo

SYM = "600000.SH"
STOCKS = [
    StockInfo(SYM, "浦发银行", "SH", date(1999, 11, 10)),
    StockInfo("000001.SZ", "平安银行", "SZ", date(1991, 4, 3)),
    StockInfo("600001.SH", "邯郸钢铁", "SH", date(1998, 1, 22), date(2009, 12, 29), "D"),
    StockInfo("688001.SH", "新股", "SH"),
]
CLOCK = datetime(2024, 3, 1, 19, 0)
EX = pd.Timestamp("2024-01-08")  # 除权日:价格 10 -> 5,后复权因子 1 -> 2

DAILY_KEYS = ["symbol", "trade_date", "open", "high", "low", "close", "volume", "amount", "turnover"]
MINUTE_KEYS = ["symbol", "freq", "bar_time", "open", "high", "low", "close", "volume", "amount"]


def make_daily():
    days = pd.bdate_range("2024-01-02", "2024-01-12")
    close = [10.0 if d < EX else 5.0 for d in days]
    return pd.DataFrame(  # 没有 turnover 列,查询结果中为缺失值
        {"symbol": SYM, "trade_date": days, "open": close, "high": [c + 1 for c in close],
         "low": [c - 1 for c in close], "close": close, "volume": 100.0, "amount": 1000.0}
    )


def make_minute():
    times = ["2024-01-02 09:35", "2024-01-02 09:40", "2024-01-02 09:45",
             "2024-01-08 09:35", "2024-01-08 09:40", "2024-01-08 09:45"]
    close = [10.0] * 3 + [5.0] * 3
    return pd.DataFrame(
        {"symbol": SYM, "freq": 5, "bar_time": pd.to_datetime(times), "open": close,
         "high": [c + 1 for c in close], "low": [c - 1 for c in close], "close": close,
         "volume": 500.0, "amount": 5000.0}
    )


@pytest.fixture
def env():
    db = Database(":memory:")
    src = FakeSource(
        stocks=list(STOCKS),
        daily={SYM: make_daily()},
        minute={(SYM, 5): make_minute()},
        factors={SYM: pd.DataFrame({"symbol": SYM, "ex_date": [EX], "factor": [2.0]})},
    )
    adapter = Adapter(db, Settings(retries=0, request_interval=0, max_fetch_requests=1000), sources=src, now=lambda: CLOCK)
    app = create_app(adapter)
    yield TestClient(app), src, app
    adapter.close()
    db.close()


# ---- /stocks ----


def test_stocks_list_fields_order_and_filters(env):
    c, _, _ = env
    r = c.get("/stocks")
    assert r.status_code == 200
    body = r.json()
    assert [s["symbol"] for s in body] == ["000001.SZ", "600000.SH", "600001.SH", "688001.SH"]
    assert body[1] == {
        "symbol": "600000.SH", "name": "浦发银行", "exchange": "SH",
        "list_date": "1999-11-10", "delist_date": None, "status": "L",
    }
    assert body[2]["delist_date"] == "2009-12-29" and body[2]["status"] == "D"
    assert body[3]["list_date"] is None
    assert [s["symbol"] for s in c.get("/stocks", params={"exchange": "SH", "keyword": "浦发"}).json()] == [SYM]
    assert [s["symbol"] for s in c.get("/stocks", params={"status": "D"}).json()] == ["600001.SH"]
    assert [s["symbol"] for s in c.get("/stocks", params={"limit": 2, "offset": 1}).json()] == [SYM, "600001.SH"]
    assert c.get("/stocks", params={"keyword": "不存在"}).json() == []


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 1001}, {"offset": -1}, {"status": "X"}, {"exchange": "BJ"}, {"limit": "abc"}],
)
def test_stocks_bad_params_422(env, params):
    c, _, _ = env
    r = c.get("/stocks", params=params)
    assert r.status_code == 422 and "detail" in r.json()


def test_single_stock_any_spelling_and_errors(env):
    c, _, _ = env
    base = c.get("/stocks/600000").json()
    assert base["symbol"] == SYM
    for s in ("sh.600000", "600000.SH", "SH600000"):
        assert c.get(f"/stocks/{s}").json() == base
    r = c.get("/stocks/600519")
    assert r.status_code == 404 and isinstance(r.json()["detail"], str)
    assert c.get("/stocks/920000.BJ").status_code == 404
    r = c.get("/stocks/abc")
    assert r.status_code == 400 and isinstance(r.json()["detail"], str)


# ---- /bars/daily ----

RANGE = {"symbol": "600000", "start": "2024-01-01", "end": "2024-01-31", "fetch": "wait"}


def test_daily_bars_format_and_adjust(env):
    c, src, _ = env
    r = c.get("/bars/daily", params=RANGE)
    assert r.status_code == 200
    rows = r.json()["bars"]
    assert len(rows) == 9
    assert list(rows[0]) == DAILY_KEYS
    assert [x["trade_date"] for x in rows] == sorted(x["trade_date"] for x in rows)
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", x["trade_date"]) for x in rows)
    assert rows[0]["symbol"] == SYM and rows[0]["trade_date"] == "2024-01-02"
    assert rows[0]["volume"] == 100.0 and rows[0]["amount"] == 1000.0
    assert rows[0]["turnover"] is None  # 缺失值输出 null,不是 NaN
    assert "NaN" not in r.text
    closes = {a: [x["close"] for x in c.get("/bars/daily", params={**RANGE, "adjust": a}).json()["bars"]]
              for a in ("none", "hfq", "qfq")}
    assert closes["none"] == [10.0] * 4 + [5.0] * 5
    assert closes["hfq"] == [10.0] * 9
    assert closes["qfq"] == [5.0] * 9
    assert closes["qfq"][-1] == closes["none"][-1]
    assert len(src.calls_of("fetch_daily_bars")) == 1  # 其余请求都读数据库


def test_daily_bars_empty_results_are_200(env):
    c, _, _ = env
    for p in (
        {"symbol": "600000", "start": "2024-01-06", "end": "2024-01-07"},
        {"symbol": "600000", "start": "2024-02-01", "end": "2024-01-01"},
        {"symbol": "000001", "start": "2024-01-01", "end": "2024-01-31"},
    ):
        body = c.get("/bars/daily", params={**p, "fetch": "wait"}).json()
        assert body == {"bars": [], "missing": [], "tasks": []}


def test_daily_bars_default_range_and_error_codes(env):
    c, src, _ = env
    assert len(c.get("/bars/daily", params={"symbol": SYM, "fetch": "wait"}).json()["bars"]) == 9  # 默认从 2005-01-01(早于它的上市日被截到它)到最近已收盘交易日
    got = src.calls_of("fetch_daily_bars")  # 小段取数:首段从 2005-01-01 起,末段到最近已收盘交易日
    assert got[0][2] == date(2005, 1, 1) and got[-1][3] == date(2024, 3, 1)
    assert c.get("/bars/daily", params={**RANGE, "adjust": "xx"}).status_code == 400
    assert c.get("/bars/daily", params={**RANGE, "symbol": "abc"}).status_code == 400
    assert c.get("/bars/daily", params={**RANGE, "symbol": "600519"}).status_code == 404
    assert c.get("/bars/daily", params={"start": "2024-01-01"}).status_code == 422
    assert c.get("/bars/daily", params={**RANGE, "start": "2024/01/01"}).status_code == 422
    for r in (c.get("/bars/daily", params={**RANGE, "adjust": "xx"}), c.get("/bars/daily")):
        assert "detail" in r.json()


# ---- /bars/minute ----

MIN = {"symbol": "600000", "freq": 5, "start": "2024-01-01", "end": "2024-01-31", "fetch": "wait"}


def test_minute_bars_format_adjust_and_paging(env):
    c, src, _ = env
    r = c.get("/bars/minute", params=MIN)
    assert r.status_code == 200
    rows = r.json()["bars"]
    assert len(rows) == 6 and list(rows[0]) == MINUTE_KEYS
    assert rows[0]["bar_time"] == "2024-01-02 09:35:00" and rows[0]["freq"] == 5
    assert [x["bar_time"] for x in rows] == sorted(x["bar_time"] for x in rows)
    hfq = c.get("/bars/minute", params={**MIN, "adjust": "hfq"}).json()["bars"]
    assert [x["close"] for x in hfq] == [10.0] * 6
    p1 = c.get("/bars/minute", params={**MIN, "limit": 4}).json()["bars"]
    p2 = c.get("/bars/minute", params={**MIN, "limit": 4, "offset": 4}).json()["bars"]
    assert p1 + p2 == rows
    assert len(src.calls_of("fetch_minute_bars")) == 2  # 01-01~01-31 按每段最多 20 天分 2 次取


def test_range_too_large_returns_400():
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: make_daily()})
    adapter = Adapter(db, Settings(retries=0, request_interval=0), sources=src, now=lambda: CLOCK)
    c = TestClient(create_app(adapter))
    r = c.get("/bars/daily", params={"symbol": SYM, "start": "2005-01-01", "end": "2024-02-29", "fetch": "wait"})
    assert r.status_code == 400 and "请求范围过大" in r.json()["detail"]
    assert src.calls_of("fetch_daily_bars") == []
    db.close()


def test_minute_bars_bad_params(env):
    c, _, _ = env
    assert c.get("/bars/minute", params={**MIN, "freq": 1}).status_code == 400
    assert c.get("/bars/minute", params={**MIN, "adjust": "xx"}).status_code == 400
    assert c.get("/bars/minute", params={**MIN, "symbol": "abc"}).status_code == 400
    assert c.get("/bars/minute", params={**MIN, "symbol": "600519"}).status_code == 404
    for bad in ({"limit": 0}, {"limit": 20001}, {"offset": -1}, {"freq": "abc"}):
        assert c.get("/bars/minute", params={**MIN, **bad}).status_code == 422
    params = {k: v for k, v in MIN.items() if k != "freq"}
    assert c.get("/bars/minute", params=params).status_code == 422


# ---- 数据源故障 ----


def test_source_failure_is_502_then_recovers(env):
    c, src, _ = env
    src.fail_next["fetch_daily_bars"] = 1
    r = c.get("/bars/daily", params=RANGE)
    assert r.status_code == 502 and isinstance(r.json()["detail"], str)
    assert c.get("/bars/daily", params=RANGE).status_code == 200  # 故障的区间下次重试


def test_stock_list_failure_is_502():
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS))
    src.fail_next["list_stocks"] = 1
    adapter = Adapter(db, Settings(retries=0, request_interval=0, max_fetch_requests=1000), sources=src, now=lambda: CLOCK)
    c = TestClient(create_app(adapter))
    assert c.get("/stocks").status_code == 502
    assert len(c.get("/stocks").json()) == 4
    db.close()


# ---- 并发与只读 ----


def test_concurrent_requests_download_once():
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: make_daily()}, delay=0.1)
    adapter = Adapter(db, Settings(retries=0, request_interval=0, max_fetch_requests=1000), sources=src, now=lambda: CLOCK)
    app = create_app(adapter)

    def work(_):
        return len(TestClient(app).get("/bars/daily", params=RANGE).json()["bars"])

    with ThreadPoolExecutor(max_workers=8) as ex:
        assert list(ex.map(work, range(8))) == [9] * 8
    assert len(src.calls_of("fetch_daily_bars")) == 1
    db.close()


def test_only_read_routes(env):
    c, _, app = env
    assert c.post("/bars/daily", params=RANGE).status_code == 405
    assert c.delete("/stocks/600000").status_code == 405
    assert c.put("/stocks/600000").status_code == 405
    writes = {(m, r.path) for r in app.routes for m in getattr(r, "methods", set()) if m not in ("GET", "HEAD")}
    assert writes == {
        ("DELETE", "/sync/tasks/{task_id}"),
        ("POST", "/backfill/pause"),
        ("POST", "/backfill/resume"),
        ("POST", "/backfill/retry"),
    }  # 只有取消下载任务与补全控制几个写操作


# ---- 读写分离:fetch 参数与下载任务 ----


def _wait_done(c, tid, timeout=5):
    import time

    end = time.time() + timeout
    while time.time() < end:
        t = c.get(f"/sync/tasks/{tid}").json()
        if t["state"] not in ("queued", "running"):
            return t
        time.sleep(0.02)
    raise AssertionError("任务未结束")


BG = {"symbol": "600000", "start": "2024-01-01", "end": "2024-01-31"}


def test_fetch_none_never_touches_source_and_reports_missing(env):
    c, src, _ = env
    body = c.get("/bars/daily", params={**BG, "fetch": "none"}).json()
    assert body == {"bars": [], "missing": [{"start": "2024-01-01", "end": "2024-01-31"}], "tasks": []}
    assert src.calls_of("fetch_daily_bars") == [] and c.get("/sync/tasks").json() == []


def test_default_fetch_is_background_returns_task_and_data_arrives(env):
    c, src, _ = env
    first = c.get("/bars/daily", params=BG).json()
    assert first["missing"] == [{"start": "2024-01-01", "end": "2024-01-31"}]
    assert len(first["tasks"]) == 1
    task = first["tasks"][0]
    assert list(task) == ["id", "symbol", "dataset", "start", "end", "state", "done", "total", "error"]
    assert task["symbol"] == SYM and task["dataset"] == "daily" and task["total"] == 1
    assert _wait_done(c, task["id"])["state"] == "done"
    second = c.get("/bars/daily", params=BG).json()
    assert second["missing"] == [] and second["tasks"] == [] and len(second["bars"]) == 9


def test_minute_background_and_task_progress_fields(env):
    c, src, _ = env
    body = c.get("/bars/minute", params={**{k: v for k, v in MIN.items() if k != "fetch"}}).json()
    assert body["tasks"][0]["dataset"] == "minute_5" and body["tasks"][0]["total"] == 2
    done = _wait_done(c, body["tasks"][0]["id"])
    assert (done["state"], done["done"], done["total"]) == ("done", 2, 2)
    assert len(c.get("/bars/minute", params={**MIN, "fetch": "none"}).json()["bars"]) == 6


def test_failed_task_reports_error_and_can_retry(env):
    c, src, _ = env
    src.fail_next["fetch_daily_bars"] = 1
    tid = c.get("/bars/daily", params=BG).json()["tasks"][0]["id"]
    t = _wait_done(c, tid)
    assert t["state"] == "failed" and t["error"]
    again = c.get("/bars/daily", params=BG).json()
    assert again["tasks"] and again["tasks"][0]["id"] != tid
    assert _wait_done(c, again["tasks"][0]["id"])["state"] == "done"


def test_cancel_task_endpoint_and_404(env):
    c, src, _ = env
    src.delay = 0.3
    tid = c.get("/bars/daily", params=BG).json()["tasks"][0]["id"]
    assert c.delete(f"/sync/tasks/{tid}").status_code == 200
    assert _wait_done(c, tid)["state"] == "cancelled"
    assert c.get("/sync/tasks/999").status_code == 404
    assert c.delete("/sync/tasks/999").status_code == 404
    assert c.get("/bars/daily", params={**BG, "fetch": "x"}).status_code == 422
    assert [t["id"] for t in c.get("/sync/tasks").json()] == [tid]


# ---- /backfill/* ----


def _bf_app():
    from quantlab.api.tests.fake_backfill import FakeBackfill
    from quantlab.config import Settings
    from quantlab.db import Database

    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: make_daily()})
    adapter = Adapter(db, Settings(retries=0, request_interval=0), sources=src, now=lambda: CLOCK)
    bf = FakeBackfill()
    app = create_app(adapter, backfill=bf)
    return TestClient(app), bf, adapter, db


def test_backfill_status_datasets_sources(env):
    c, bf, _, _ = _bf_app()
    s = c.get("/backfill/status").json()
    assert s == {"state": "running", "total": 100, "done": 40, "running": 5,
                 "pending": 50, "failed": 5, "eta_seconds": 3600,
                 "retry_at": "2026-12-14 12:00:00"}
    ds = c.get("/backfill/datasets").json()
    assert [d["dataset"] for d in ds] == ["stock_list", "trade_calendar", "adj_factors", "daily", "daily_status"]
    assert ds[2] == {"dataset": "adj_factors", "label": "复权因子", "total": 5000, "done": 2000,
                     "running": 5, "pending": 2995, "failed": 0}
    src = c.get("/backfill/sources").json()
    assert src == {"baostock": {"cooldown_until": None, "requests_today": 120, "refusal_count": 0}}


def test_backfill_stocks_filters_and_paging(env):
    c, _, _, _ = _bf_app()
    r = c.get("/backfill/stocks").json()
    assert r["total"] == 4 and len(r["items"]) == 4
    assert r["items"][0] == {"symbol": "000001.SZ", "name": "平安银行", "exchange": "SZ", "board": "主板",
                             "list_status": "L", "status": "done", "done": 3, "total": 3, "daily_progress": 1.0}
    assert c.get("/backfill/stocks", params={"status": "failed"}).json()["items"][0]["symbol"] == "600000.SH"
    assert c.get("/backfill/stocks", params={"board": "科创板"}).json()["total"] == 1
    assert c.get("/backfill/stocks", params={"keyword": "油"}).json()["items"][0]["symbol"] == "600087.SH"
    page = c.get("/backfill/stocks", params={"limit": 2, "offset": 2}).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert c.get("/backfill/stocks", params={"status": "bogus"}).status_code == 422
    assert c.get("/backfill/stocks", params={"board": "主板", "limit": 0}).status_code == 422


def test_backfill_stock_detail_and_failures(env):
    c, _, _, _ = _bf_app()
    d = c.get("/backfill/stocks/600000.SH").json()
    assert d["symbol"] == "600000.SH" and d["status"] == "failed" and d["daily_progress"] == 0.5
    assert d["units"][1] == {"dataset": "daily", "state": "failed", "attempts": 1,
                             "error": "网络错误", "next_try_at": "2026-12-14 13:00:00"}
    assert c.get("/backfill/stocks/000999.SZ").status_code == 404
    f = c.get("/backfill/failures").json()
    assert f["total"] == 2 and f["items"][0]["key"] == "600000.SH"
    assert f["items"][0]["state"] == "failed" and f["items"][0]["attempts"] == 1
    assert c.get("/backfill/failures", params={"limit": 1, "offset": 1}).json()["total"] == 2
    assert c.get("/backfill/failures", params={"limit": 300}).status_code == 422


def test_backfill_pause_resume_retry(env):
    c, bf, _, _ = _bf_app()
    r = c.post("/backfill/pause").json()
    assert r["state"] == "running" and bf.pauses == 1
    r = c.post("/backfill/resume").json()
    assert bf.resumes == 1
    r = c.post("/backfill/retry").json()
    assert r == {"retried": 3} and bf.retry_calls == [(None, None)]
    assert c.post("/backfill/retry", params={"dataset": "daily", "key": "600000.SH"}).json() == {"retried": 3}
    assert bf.retry_calls[-1] == ("daily", "600000.SH")


def test_backfill_disabled_returns_404(env):
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS))
    adapter = Adapter(db, Settings(retries=0, request_interval=0), sources=src, now=lambda: CLOCK)
    app = create_app(adapter, backfill=None)
    c = TestClient(app)
    try:
        assert c.get("/backfill/status").status_code == 404
        assert c.get("/backfill/stocks").status_code == 404
        assert c.post("/backfill/pause").status_code == 404
        assert c.get("/bars/daily", params={
            "symbol": SYM, "start": "2024-01-01", "end": "2024-01-31"
        }).status_code == 200  # 其它接口不受影响
    finally:
        adapter.close()
        db.close()


def test_sync_consumption_endpoints_empty_without_sync(env):
    c, _, _ = env
    assert c.get("/sync/queue").json() == {
        "queued_user": 0, "queued_backfill": 0, "running": 0, "done_today": 0, "failed_today": 0,
    }
    assert c.get("/sync/consumers").json() == {}
    assert c.get("/sync/activity", params={"kind": "running"}).json() == {"total": 0, "items": []}
    assert c.get("/sync/activity", params={"kind": "bogus"}).status_code == 422
    view = c.get("/sync/view").json()
    assert view == {
        "queue": {
            "queued_user": 0, "queued_backfill": 0, "running": 0, "done_today": 0, "failed_today": 0,
        },
        "workers": {},
        "queued": [],
        "queued_total": 0,
        "running": [],
        "recent": [],
        "failed": [],
    }


def test_sync_consumption_endpoints_with_sync(env):
    from quantlab.db import UNKNOWN_SOURCE
    from quantlab.datasource import DataSources
    from quantlab.sync import SyncService

    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: make_daily()})
    settings = Settings(retries=0, request_interval=0, max_fetch_requests=1000)
    sources = DataSources(settings, plugins=[src], now=lambda: CLOCK, state=db)
    sync = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
    adapter = Adapter(db, settings, sources=sources, sync=sync, now=lambda: CLOCK)
    c = TestClient(create_app(adapter, sync=sync))
    try:
        q = c.get("/sync/queue").json()
        assert set(q) == {"queued_user", "queued_backfill", "running", "done_today", "failed_today"}
        cons = c.get("/sync/consumers").json()
        assert src.name in cons
        assert set(cons[src.name]) == {
            "state", "cooldown_until", "requests_today", "budget_remaining", "claimable", "current",
        }
        r = c.get("/bars/daily", params={
            "symbol": SYM, "start": "2024-01-02", "end": "2024-01-31", "fetch": "wait",
        })
        assert r.status_code == 200
        recent = c.get("/sync/activity", params={"kind": "recent"}).json()
        assert recent["total"] >= 1
        item = recent["items"][0]
        assert set(item) >= {
            "id", "source", "priority", "dataset", "symbol", "start", "end",
            "state", "error", "elapsed_seconds", "at",
        }
        assert item["state"] == "done"
        assert c.get("/sync/queue").json()["done_today"] >= 1
        view = c.get("/sync/view").json()
        assert set(view) == {
            "queue", "workers", "queued", "queued_total", "running", "recent", "failed",
        }
        assert src.name in view["workers"]
        assert view["queued_total"] == 0 and view["queued"] == []
        assert any(i["id"] == item["id"] and i["state"] == "done" for i in view["recent"])
    finally:
        adapter.close()
        sync.close()
        sources.close()
        db.close()
