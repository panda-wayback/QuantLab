from __future__ import annotations

import time
from datetime import date, datetime

import pandas as pd
import pytest

from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.config import Settings
from quantlab.datasource import DataSources
from quantlab.db import UNKNOWN_SOURCE, Database
from quantlab.models import StockInfo
from quantlab.sync import RangeTooLargeError, SourceError, SyncService, TaskCancelledError

SYM = "600000.SH"
CLOCK = datetime(2024, 3, 1, 19, 0)


def daily_df(start="2024-01-02", end="2024-02-29"):
    days = pd.bdate_range(start, end)
    return pd.DataFrame(
        {"symbol": SYM, "trade_date": days, "open": 10.0, "high": 11.0, "low": 9.0,
         "close": 10.0, "volume": 1000.0, "amount": 10000.0, "turnover": 1.0}
    )


def minute_df():
    rows = []
    for day in pd.bdate_range("2024-01-02", "2024-02-29"):
        for t in ("09:35", "09:40"):
            rows.append(dict(symbol=SYM, freq=5, bar_time=pd.Timestamp(f"{day.date()} {t}"),
                             open=10.0, high=11.0, low=9.0, close=10.0, volume=1.0, amount=1.0))
    return pd.DataFrame(rows)


def make(src, max_requests=1000):
    db = Database(":memory:")
    settings = Settings(retries=0, request_interval=0, max_fetch_requests=max_requests)
    sources = DataSources(settings, plugins=[src], now=lambda: CLOCK, state=db)
    svc = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
    return svc, db


@pytest.fixture
def src():
    return FakeSource(stocks=[StockInfo(SYM, "浦发银行", "SH")], daily={SYM: daily_df()},
                      minute={(SYM, 5): minute_df()})


@pytest.fixture
def env(src):
    svc, db = make(src)
    yield svc, db, src
    svc.close()
    db.close()


def test_submit_downloads_in_background_and_data_becomes_readable(env):
    svc, db, src = env
    task = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    assert task is not None and task.state in ("queued", "running") and task.total == 1
    done = svc.wait(task.id, timeout=5)
    assert (done.state, done.done, done.total, done.error) == ("done", 1, 1, None)
    assert len(db.query_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))) == 22
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)) == []
    assert svc.get(task.id).state == "done"
    assert [t.id for t in svc.list()] == [task.id]


def test_submit_without_gap_returns_none_and_does_not_fetch(env):
    svc, db, src = env
    svc.wait(svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)).id, timeout=5)
    n = len(src.calls)
    assert svc.submit(SYM, "daily", date(2024, 1, 5), date(2024, 1, 20)) is None
    assert len(src.calls) == n


def test_only_missing_parts_are_downloaded(env):
    svc, db, src = env
    svc.wait(svc.submit(SYM, "daily", date(2024, 1, 10), date(2024, 1, 20)).id, timeout=5)
    svc.wait(svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)).id, timeout=5)
    got = [(c[2], c[3]) for c in src.calls_of("fetch_daily_bars")]
    assert got == [(date(2024, 1, 10), date(2024, 1, 20)),
                   (date(2024, 1, 1), date(2024, 1, 9)),
                   (date(2024, 1, 21), date(2024, 1, 31))]


def test_minute_task_runs_in_chunks_with_progress_and_visible_per_chunk(src):
    src.delay = 0.05
    svc, db = make(src)
    try:
        task = svc.submit(SYM, "minute_5", date(2024, 1, 1), date(2024, 2, 29), freq=5)
        assert task.total == 3  # 60 天按每段 20 天
        seen_partial = False
        deadline = time.time() + 5
        while time.time() < deadline:
            info = svc.get(task.id)
            if 0 < info.done < info.total:
                seen_partial = True
                # 已完成的小段已经可读
                assert db.missing_ranges(SYM, "minute_5", date(2024, 1, 1), date(2024, 1, 20)) == []
                break
            time.sleep(0.01)
        assert seen_partial
        assert svc.wait(task.id, timeout=5).done == 3
    finally:
        svc.close()
        db.close()


def test_duplicate_submit_reuses_active_task(src):
    src.delay = 0.1
    svc, db = make(src)
    try:
        a = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        b = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        assert a.id == b.id
        svc.wait(a.id, timeout=5)
        assert len(src.calls_of("fetch_daily_bars")) == 1
    finally:
        svc.close()
        db.close()


