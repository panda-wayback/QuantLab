from __future__ import annotations

import time
from datetime import date

import pandas as pd
import pytest

from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.config import Settings
from quantlab.datasource import Capability, DataSources, SourceError
from quantlab.db import UNKNOWN_SOURCE, Database
from quantlab.models import StockInfo
from quantlab.sync import RangeTooLargeError, SyncService, TaskCancelledError
from quantlab.sync.tests.test_sync import CLOCK, daily_df

SYM = "600000.SH"
S1, S2 = "000001.SZ", "000002.SZ"


def caps(bulk=100):
    return [
        Capability("stock_list"),
        Capability("trade_calendar"),
        Capability("daily_bars", max_bars=261, bulk_bars=bulk),
        Capability("daily_status", max_bars=261, bulk_bars=bulk),
        Capability("minute_bars", freqs=(5,), max_bars=960),
        Capability("adj_factors"),
    ]


def make(src, max_requests=1000, bulk=100):
    src.capabilities = caps(bulk)
    db = Database(":memory:")
    settings = Settings(
        retries=0, request_interval=0, max_fetch_requests=max_requests, backfill_extra_interval=0
    )
    sources = DataSources(settings, plugins=[src], now=lambda: CLOCK, state=db)
    svc = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
    svc._sources_for_test = sources
    return svc, db


def status_df(symbol=SYM):
    days = pd.bdate_range("2024-01-02", "2024-02-29")
    return pd.DataFrame(
        {"symbol": symbol, "trade_date": days, "is_st": False, "trade_status": True,
         "pe_ttm": 5.0, "pb_mrq": 1.0, "ps_ttm": 2.0, "pcf_ttm": 3.0}
    )


@pytest.fixture
def src():
    return FakeSource(
        stocks=[StockInfo(SYM, "浦发银行", "SH")],
        daily={SYM: daily_df()},
        status={SYM: status_df()},
        calendar=pd.DataFrame({"trade_date": ["2024-01-01", "2024-01-02"], "is_trading": [False, True]}),
    )


@pytest.fixture
def env(src):
    svc, db = make(src)
    yield svc, db, src
    svc.close()
    db.close()


def starts(src, symbol=None):
    return [c[2] for c in src.calls_of("fetch_daily_bars") if symbol is None or c[1] == symbol]


