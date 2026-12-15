from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import pytest

from quantlab.backfill import BackfillService, StockNotFoundError
from quantlab.backfill.tests.fake_sync import FakeSync
from quantlab.config import Settings
from quantlab.db import Database
from quantlab.models import InvalidSymbolError, StockInfo

NOW = datetime(2026, 12, 14, 19, 0)  # 收盘后:最近已收盘交易日 2026-12-14


def stock(sym, name="x", status="L", list_date=date(2010, 1, 4)):
    return StockInfo(sym, name, sym[-2:], list_date, None, status)


STOCKS = [
    stock("600000.SH", "浦发银行"),
    stock("000001.SZ", "平安银行"),
    stock("688001.SH", "华兴源创", list_date=date(2019, 7, 22)),
    stock("600087.SH", "退市长油", "D"),
]


class Env:
    def __init__(self, db=None, **settings):
        self.db = db or Database(":memory:")
        self.clock = {"t": NOW}
        self.sync = FakeSync()
        self.settings = Settings(backfill_batch=2, **settings)
        self.svc = self.new_service()

    def new_service(self):
        svc = BackfillService(self.db, self.sync, self.settings, now=lambda: self.clock["t"])
        svc.poll_interval = 0.01
        return svc


@pytest.fixture
def env():
    e = Env()
    yield e
    e.svc.stop()
    e.db.close()