def test_overlapping_tasks_do_not_download_twice(src):
    src.delay = 0.05
    svc, db = make(src)
    try:
        a = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        b = svc.submit(SYM, "daily", date(2024, 1, 10), date(2024, 1, 20))
        svc.wait(a.id, timeout=5)
        svc.wait(b.id, timeout=5)
        assert len(src.calls_of("fetch_daily_bars")) == 1  # 后一个开始时缺口已补上
        assert svc.get(b.id).state == "done"
    finally:
        svc.close()
        db.close()


def test_range_too_large_raises_and_does_not_fetch(src):
    svc, db = make(src, max_requests=2)
    try:
        with pytest.raises(RangeTooLargeError):
            svc.submit(SYM, "minute_5", date(2024, 1, 1), date(2024, 2, 29), freq=5)  # 需要 3 次
        assert src.calls == []
        assert svc.list() == []
        assert svc.submit(SYM, "minute_5", date(2024, 1, 1), date(2024, 2, 9), freq=5) is not None  # 恰好 2 次
    finally:
        svc.close()
        db.close()


def test_failure_marks_task_failed_and_retry_succeeds(env):
    svc, db, src = env
    src.fail_next["fetch_daily_bars"] = 1
    t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    with pytest.raises(SourceError):
        svc.wait(t.id, timeout=5)
    info = svc.get(t.id)
    assert info.state == "failed" and info.error
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)) != []  # 不记为已获取
    t2 = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    assert t2.id != t.id
    assert svc.wait(t2.id, timeout=5).state == "done"


def test_cancel_queued_task_is_immediate(src):
    src.delay = 0.2
    svc, db = make(src)
    try:
        a = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        b = svc.submit(SYM, "daily", date(2024, 2, 1), date(2024, 2, 29))
        time.sleep(0.05)  # a 进行中,b 排队
        assert svc.get(b.id).state == "queued"
        assert svc.cancel(b.id).state == "cancelled"
        with pytest.raises(TaskCancelledError):
            svc.wait(b.id, timeout=1)
        svc.wait(a.id, timeout=5)
        assert [c[2] for c in src.calls_of("fetch_daily_bars")] == [date(2024, 1, 1)]
    finally:
        svc.close()
        db.close()


def test_cancel_running_task_stops_after_current_chunk_and_keeps_done_chunks(src):
    src.delay = 0.1
    svc, db = make(src)
    try:
        t = svc.submit(SYM, "minute_5", date(2024, 1, 1), date(2024, 2, 29), freq=5)
        deadline = time.time() + 5
        while svc.get(t.id).done < 1 and time.time() < deadline:
            time.sleep(0.01)
        svc.cancel(t.id)
        with pytest.raises(TaskCancelledError):
            svc.wait(t.id, timeout=5)
        info = svc.get(t.id)
        assert info.state == "cancelled" and 1 <= info.done < 3
        assert db.missing_ranges(SYM, "minute_5", date(2024, 1, 1), date(2024, 1, 20)) == []
    finally:
        svc.close()
        db.close()


def test_cancel_unknown_and_finished(env):
    svc, db, src = env
    assert svc.cancel(999) is None
    t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    svc.wait(t.id, timeout=5)
    assert svc.cancel(t.id).state == "done"  # 已结束的原样返回
    assert svc.get(999) is None


def test_latest_submitted_task_runs_first(src):
    src.delay = 0.15
    svc, db = make(src)
    try:
        a = svc.submit(SYM, "daily", date(2023, 1, 1), date(2023, 1, 31))
        time.sleep(0.05)
        b = svc.submit(SYM, "daily", date(2023, 3, 1), date(2023, 3, 31))
        c = svc.submit(SYM, "daily", date(2023, 5, 1), date(2023, 5, 31))
        for t in (a, b, c):
            svc.wait(t.id, timeout=10)
        starts = [x[2] for x in src.calls_of("fetch_daily_bars")]
        assert starts == [date(2023, 1, 1), date(2023, 5, 1), date(2023, 3, 1)]
    finally:
        svc.close()
        db.close()


def test_close_stops_worker_and_rejects_new_tasks(src):
    svc, db = make(src)
    svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    svc.close()
    with pytest.raises(RuntimeError):
        svc.submit(SYM, "daily", date(2024, 2, 1), date(2024, 2, 29))
    db.close()