def wait_until(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_priority_user_before_backfill_and_pause(env):
    svc, db, src = env
    svc.set_backfill_paused(True)
    b1 = svc.submit(S1, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    b2 = svc.submit(S2, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    u = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    assert (b1.priority, u.priority) == ("backfill", "user")
    svc.wait(u.id, timeout=5)
    assert [c[1] for c in src.calls_of("fetch_daily_bars")] == [SYM]  # 暂停时补全没开始
    assert svc.get(b1.id).state == "queued"
    svc.set_backfill_paused(False)
    svc.wait(b1.id, timeout=5)
    svc.wait(b2.id, timeout=5)
    assert [c[1] for c in src.calls_of("fetch_daily_bars")] == [SYM, S1, S2]  # 补全按提交先后


def test_backfill_ranges_newest_first_with_bulk_chunks_and_low_priority(src):
    svc, db = make(src, max_requests=1)  # 补全不受 max_fetch_requests 限制
    seen = []
    orig = svc._sources_for_test.fetch

    def spy(dataset, **kw):
        seen.append((dataset, kw.get("low_priority")))
        return orig(dataset, **kw)

    svc._sources_for_test.fetch = spy
    try:
        t = svc.submit(SYM, "daily", date(2023, 1, 1), date(2024, 2, 29), priority="backfill")
        assert t.total == 4  # 425 天按大段 140 天
        svc.wait(t.id, timeout=5)
        ss = starts(src)
        assert ss == sorted(ss, reverse=True) and len(ss) == 4  # 从最近到最早
        assert [c[3] for c in src.calls_of("fetch_daily_bars")][0] == date(2024, 2, 29)
        assert all(low is True for ds, low in seen if ds == "daily_bars")
    finally:
        svc.close()
        db.close()


def test_user_range_still_limited_and_ascending(src):
    svc, db = make(src, max_requests=1)
    try:
        with pytest.raises(RangeTooLargeError):
            svc.submit(SYM, "daily", date(2020, 1, 1), date(2023, 12, 31))  # 4 年 > 365 天/段 × 1
        assert src.calls == []
    finally:
        svc.close()
        db.close()


def test_backfill_yields_to_user_task_between_chunks(src):
    src.delay = 0.1
    svc, db = make(src)
    try:
        b = svc.submit(SYM, "daily", date(2023, 1, 1), date(2024, 2, 29), priority="backfill")
        assert wait_until(lambda: len(src.calls_of("fetch_daily_bars")) >= 1)
        u = svc.submit(S1, "daily", date(2024, 1, 1), date(2024, 1, 31))
        svc.wait(u.id, timeout=5)
        svc.wait(b.id, timeout=10)
        order = [c[1] for c in src.calls_of("fetch_daily_bars")]
        i = order.index(S1)
        assert 0 < i < len(order) - 1  # 在补全的两小段之间
        ss = starts(src, SYM)
        assert len(ss) == 4 and len(set(ss)) == 4  # 已取的小段不重复
        assert ss == sorted(ss, reverse=True)
        assert svc.get(b.id).done == 4 == svc.get(b.id).total
    finally:
        svc.close()
        db.close()


def test_user_subset_upgrades_covering_backfill_task(src):
    """用户查看落在补全覆盖范围内 → 升为 user 并复用,不另开干等任务。"""
    svc, db = make(src)
    try:
        b = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 2, 29), priority="backfill")
        u = svc.submit(SYM, "daily", date(2024, 1, 10), date(2024, 1, 20))
        assert u.id == b.id and u.priority == "user"
        svc.wait(u.id, timeout=5)
        assert svc.get(b.id).state == "done"
    finally:
        svc.close()
        db.close()


def test_user_task_cuts_in_before_next_large_backfill_chunk(src):
    """补全大段进行中提交用户任务 → 当前段后立刻做用户股票。"""
    src.delay = 0.05
    # bulk 很大,但会被 500 天上限拆开,好插入
    svc, db = make(src, bulk=10000)
    try:
        b = svc.submit(SYM, "daily", date(2020, 1, 1), date(2024, 2, 29), priority="backfill")
        assert wait_until(lambda: len(src.calls_of("fetch_daily_bars")) >= 1)
        u = svc.submit(S1, "daily", date(2024, 1, 1), date(2024, 1, 31))
        svc.wait(u.id, timeout=10)
        order = [c[1] for c in src.calls_of("fetch_daily_bars")]
        # 先至少有一段补全,紧接着用户股票,而不是把补全整段跑完
        assert order[0] == SYM and order.index(S1) == 1
        svc.wait(b.id, timeout=30)
    finally:
        svc.close()
        db.close()


def test_pause_returns_running_backfill_to_queue_and_resume_continues(src):
    src.delay = 0.1
    svc, db = make(src)
    try:
        b = svc.submit(SYM, "daily", date(2023, 1, 1), date(2024, 2, 29), priority="backfill")
        assert wait_until(lambda: len(src.calls_of("fetch_daily_bars")) >= 1)
        svc.set_backfill_paused(True)
        assert wait_until(lambda: svc.get(b.id).state == "queued")
        info = svc.get(b.id)
        assert 1 <= info.done < 4
        n = len(src.calls_of("fetch_daily_bars"))
        time.sleep(0.3)
        assert len(src.calls_of("fetch_daily_bars")) == n  # 暂停期间不再取
        u = svc.submit(S1, "daily", date(2024, 1, 1), date(2024, 1, 31))  # 用户任务照常
        assert svc.wait(u.id, timeout=5).state == "done"
        svc.set_backfill_paused(False)
        assert svc.wait(b.id, timeout=10).state == "done"
        assert len(starts(src, SYM)) == 4
    finally:
        svc.close()
        db.close()


def test_backfill_daily_does_not_refresh_factors_but_user_does(env):
    svc, db, src = env
    svc.wait(svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill").id, timeout=5)
    assert src.calls_of("fetch_adj_factors") == []
    svc.wait(svc.submit(SYM, "daily", date(2024, 2, 1), date(2024, 2, 29)).id, timeout=5)
    assert len(src.calls_of("fetch_adj_factors")) == 1


def test_daily_status_task_saves_and_marks_covered(env):
    svc, db, src = env
    t = svc.submit(SYM, "daily_status", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    assert svc.wait(t.id, timeout=5).state == "done"
    got = db.query_daily_status(SYM, date(2024, 1, 1), date(2024, 1, 31))
    assert len(got) == 22
    assert db.missing_ranges(SYM, "daily_status", date(2024, 1, 1), date(2024, 1, 31)) == []
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)) != []
    assert svc.submit(SYM, "daily_status", date(2024, 1, 1), date(2024, 1, 31)) is None
    assert src.calls_of("fetch_adj_factors") == []


def test_snapshot_tasks(env):
    svc, db, src = env
    t = svc.submit_snapshot("trade_calendar")
    assert (t.dataset, t.start, t.end, t.total, t.priority) == ("trade_calendar", None, None, 1, "backfill")
    assert svc.wait(t.id, timeout=5).state == "done"
    assert len(db.query_trade_calendar()) == 2 and db.snapshot_info("trade_calendar") is not None

    s = svc.submit_snapshot("stock_list")
    svc.wait(s.id, timeout=5)
    assert [x.symbol for x in db.list_stocks()] == [SYM]

    f = svc.submit_snapshot("adj_factors", SYM)
    assert f.symbol == SYM
    svc.wait(f.id, timeout=5)
    assert db.snapshot_info("adj_factors", SYM) is not None


def test_snapshot_duplicate_returns_same_task(src):
    src.delay = 0.1
    svc, db = make(src)
    try:
        a = svc.submit_snapshot("adj_factors", SYM)
        b = svc.submit_snapshot("adj_factors", SYM)
        assert a.id == b.id
        svc.wait(a.id, timeout=5)
        assert len(src.calls_of("fetch_adj_factors")) == 1
    finally:
        svc.close()
        db.close()


def test_snapshot_failure_and_retry_after(env):
    svc, db, src = env
    src.fail_next["fetch_adj_factors"] = 1
    t = svc.submit_snapshot("adj_factors", SYM)
    with pytest.raises(SourceError):
        svc.wait(t.id, timeout=5)
    info = svc.get(t.id)
    assert info.state == "failed" and info.error and info.retry_after is None

    src.refuse_next = 1  # 被拒绝 → 数据源冷却
    t2 = svc.submit_snapshot("adj_factors", SYM)
    with pytest.raises(SourceError):
        svc.wait(t2.id, timeout=5)
    assert svc.get(t2.id).retry_after is not None
    t3 = svc.submit_snapshot("adj_factors", SYM)  # 仍在冷却期:没有访问
    with pytest.raises(SourceError):
        svc.wait(t3.id, timeout=5)
    assert svc.get(t3.id).retry_after == svc.get(t2.id).retry_after


def test_backfill_upgraded_to_user_priority_when_user_submits_same_range(env):
    svc, db, src = env
    svc.set_backfill_paused(True)
    b = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    u = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    assert u.id == b.id and u.priority == "user"
    assert svc.wait(u.id, timeout=5).state == "done"  # 暂停中也执行
    assert len(src.calls_of("fetch_daily_bars")) == 1


def test_list_by_priority_and_retention_is_independent(env):
    svc, db, src = env
    u = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
    svc.wait(u.id, timeout=5)
    last = None
    for i in range(210):
        last = svc.submit_snapshot("adj_factors", f"{600000 + i}.SH")
    svc.wait(last.id, timeout=30)
    assert [t.id for t in svc.list("user")] == [u.id]
    assert len(svc.list("backfill")) <= 200
    assert svc.get(u.id) is not None
    assert len(svc.list()) == len(svc.list("user")) + len(svc.list("backfill"))


def test_source_status_matches_datasource(env):
    svc, db, src = env
    assert svc.source_status() == svc._sources_for_test.status()


def test_cancel_queued_backfill(env):
    svc, db, src = env
    svc.set_backfill_paused(True)
    b = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    assert svc.cancel(b.id).state == "cancelled"
    with pytest.raises(TaskCancelledError):
        svc.wait(b.id, timeout=1)
    assert src.calls == []


# ---- 按实际选中的源分段 ----


class TwoSource(FakeSource):
    """主源与备用源:主源能取大段,备用源只能取小段。"""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.name = "main"
        self.calls: list[tuple] = []

    def fetch(self, dataset, **p):
        return super().fetch(dataset, **p)


def make_two(primary_caps, backup_caps):
    """建一个有两个源的数据源集合:主源在前,备用源在后。"""
    db = Database(":memory:")
    settings = Settings(
        retries=0, request_interval=0, max_fetch_requests=1000, backfill_extra_interval=0
    )
    main = FakeSource(stocks=[StockInfo(SYM, "浦发银行", "SH")], daily={SYM: daily_df()})
    main.name = "main"
    main.capabilities = primary_caps
    backup = FakeSource(stocks=[StockInfo(SYM, "浦发银行", "SH")], daily={SYM: daily_df()})
    backup.name = "backup"
    backup.capabilities = backup_caps
    sources = DataSources(
        settings,
        plugins=[main, backup],
        now=lambda: CLOCK,
        state=db,
    )
    svc = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
    svc._sources_for_test = sources
    return svc, db, main, backup


def test_backfill_uses_primary_source_bulk_span_not_minimum_over_sources():
    """补全按实际选中的源分段:主源声明大段就用大段,不被备用源的小段拖累。"""
    svc, db, main, backup = make_two(
        [Capability("daily_bars", max_bars=261, bulk_bars=10000)],
        [Capability("daily_bars", max_bars=261)],
    )
    try:
        t = svc.submit(SYM, "daily", date(2023, 1, 1), date(2024, 2, 29), priority="backfill")
        assert t.total == 1  # 主源大段 → 14000 天,整个区间一段
        svc.wait(t.id, timeout=5)
        assert len(main.calls_of("fetch_daily_bars")) == 1
        assert backup.calls == []
    finally:
        svc.close()
        db.close()


def test_failed_source_is_excluded_and_chunks_recomputed_for_backup():
    """主源取不了时排除它,按备用源的能力重新切分。"""
    svc, db, main, backup = make_two(
        [Capability("daily_bars", max_bars=261, bulk_bars=10000)],
        [Capability("daily_bars", max_bars=261)],
    )
    main.fail_next["fetch_daily_bars"] = 99  # 主源一直失败
    try:
        t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 2, 29), priority="backfill")
        assert svc.wait(t.id, timeout=5).state == "done"
        assert main.calls_of("fetch_daily_bars")  # 主源被访问过
        assert backup.calls_of("fetch_daily_bars")  # 换了备用源
        # 备用源声明 261 条 → 365 天,区间不到一年,一段取完
        assert len(backup.calls_of("fetch_daily_bars")) == 1
    finally:
        svc.close()
        db.close()


