import logging
import sys
import threading
import time
from datetime import date, datetime, timedelta

import pytest

from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.config import Settings
from quantlab.datasource import (
    Capability,
    DataSources,
    Limits,
    SourceError,
    SourceRefusedError,
    SourceUnavailableError,
)

T0 = datetime(2024, 3, 1, 19, 0)


class MemoryState:
    """状态存储约定的内存实现(真实实现是 quantlab.db.Database)。"""

    def __init__(self):
        self.states = {}
        self.requests = {}

    def load_source_state(self, source):
        return self.states.get(source)

    def save_source_state(self, source, cooldown_until, refusal_count, last_refused_at):
        self.states[source] = dict(
            cooldown_until=cooldown_until, refusal_count=refusal_count, last_refused_at=last_refused_at
        )

    def add_source_requests(self, source, day, n=1):
        self.requests[(source, day)] = self.requests.get((source, day), 0) + n
        return self.requests[(source, day)]

    def source_requests(self, source, day):
        return self.requests.get((source, day), 0)


def hub(*plugins, now=None, state=None, **settings):
    clock = {"t": T0}
    h = DataSources(
        Settings(**settings), plugins=list(plugins), now=now or (lambda: clock["t"]), state=state
    )
    h.clock = clock
    return h


class Plugin:
    """可定制能力与行为的假插件。"""

    def __init__(self, name, caps, limits=None, behavior=None):
        self.name = name
        self.capabilities = caps
        self.limits = limits or Limits(request_interval=0, retries=0, retry_wait=0)
        self.behavior = behavior or (lambda dataset, **p: f"{name}:{dataset}")
        self.calls = []
        self.closed = False

    def fetch(self, dataset, **params):
        self.calls.append((dataset, params))
        return self.behavior(dataset, **params)

    def close(self):
        self.closed = True


def daily(name="a", **kw):
    return Plugin(name, [Capability("daily_bars", max_bars=261)], **kw)


# ---- 选源与覆盖 ----


def test_first_covering_source_in_priority_order_and_returns_name():
    a, b = daily("a"), daily("b")
    h = hub(a, b)
    data, name = h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 1, 5))
    assert (data, name) == ("a:daily_bars", "a")
    assert b.calls == []


def test_capability_coverage_rules():
    minute = Plugin(
        "m",
        [
            Capability("minute_bars", freqs=(5, 15), since=date(2020, 1, 2)),
            Capability("daily_bars", recent_days=100),
        ],
    )
    h = hub(minute)
    ok = dict(symbol="s", freq=5, start=date(2024, 1, 1), end=date(2024, 1, 5))
    assert h.fetch("minute_bars", **ok)[1] == "m"
    with pytest.raises(SourceError, match="没有数据源"):
        h.fetch("minute_bars", **{**ok, "freq": 60})  # 周期不支持
    with pytest.raises(SourceError, match="没有数据源"):
        h.fetch("minute_bars", **{**ok, "start": date(2019, 1, 1), "end": date(2019, 1, 5)})  # 早于 since
    # 只跨 since 的区间仍算覆盖(源会返回它有的部分)
    assert h.fetch("minute_bars", **{**ok, "start": date(2019, 12, 1), "end": date(2020, 1, 10)})[1] == "m"
    # recent_days:now=2024-03-01,100 天前是 2023-11-22
    assert h.fetch("daily_bars", symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 5))[1] == "m"
    with pytest.raises(SourceError, match="没有数据源"):
        h.fetch("daily_bars", symbol="s", start=date(2023, 6, 1), end=date(2023, 6, 5))
    with pytest.raises(SourceError, match="没有数据源"):
        h.fetch("stock_list")  # 没有声明该数据集


def test_priority_from_settings_and_only(monkeypatch):
    a, b, c = daily("a"), daily("b"), daily("c")
    # 用注入的 sources 字典模拟「按配置加载」
    modules = {"mod_a": a, "mod_b": b, "mod_c": c}

    class Mod:
        def __init__(self, p):
            self.p = p

        def create(self):
            return self.p

    for k, p in modules.items():
        monkeypatch.setitem(sys.modules, k, Mod(p))
    s = Settings(
        sources={"a": "mod_a", "b": "mod_b", "c": "mod_c"},  # c 已启用但不在优先级里
        priority={"daily_bars": ["b", "a"], "stock_list": [], "minute_bars": [], "adj_factors": []},
    )
    h = DataSources(s, now=lambda: T0)
    p = dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert h.fetch("daily_bars", **p)[1] == "b"  # 按 settings.priority 的顺序
    assert h.fetch("daily_bars", only=["a"], **p)[1] == "a"
    assert h.primary("daily_bars") == "b"
    h.close()
    assert a.closed and b.closed and c.closed
    h2 = DataSources(s, now=lambda: T0)
    with pytest.raises(SourceError):
        h2.fetch("daily_bars", only=["c"], **p)  # 不在优先级里的源不会被选