def wait_until(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def finish_all(env, timeout=5):
    """反复完成当前所有活动任务,直到没有。"""
    end = time.time() + timeout
    idle = 0
    while time.time() < end:
        act = env.sync.active()
        if act:
            idle = 0
            for t in act:
                env.sync.finish(t.id)
        else:
            idle += 1
            if idle > 15:
                return
        time.sleep(0.01)


def boot(env):
    """启动并完成 stock_list 与 trade_calendar,股票入库,等待各股票单元登记。"""
    env.svc.start()
    assert wait_until(lambda: len(env.sync.find("stock_list")) == 1)
    env.db.save_stocks(STOCKS, "fake")
    env.sync.finish(env.sync.find("stock_list")[0].id)
    assert wait_until(lambda: len(env.sync.find("trade_calendar")) == 1)
    env.sync.finish(env.sync.find("trade_calendar")[0].id)
    assert wait_until(lambda: env.db.unit_counts().get("daily", {}).get("pending", 0) == 4)


def test_construct_does_nothing_and_idle_status(env):
    assert env.sync.calls == []
    assert env.db.unit_counts() == {}
    assert env.svc.status().state == "idle"
    assert [d.total for d in env.svc.datasets()] == [0, 0, 0, 0, 0]


def test_start_submits_globals_first_then_registers_units_in_order(env):
    env.svc.start()
    assert wait_until(lambda: len(env.sync.find("stock_list")) == 1)
    assert env.sync.calls[0] == ("snapshot", "stock_list", "", "backfill")
    env.db.save_stocks(STOCKS, "fake")
    env.sync.finish(env.sync.find("stock_list")[0].id)
    assert wait_until(lambda: env.db.unit_counts().get("daily", {}).get("pending", 0) == 4)
    # 先在市后退市,各自按代码
    keys = [k for ds, k in env.db.units_next(["daily"], NOW, 10)]
    assert keys == ["000001.SZ", "600000.SH", "688001.SH", "600087.SH"]
    assert [d.dataset for d in env.svc.datasets()] == [
        "stock_list", "trade_calendar", "adj_factors", "daily", "daily_status"
    ]
    assert env.svc.datasets()[2].total == 4 and env.svc.datasets()[4].total == 4


def test_rolling_batch_limit_and_dataset_order(env):
    boot(env)
    assert wait_until(lambda: len(env.sync.active()) == 2)
    time.sleep(0.1)
    assert len(env.sync.active()) == 2  # backfill_batch=2
    first = env.sync.active()
    assert {t.dataset for t in first} == {"adj_factors"}
    assert [t.symbol for t in sorted(first, key=lambda t: t.id)] == ["000001.SZ", "600000.SH"]
    env.sync.finish(first[0].id)
    assert wait_until(lambda: len(env.sync.find("adj_factors")) == 3)  # 结束一个补一个
    assert len(env.sync.active()) == 2
    assert env.svc.status().running == 2


def test_all_tasks_are_backfill_priority_and_daily_range(env):
    boot(env)
    finish_all(env)
    calls = env.sync.submit_calls()
    assert calls and all(c[5] == "backfill" for c in calls)
    assert all(c[0] != "submit" or c[5] == "backfill" for c in env.sync.calls)
    by = {(c[1], c[2]): c for c in calls}
    assert by[("600000.SH", "daily")][3:5] == (date(2010, 1, 4), date(2026, 12, 14))
    assert by[("688001.SH", "daily_status")][3] == date(2019, 7, 22)
    assert wait_until(lambda: env.svc.status().state == "done")


def test_latest_closed_day_before_close_hour():
    e = Env()
    e.clock["t"] = datetime(2026, 12, 14, 10, 0)
    try:
        boot(e)
        finish_all(e)
        hi = {c[4] for c in e.sync.submit_calls()}
        assert hi == {date(2026, 12, 13)}
    finally:
        e.svc.stop()
        e.db.close()


def test_done_counts_and_empty_gap_completes_directly(env):
    env.sync.no_gap = {("600000.SH", "daily")}
    boot(env)
    finish_all(env)
    assert wait_until(lambda: env.svc.status().state == "done")
    s = env.svc.status()
    assert (s.total, s.done, s.running, s.pending, s.failed) == (2 + 12, 14, 0, 0, 0)
    assert env.db.unit_get("daily", "600000.SH").state == "done"
    assert all(d.total == d.done for d in env.svc.datasets() if d.total)


def auto_finish(env, exclude):
    """后台自动完成除 exclude 单元之外的任务,返回停止函数。"""
    import threading

    stop = {"v": False}

    def run():
        while not stop["v"]:
            for t in env.sync.active():
                if (t.dataset, t.symbol) != exclude:
                    env.sync.finish(t.id)
            time.sleep(0.005)

    th = threading.Thread(target=run, daemon=True)
    th.start()

    def halt():
        stop["v"] = True
        th.join()

    return halt


def test_failure_backoff_and_gave_up_and_retry(env):
    boot(env)
    unit = ("adj_factors", "000001.SZ")
    halt = auto_finish(env, unit)
    try:
        _failure_backoff(env, unit)
    finally:
        halt()


def _failure_backoff(env, unit):

    def fail_current():
        assert wait_until(lambda: any(t.symbol == unit[1] and t.dataset == unit[0] and t.state == "queued"
                                      for t in env.sync.tasks.values()))
        t = [t for t in env.sync.tasks.values() if t.symbol == unit[1] and t.dataset == unit[0]
             and t.state == "queued"][-1]
        env.sync.fail(t.id, error="网络错误")

    fail_current()
    assert wait_until(lambda: env.db.unit_get(*unit).state == "failed")
    u = env.db.unit_get(*unit)
    assert u.attempts == 1 and "网络错误" in u.error and u.next_try_at == NOW + timedelta(hours=1)
    # 未到期不重提;到期后重新提交
    n = len(env.sync.find("adj_factors", unit[1]))
    time.sleep(0.1)
    assert len(env.sync.find("adj_factors", unit[1])) == n
    for expect_attempts, hours in [(2, 6), (3, 24)]:
        env.clock["t"] += timedelta(hours=30)
        fail_current_wait = wait_until(lambda: len(env.sync.find("adj_factors", unit[1])) == n + 1)
        assert fail_current_wait
        n += 1
        env.sync.fail(env.sync.find("adj_factors", unit[1])[-1].id, error="网络错误")
        assert wait_until(lambda: env.db.unit_get(*unit).attempts == expect_attempts)
        assert env.db.unit_get(*unit).next_try_at == env.clock["t"] + timedelta(hours=hours)
    env.clock["t"] += timedelta(hours=30)
    assert wait_until(lambda: len(env.sync.find("adj_factors", unit[1])) == n + 1)
    env.sync.fail(env.sync.find("adj_factors", unit[1])[-1].id, error="网络错误")
    assert wait_until(lambda: env.db.unit_get(*unit).state == "gave_up")
    n += 1
    env.clock["t"] += timedelta(days=30)
    time.sleep(0.15)
    assert len(env.sync.find("adj_factors", unit[1])) == n  # 放弃后不再自动提交
    assert env.svc.failures()[1] == 1
    assert env.svc.retry("adj_factors", "000001.SZ") == 1
    u = env.db.unit_get(*unit)
    assert u.attempts == 0
    assert wait_until(lambda: len(env.sync.find("adj_factors", unit[1])) == n + 1)


def test_source_cooldown_failure_does_not_count_and_state_cooling(env):
    env.sync.no_gap = set()
    boot(env)
    until = NOW + timedelta(hours=12)
    # 让所有任务都因冷却失败
    stop = {"v": False}

    def failer():
        while not stop["v"]:
            for t in env.sync.active():
                env.sync.fail(t.id, error="数据源拒绝访问", retry_after=until)
            time.sleep(0.01)

    import threading

    th = threading.Thread(target=failer, daemon=True)
    th.start()
    try:
        assert wait_until(lambda: env.svc.status().state == "cooling")
    finally:
        stop["v"] = True
        th.join()
    s = env.svc.status()
    assert s.retry_at == until
    u = env.db.unit_get("adj_factors", "000001.SZ")
    assert u.state == "failed" and u.attempts == 0 and u.next_try_at == until


def test_pause_persists_and_resume(env):
    boot(env)
    assert wait_until(lambda: len(env.sync.active()) == 2)
    env.svc.pause()
    assert env.sync.paused is True and env.svc.status().state == "paused"
    for t in env.sync.active():
        env.sync.finish(t.id)
    n = len(env.sync.tasks)
    time.sleep(0.15)
    assert len(env.sync.tasks) == n  # 暂停后不再提交
    env.svc.stop()
    # 重启后仍为暂停
    svc2 = env.new_service()
    svc2.start()
    try:
        assert env.sync.paused is True
        assert svc2.status().state == "paused"
        time.sleep(0.1)
        assert len(env.sync.tasks) == n
        svc2.resume()
        assert env.sync.paused is False
        assert wait_until(lambda: len(env.sync.tasks) > n)
    finally:
        svc2.stop()


def test_cancelled_task_returns_unit_to_pending(env):
    boot(env)
    assert wait_until(lambda: len(env.sync.active()) == 2)
    t = env.sync.active()[0]
    env.sync.set_state(t.id, "cancelled")
    assert wait_until(lambda: env.db.unit_get("adj_factors", t.symbol).state in ("pending", "running"))
    # 回到待办后会被重新提交
    assert wait_until(lambda: len(env.sync.find("adj_factors", t.symbol)) == 2)


def test_restart_resets_running_units_and_keeps_done(env):
    boot(env)
    assert wait_until(lambda: len(env.sync.active()) == 2)
    done_task = env.sync.active()[0]
    env.sync.finish(done_task.id)
    assert wait_until(lambda: env.db.unit_get("adj_factors", done_task.symbol).state == "done")
    env.svc.stop()
    env.db.unit_update("adj_factors", "600000.SH", "running")  # 模拟异常退出时遗留
    sync2 = FakeSync()
    env.sync = sync2
    svc2 = env.new_service()
    svc2.start()
    try:
        assert wait_until(lambda: len(sync2.find("adj_factors")) >= 1)
        assert env.db.unit_get("adj_factors", done_task.symbol).state == "done"
        assert all(t.symbol != done_task.symbol for t in sync2.find("adj_factors"))
    finally:
        svc2.stop()


def test_start_twice_and_stop_cancels_queued_and_stops_submitting(env):
    env.svc.start()
    env.svc.start()
    assert wait_until(lambda: len(env.sync.find("stock_list")) == 1)
    time.sleep(0.1)
    assert len(env.sync.find("stock_list")) == 1  # 不重复提交
    env.svc.stop()
    assert env.sync.cancelled  # 取消了排队任务
    n = len(env.sync.calls)
    time.sleep(0.1)
    assert len(env.sync.calls) == n
    assert env.db.unit_get("stock_list", "").state == "pending"


def test_new_stock_registered_after_hour():
    e = Env()
    try:
        boot(e)
        finish_all(e)
        assert wait_until(lambda: e.svc.status().state == "done")
        e.db.save_stocks([stock("000002.SZ", "万科A")], "fake")
        e.clock["t"] += timedelta(hours=1, minutes=1)
        assert wait_until(lambda: e.db.unit_get("daily", "000002.SZ") is not None)
        finish_all(e)
        assert wait_until(lambda: e.db.unit_get("daily_status", "000002.SZ").state == "done")
    finally:
        e.svc.stop()
        e.db.close()


def test_stocks_detail_failures_filters(env):
    boot(env)
    env.svc.pause()  # 先暂停并等规划线程空闲,避免它覆盖下面手动设置的单元状态
    time.sleep(0.2)
    env.db.unit_update("daily", "600000.SH", "failed", error="e1", count_attempt=True)
    env.db.unit_update("adj_factors", "600000.SH", "done")
    env.db.unit_update("adj_factors", "000001.SZ", "done")
    env.db.unit_update("daily", "000001.SZ", "gave_up", error="e2", count_attempt=True)
    rows, total = env.svc.stocks()
    assert total == 4 and [r.symbol for r in rows] == sorted(r.symbol for r in rows)
    by = {r.symbol: r for r in rows}
    assert by["600000.SH"].status == "failed" and by["600087.SH"].list_status == "D"
    assert by["688001.SH"].board == "科创板"
    assert by["600000.SH"].total == 3
    assert [r.symbol for r in env.svc.stocks(status="failed")[0]] == ["000001.SZ", "600000.SH"]
    assert [r.symbol for r in env.svc.stocks(keyword="退市")[0]] == ["600087.SH"]
    assert [r.symbol for r in env.svc.stocks(board="科创板")[0]] == ["688001.SH"]
    assert len(env.svc.stocks(limit=2, offset=1)[0]) == 2

    d = env.svc.stock_detail("sh.600000")
    assert d.symbol == "600000.SH" and d.name == "浦发银行" and d.status == "failed"
    assert [(u.dataset, u.state) for u in d.units] == [
        ("adj_factors", "done"), ("daily", "failed"), ("daily_status", "pending")]
    with pytest.raises(StockNotFoundError):
        env.svc.stock_detail("000999.SZ")
    with pytest.raises(InvalidSymbolError):
        env.svc.stock_detail("abc")

    items, total = env.svc.failures()
    assert total == 2 and {u.key for u in items} == {"000001.SZ", "600000.SH"}
    assert {u.state for u in items} == {"failed", "gave_up"}
    assert env.svc.failures(limit=1, offset=1)[1] == 2


def test_daily_progress_from_covered_ranges(env):
    boot(env)
    env.svc.pause()
    time.sleep(0.1)
    total_days = (date(2026, 12, 14) - date(2010, 1, 4)).days + 1
    env.db.mark_covered("600000.SH", "daily", date(2026, 1, 1), date(2026, 12, 14), source="fake")
    covered = (date(2026, 12, 14) - date(2026, 1, 1)).days + 1
    r = {x.symbol: x for x in env.svc.stocks()[0]}
    assert r["600000.SH"].daily_progress == pytest.approx(covered / total_days)
    assert r["000001.SZ"].daily_progress == 0.0
    assert env.svc.stock_detail("600000").daily_progress == pytest.approx(covered / total_days)


def test_eta_none_without_recent_completions_then_estimate(env):
    assert env.svc.status().eta_seconds is None  # 没有任何完成
    boot(env)
    env.clock["t"] += timedelta(minutes=30)  # 启动时完成的单元已超出最近 10 分钟
    assert env.svc.status().eta_seconds is None
    assert wait_until(lambda: len(env.sync.active()) == 2)
    for t in env.sync.active():
        env.sync.finish(t.id)
    assert wait_until(lambda: env.svc.status().done >= 4)
    s = env.svc.status()
    assert s.eta_seconds is not None and s.eta_seconds > 0
    env.clock["t"] += timedelta(minutes=30)  # 最近 10 分钟没有完成
    assert env.svc.status().eta_seconds is None


def test_sources_pass_through(env):
    assert env.svc.sources() == env.sync.status