# ---- 每个数据源一个消费者:空闲时领自己能做的任务,失败放回队列 ----


def test_two_sources_consume_tasks_in_parallel():
    """两个源各自一个消费者:两个日 K 任务同时被两个源领走并行执行。"""
    svc, db, main, backup = make_two(
        [Capability("daily_bars", max_bars=261)],
        [Capability("daily_bars", max_bars=261)],
    )
    main.delay = backup.delay = 0.2
    try:
        a = svc.submit("600000.SH", "daily", date(2024, 1, 1), date(2024, 1, 31))
        b = svc.submit("600001.SH", "daily", date(2024, 1, 1), date(2024, 1, 31))
        svc.wait(a.id, timeout=5)
        svc.wait(b.id, timeout=5)
        assert len(main.calls_of("fetch_daily_bars")) == 1
        assert len(backup.calls_of("fetch_daily_bars")) == 1
        # 两次请求的时间区间有重叠(不是前后串行)
        (m0, m1) = (main.call_times[0], main.call_times[0] + 0.2)
        (b0, b1) = (backup.call_times[0], backup.call_times[0] + 0.2)
        assert m0 < b1 and b0 < m1
    finally:
        svc.close()
        db.close()


def test_same_source_tasks_stay_serial():
    """同一个源只有一个消费者:两个只能由它做的任务仍然串行。"""
    svc, db, main, backup = make_two(
        [Capability("minute_bars", freqs=(5,), max_bars=960), Capability("adj_factors")],
        [Capability("daily_bars", max_bars=261)],
    )
    main.delay = 0.15
    try:
        a = svc.submit("600000.SH", "minute_5", date(2024, 1, 1), date(2024, 1, 15), freq=5)
        b = svc.submit("600001.SH", "minute_5", date(2024, 1, 1), date(2024, 1, 15), freq=5)
        svc.wait(a.id, timeout=5)
        svc.wait(b.id, timeout=5)
        times = [t for c, t in zip(main.calls, main.call_times) if c[0] == "fetch_minute_bars"]
        assert len(times) == 2
        # 同一个源同一时刻只有一个请求在途:相邻两次分钟 K 取数至少隔一个 delay
        assert times[1] - times[0] >= 0.13
    finally:
        svc.close()
        db.close()