def test_unknown_source_module_raises_on_create():
    with pytest.raises(ImportError):
        DataSources(Settings(sources={"x": "no.such.module"}, priority={}), now=lambda: T0)


def test_max_span_days_is_minimum_over_candidates():
    a = Plugin("a", [Capability("daily_bars", max_bars=261)])
    b = Plugin("b", [Capability("daily_bars", max_bars=100), Capability("minute_bars", freqs=(5,), max_bars=960)])
    h = hub(a, b)
    assert h.max_span_days("daily_bars") == 140  # 100 条 → 140 天(取各源最小)
    assert h.max_span_days("minute_bars", 5) == 20
    assert h.max_span_days("minute_bars", 60) is None
    assert h.max_span_days("adj_factors") is None


# ---- 按实际选中的源分段 ----


def test_plan_chunks_by_the_source_that_will_be_used():
    """分段按真正会用的那个源的长度切,不受其它候选源拖累。"""
    a = Plugin("a", [Capability("daily_bars", max_bars=250, bulk_bars=10000)])
    b = Plugin("b", [Capability("daily_bars", max_bars=250)])  # 备用源只声明小段
    h = hub(a, b)
    # 补全走大段:a 声明 10000 条 → 14000 天,整个区间一段
    chunks = h.plan("daily_bars", date(1999, 11, 10), date(2026, 12, 12), bulk=True)
    assert chunks == [("a", date(1999, 11, 10), date(2026, 12, 12))]
    # 用户小段:a 声明 250 条 → 350 天
    chunks = h.plan("daily_bars", date(1999, 11, 10), date(2021, 1, 1))
    assert len(chunks) > 1
    assert all(c[0] == "a" for c in chunks)
    assert chunks[0][1] == date(1999, 11, 10) and chunks[-1][2] == date(2021, 1, 1)
    # 首尾相接,不重不漏
    for (n1, s1, e1), (n2, s2, e2) in zip(chunks, chunks[1:]):
        assert e1 + timedelta(days=1) == s2


def test_plan_uses_next_source_after_excluding_the_first():
    a = Plugin("a", [Capability("daily_bars", max_bars=250)])
    b = Plugin("b", [Capability("daily_bars", max_bars=100)])
    h = hub(a, b)
    # 排除 a 后用 b:b 声明 100 条 → 140 天
    chunks = h.plan("daily_bars", date(2024, 1, 1), date(2024, 12, 31), exclude=["a"])
    assert all(c[0] == "b" for c in chunks)
    assert len(chunks) == 3  # 366 天 / 140 天


def test_plan_respects_capability_coverage():
    a = Plugin("a", [Capability("minute_bars", freqs=(5,), max_bars=960)])
    h = hub(a)
    assert h.plan("minute_bars", date(2024, 1, 1), date(2024, 2, 1), freq=5) != []
    assert h.plan("minute_bars", date(2024, 1, 1), date(2024, 2, 1), freq=60) == []


def test_span_days_for_returns_that_source_own_limit():
    a = Plugin("a", [Capability("daily_bars", max_bars=250, bulk_bars=10000)])
    b = Plugin("b", [Capability("daily_bars", max_bars=100)])
    h = hub(a, b)
    assert h.span_days_for("daily_bars", "a") == 350
    assert h.span_days_for("daily_bars", "a", bulk=True) == 14000
    assert h.span_days_for("daily_bars", "b") == 140
    assert h.span_days_for("daily_bars", "b", bulk=True) == 140
    assert h.span_days_for("daily_bars", "不存在") is None


def test_source_names_and_capability_queries():
    a = Plugin("a", [Capability("minute_bars", freqs=(5,), max_bars=960)])
    b = Plugin("b", [Capability("daily_bars", max_bars=100)])
    h = hub(a, b)
    assert h.source_names() == ["a", "b"]
    assert h.capable_sources("minute_bars", freq=5, start=date(2024, 1, 1), end=date(2024, 2, 1)) == ["a"]
    assert h.can_cover("minute_bars", "a", freq=5, start=date(2024, 1, 1), end=date(2024, 2, 1)) is True
    assert h.can_cover("minute_bars", "b", freq=5, start=date(2024, 1, 1), end=date(2024, 2, 1)) is False
    assert h.can_cover("daily_bars", "不存在", symbol="s", start=date(2024, 1, 1), end=date(2024, 2, 1)) is False
    assert h.capable_sources("adj_factors", symbol="s") == []


# ---- 换源 ----


def test_failing_source_falls_back_and_logs(caplog):
    def boom(dataset, **p):
        raise RuntimeError("连接超时")

    a, b = daily("a", behavior=boom), daily("b")
    h = hub(a, b)
    with caplog.at_level(logging.WARNING, logger="quantlab.datasource"):
        data, name = h.fetch("daily_bars", symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert (data, name) == ("b:daily_bars", "b")
    assert "a" in caplog.text and "连接超时" in caplog.text


def test_all_sources_failing_lists_every_reason():
    def boom(msg):
        def f(dataset, **p):
            raise RuntimeError(msg)

        return f

    h = hub(daily("a", behavior=boom("原因甲")), daily("b", behavior=boom("原因乙")))
    with pytest.raises(SourceError) as ei:
        h.fetch("daily_bars", symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    msg = str(ei.value)
    assert "[a]" in msg and "原因甲" in msg and "[b]" in msg and "原因乙" in msg


# ---- 冷却 ----


def refuse(dataset, **p):
    raise SourceRefusedError("10001011 黑名单用户")


def test_refused_source_cools_down_and_others_continue():
    a, b = daily("a", behavior=refuse), daily("b")
    h = hub(a, b, retries=2)
    p = dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert h.fetch("daily_bars", **p)[1] == "b"
    assert len(a.calls) == 1  # 被拒绝不重试
    h.clock["t"] = T0 + timedelta(minutes=10)
    assert h.fetch("daily_bars", **p)[1] == "b"
    assert len(a.calls) == 1  # 冷却期内不访问 a
    h.clock["t"] = T0 + timedelta(minutes=31)
    assert h.fetch("daily_bars", **p)[1] == "b"
    assert len(a.calls) == 2  # 冷却结束后重新尝试


def test_only_source_refused_gives_pause_message():
    a = daily("a", behavior=refuse)
    h = hub(a)
    p = dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    with pytest.raises(SourceError, match=r"已暂停请求,约 19:30 后再试"):
        h.fetch("daily_bars", **p)
    h.clock["t"] = T0 + timedelta(minutes=10)
    with pytest.raises(SourceError, match="已暂停请求"):
        h.fetch("daily_bars", **p)
    assert len(a.calls) == 1


# ---- 限速重试 ----


def test_settings_override_plugin_limits_and_default_to_plugin():
    state = {"n": 0}

    def flaky(dataset, **p):
        state["n"] += 1
        if state["n"] <= 2:
            raise RuntimeError("x")
        return "ok"

    p = dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    # 插件声明 retries=2:未在 settings 配置时生效
    a = daily("a", limits=Limits(request_interval=0, retries=2, retry_wait=0), behavior=flaky)
    assert hub(a).fetch("daily_bars", **p)[0] == "ok"
    # settings 显式 retries=0 覆盖插件
    state["n"] = 0
    b = daily("b", limits=Limits(request_interval=0, retries=2, retry_wait=0), behavior=flaky)
    with pytest.raises(SourceError):
        hub(b, retries=0).fetch("daily_bars", **p)


def test_retry_waits_and_interval(monkeypatch):
    waits = []
    monkeypatch.setattr("quantlab.datasource.hub.time.sleep", lambda s: waits.append(s))
    state = {"n": 0}

    def flaky(dataset, **p):
        state["n"] += 1
        if state["n"] <= 2:
            raise RuntimeError("x")
        return "ok"

    a = daily("a", behavior=flaky)
    h = hub(a, retries=2, retry_wait=5, request_interval=0)
    h.fetch("daily_bars", symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert waits == [5, 10]


def test_request_interval_enforced_per_source():
    times = []

    def rec(dataset, **p):
        times.append(time.monotonic())
        return "ok"

    h = hub(daily("a", behavior=rec), request_interval=0.05)
    for _ in range(3):
        h.fetch("daily_bars", symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert all(b - a >= 0.045 for a, b in zip(times, times[1:]))


def test_concurrent_calls_to_one_source_are_serial():
    active = {"n": 0, "max": 0}
    lock = threading.Lock()

    def slow(dataset, **p):
        with lock:
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
        time.sleep(0.02)
        with lock:
            active["n"] -= 1
        return "ok"

    h = hub(daily("a", behavior=slow))
    ts = [
        threading.Thread(
            target=h.fetch,
            args=("daily_bars",),
            kwargs=dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2)),
        )
        for _ in range(6)
    ]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert active["max"] == 1


def test_fake_source_plugin_works_and_close_is_safe_without_fetch():
    f = FakeSource()
    h = hub(f)
    h.close()
    assert f.closed


# ---- 请求安全:冷却落盘与加倍、预算、暂时不可用、状态 ----

P = dict(symbol="s", start=date(2024, 1, 1), end=date(2024, 1, 2))


def test_cooldown_is_persisted_and_survives_restart():
    state = MemoryState()
    a = daily("a", behavior=refuse)
    h = hub(a, state=state)
    with pytest.raises(SourceError):
        h.fetch("daily_bars", **P)
    assert state.states["a"]["cooldown_until"] == T0 + timedelta(minutes=30)
    # 模拟重启:新的 DataSources、新的插件对象,同一个状态存储
    a2 = daily("a")
    h2 = hub(a2, state=state)
    h2.clock["t"] = T0 + timedelta(minutes=10)
    with pytest.raises(SourceError, match="已暂停请求"):
        h2.fetch("daily_bars", **P)
    assert a2.calls == []  # 冷却期内重启后也不访问网络
    h2.clock["t"] = T0 + timedelta(minutes=31)
    assert h2.fetch("daily_bars", **P)[1] == "a"


def test_repeated_refusals_double_cooldown_up_to_cap():
    state = MemoryState()
    limits = Limits(request_interval=0, retries=0, retry_wait=0, cooldown_minutes=60, max_cooldown_minutes=200)
    a = daily("a", limits=limits, behavior=refuse)
    h = hub(a, state=state)
    t = T0
    expected = [60, 120, 200, 200]  # 60、120、240→封顶 200、200
    for minutes in expected:
        h.clock["t"] = t
        with pytest.raises(SourceError):
            h.fetch("daily_bars", **P)
        assert state.states["a"]["cooldown_until"] == t + timedelta(minutes=minutes)
        t = t + timedelta(minutes=minutes + 1)  # 冷却结束后再次被拒绝
    assert state.states["a"]["refusal_count"] == 4


def test_refusal_count_resets_after_30_quiet_days():
    state = MemoryState()
    a = daily("a", behavior=refuse)
    h = hub(a, state=state)
    with pytest.raises(SourceError):
        h.fetch("daily_bars", **P)
    h.clock["t"] = T0 + timedelta(days=31)
    with pytest.raises(SourceError):
        h.fetch("daily_bars", **P)
    assert state.states["a"]["refusal_count"] == 1
    assert state.states["a"]["cooldown_until"] == T0 + timedelta(days=31, minutes=30)


def test_refusal_message_includes_date_when_not_today():
    limits = Limits(request_interval=0, retries=0, retry_wait=0, cooldown_minutes=720)
    h = hub(daily("a", limits=limits, behavior=refuse))
    with pytest.raises(SourceError, match=r"约 03-02 07:00 后再试"):
        h.fetch("daily_bars", **P)


def test_per_day_budget_counts_every_request_and_falls_back():
    state = MemoryState()
    limits = Limits(request_interval=0, retries=0, retry_wait=0, per_day=3)
    a, b = daily("a", limits=limits), daily("b")
    h = hub(a, b, state=state)
    names = [h.fetch("daily_bars", **P)[1] for _ in range(5)]
    assert names == ["a", "a", "a", "b", "b"]
    assert state.source_requests("a", T0.date()) == 3
    h.clock["t"] = T0 + timedelta(days=1)  # 第二天预算重新计算
    assert h.fetch("daily_bars", **P)[1] == "a"


def test_per_day_budget_exhausted_without_backup_raises_clear_error():
    limits = Limits(request_interval=0, retries=0, retry_wait=0, per_day=1)
    h = hub(daily("a", limits=limits))
    h.fetch("daily_bars", **P)
    with pytest.raises(SourceError, match="今日请求预算已用完"):
        h.fetch("daily_bars", **P)


def test_per_day_budget_survives_restart():
    state = MemoryState()
    limits = Limits(request_interval=0, retries=0, retry_wait=0, per_day=2)
    hub(daily("a", limits=limits), state=state).fetch("daily_bars", **P)
    h2 = hub(daily("a", limits=limits), state=state)
    h2.fetch("daily_bars", **P)
    with pytest.raises(SourceError, match="预算"):
        h2.fetch("daily_bars", **P)


def test_per_minute_budget():
    limits = Limits(request_interval=0, retries=0, retry_wait=0, per_minute=2)
    a, b = daily("a", limits=limits), daily("b")
    h = hub(a, b)
    assert [h.fetch("daily_bars", **P)[1] for _ in range(3)] == ["a", "a", "b"]


def test_retries_count_toward_budget():
    state = MemoryState()

    def flaky(dataset, **p):
        raise RuntimeError("x")

    limits = Limits(request_interval=0, retries=2, retry_wait=0, per_day=10)
    h = hub(daily("a", limits=limits, behavior=flaky), state=state)
    with pytest.raises(SourceError):
        h.fetch("daily_bars", **P)
    assert state.source_requests("a", T0.date()) == 3


def test_unavailable_source_is_skipped_without_retry_cooldown_or_count():
    state = MemoryState()

    def unavailable(dataset, **p):
        raise SourceUnavailableError("距上次登录不足 300 秒")

    limits = Limits(request_interval=0, retries=2, retry_wait=0)
    a, b = daily("a", limits=limits, behavior=unavailable), daily("b")
    h = hub(a, b, state=state)
    assert h.fetch("daily_bars", **P)[1] == "b"
    assert len(a.calls) == 1  # 不重试
    assert h.fetch("daily_bars", **P)[1] == "b"
    assert len(a.calls) == 2  # 没有冷却:下次仍会询问 a
    assert state.source_requests("a", T0.date()) == 0  # 没有访问服务器,不计数
    assert "a" not in state.states


def test_jitter_added_to_interval(monkeypatch):
    waits = []
    monkeypatch.setattr("quantlab.datasource.hub.time.sleep", lambda s: waits.append(s))
    monkeypatch.setattr("quantlab.datasource.hub.random.uniform", lambda a, b: b)
    limits = Limits(request_interval=2.0, request_jitter=1.0, retries=0, retry_wait=0)
    h = hub(daily("a", limits=limits))
    h.fetch("daily_bars", **P)
    h.fetch("daily_bars", **P)
    assert len(waits) == 1 and 2.5 < waits[0] <= 3.0  # 间隔 2 秒 + 抖动 1 秒(减去已过去的极短时间)


def test_status_reports_cooldown_requests_and_refusals():
    state = MemoryState()
    a, b = daily("a", behavior=refuse), daily("b")
    h = hub(a, b, state=state)
    h.fetch("daily_bars", **P)
    st = h.status()
    assert st["a"] == {
        "cooldown_until": T0 + timedelta(minutes=30),
        "requests_today": 1,
        "refusal_count": 1,
        "budget_remaining": None,
    }
    assert st["b"] == {
        "cooldown_until": None,
        "requests_today": 1,
        "refusal_count": 0,
        "budget_remaining": None,
    }
    h.clock["t"] = T0 + timedelta(hours=1)
    assert h.status()["a"]["cooldown_until"] is None  # 冷却已结束


def test_works_without_state_store():
    h = hub(daily("a", behavior=refuse))
    with pytest.raises(SourceError):
        h.fetch("daily_bars", **P)
    assert h.status()["a"]["refusal_count"] == 1


def test_span_days_conversion_keeps_bars_within_max():
    d = Capability("daily_bars", max_bars=250)
    assert d.span_days() == 350  # 350 个自然日至多 250 个交易日
    m = Capability("minute_bars", freqs=(5, 15, 30, 60), max_bars=250)
    assert [m.span_days(f) for f in (5, 15, 30, 60)] == [5, 15, 31, 62]  # 每个交易日 48/16/8/4 条
    assert Capability("minute_bars", max_bars=10).span_days(5) == 1  # 至少 1 天
    assert Capability("daily_bars").span_days() is None  # 没有声明 max_bars
    assert Capability("stock_list", max_bars=100).span_days() is None


# ---- 补全:新数据集、大段、低优先级、可再试时间 ----


def test_new_datasets_route_by_priority_and_fallback():
    a = Plugin("a", [Capability("trade_calendar")], behavior=lambda d, **p: (_ for _ in ()).throw(RuntimeError("x")))
    b = Plugin("b", [Capability("trade_calendar"), Capability("daily_status", max_bars=250, bulk_bars=10000)])
    h = hub(a, b)
    data, src = h.fetch("trade_calendar")
    assert (data, src) == ("b:trade_calendar", "b")
    data, src = h.fetch("daily_status", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert src == "b"


def test_max_span_days_bulk_uses_bulk_bars_and_falls_back():
    p = Plugin("a", [Capability("daily_bars", max_bars=250, bulk_bars=10000)])
    h = hub(p)
    assert h.max_span_days("daily_bars") == 250 * 7 // 5
    assert h.max_span_days("daily_bars", bulk=True) == 10000 * 7 // 5
    q = hub(daily("b"))
    assert q.max_span_days("daily_bars", bulk=True) == q.max_span_days("daily_bars")
    assert Capability("daily_status", max_bars=250, bulk_bars=1000).span_days(bulk=True) == 1400
    assert Capability("trade_calendar").span_days(bulk=True) is None


def test_low_priority_waits_extra_without_delaying_user_requests():
    p = Plugin("a", [Capability("daily_bars", max_bars=261)])
    h = hub(p, backfill_extra_interval=0.4)
    t = time.monotonic()
    h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert time.monotonic() - t < 0.2  # 普通请求不多等

    done = {}

    def low():
        h.fetch("daily_bars", low_priority=True, symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
        done["low"] = time.monotonic() - t0

    t0 = time.monotonic()
    th = threading.Thread(target=low)
    th.start()
    time.sleep(0.05)
    t1 = time.monotonic()
    h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert time.monotonic() - t1 < 0.2  # 用户请求不被补全的额外等待挡住
    th.join()
    assert done["low"] >= 0.35


def test_retry_after_set_when_all_sources_cooling_or_budget():
    def refuse(dataset, **p):
        raise SourceRefusedError("blocked")

    p = Plugin("a", [Capability("daily_bars", max_bars=261)], behavior=refuse,
               limits=Limits(request_interval=0, retries=0, retry_wait=0, cooldown_minutes=30))
    h = hub(p)
    with pytest.raises(SourceError) as e1:
        h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e1.value.retry_after == T0 + timedelta(minutes=30)
    with pytest.raises(SourceError) as e2:  # 冷却期内没有访问
        h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e2.value.retry_after == T0 + timedelta(minutes=30)
    assert len(p.calls) == 1


def test_retry_after_none_when_a_source_really_failed_or_nothing_covers():
    def boom(dataset, **p):
        raise RuntimeError("boom")

    def refuse(dataset, **p):
        raise SourceRefusedError("blocked")

    lim = Limits(request_interval=0, retries=0, retry_wait=0)
    a = Plugin("a", [Capability("daily_bars", max_bars=261)], behavior=refuse, limits=lim)
    b = Plugin("b", [Capability("daily_bars", max_bars=261)], behavior=boom, limits=lim)
    h = hub(a, b)
    with pytest.raises(SourceError) as e:
        h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e.value.retry_after is None
    with pytest.raises(SourceError) as e2:
        h.fetch("minute_bars", symbol="600000.SH", freq=5, start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e2.value.retry_after is None


def test_retry_after_for_daily_and_minute_budget():
    lim = Limits(request_interval=0, retries=0, retry_wait=0, per_day=1)
    p = Plugin("a", [Capability("daily_bars", max_bars=261)], limits=lim)
    h = hub(p)
    h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    with pytest.raises(SourceError) as e:
        h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e.value.retry_after == datetime(2024, 3, 2, 0, 0)  # 次日零点(北京时间)

    lim2 = Limits(request_interval=0, retries=0, retry_wait=0, per_minute=1)
    q = Plugin("b", [Capability("daily_bars", max_bars=261)], limits=lim2)
    h2 = hub(q)
    h2.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    with pytest.raises(SourceError) as e2:
        h2.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert T0 < e2.value.retry_after <= T0 + timedelta(seconds=61)


def test_ordinary_failure_has_no_retry_after():
    def boom(dataset, **p):
        raise RuntimeError("boom")

    p = Plugin("a", [Capability("daily_bars", max_bars=261)], behavior=boom)
    h = hub(p)
    with pytest.raises(SourceError) as e:
        h.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 1), end=date(2024, 2, 1))
    assert e.value.retry_after is None