def test_backup_can_pick_up_task_after_primary_fails_without_touching_primary_again():
    """主源取数失败后任务放回队列,备用源领走;主源不会再被同一任务重复访问。"""
    svc, db, main, backup = make_two(
        [Capability("daily_bars", max_bars=261)],
        [Capability("daily_bars", max_bars=261)],
    )
    main.name = "main"
    backup.name = "backup"
    main.fail_next["fetch_daily_bars"] = 99
    try:
        t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        assert svc.wait(t.id, timeout=5).state == "done"
        assert len(main.calls_of("fetch_daily_bars")) == 1
        assert len(backup.calls_of("fetch_daily_bars")) == 1
    finally:
        svc.close()
        db.close()



def test_queue_summary_and_consumers_and_activity(env):
    svc, db, src = env
    assert svc.queue_summary() == {
        "queued_user": 0, "queued_backfill": 0, "running": 0, "done_today": 0, "failed_today": 0,
    }
    cons = svc.consumers()
    assert list(cons) == [src.name]
    assert cons[src.name]["state"] == "normal"
    assert cons[src.name]["current"] is None
    assert cons[src.name]["claimable"] == 0

    t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="user")
    assert svc.wait(t.id, timeout=5).state == "done"
    q = svc.queue_summary()
    assert q["done_today"] == 1 and q["failed_today"] == 0 and q["running"] == 0
    recent = svc.activity("recent", limit=10)
    assert recent and recent[0]["id"] == t.id and recent[0]["source"] == src.name
    assert recent[0]["priority"] == "user" and recent[0]["state"] == "done"
    assert svc.activity("failed") == []
    with pytest.raises(ValueError):
        svc.activity("bogus")
    snap = svc.view()
    assert set(snap) >= {
        "queue", "workers", "queued", "queued_total", "running", "recent", "failed",
    }
    assert snap["queue"]["done_today"] == 1
    assert src.name in snap["workers"]
    assert snap["queued"] == [] and snap["queued_total"] == 0
    assert snap["running"] == []
    assert snap["recent"] and snap["recent"][0]["id"] == t.id
    assert snap["failed"] == []


def test_view_queued_items_while_paused(env):
    """暂停补全时排队任务出现在 view.queued,source 为 None。"""
    svc, db, src = env
    svc.set_backfill_paused(True)
    t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
    time.sleep(0.05)
    snap = svc.view()
    assert snap["queued_total"] >= 1
    assert any(i["id"] == t.id and i["source"] is None and i["state"] == "queued" for i in snap["queued"])
    assert snap["running"] == []
    svc.set_backfill_paused(False)
    assert svc.wait(t.id, timeout=5).state == "done"
    snap2 = svc.view()
    assert snap2["queued_total"] == 0
    assert any(i["id"] == t.id and i["state"] == "done" for i in snap2["recent"])


def test_activity_failed_records_source_exclusion():
    svc, db, main, backup = make_two(
        [Capability("daily_bars", max_bars=261)],
        [Capability("daily_bars", max_bars=261)],
    )
    main.name = "main"
    backup.name = "backup"
    main.fail_next["fetch_daily_bars"] = 99
    try:
        t = svc.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31))
        assert svc.wait(t.id, timeout=5).state == "done"
        fails = svc.activity("failed")
        assert any(f["source"] == "main" and f["id"] == t.id for f in fails)
        assert svc.queue_summary()["done_today"] == 1
        assert svc.queue_summary()["failed_today"] == 0  # 最终成功不算 failed_today
    finally:
        svc.close()
        db.close()
