from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from quantlab.adapter import (
    Adapter,
    RangeTooLargeError,
    SourceError,
    SourceRefusedError,
    StockNotFoundError,
)
from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.config import Settings
from quantlab.db import Database, InvalidAdjustError
from quantlab.models import (
    DAILY_BAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
    InvalidFreqError,
    InvalidSymbolError,
    StockInfo,
)

SYM = "600000.SH"
STOCKS = [
    StockInfo(SYM, "浦发银行", "SH", date(1999, 11, 10)),
    StockInfo("000001.SZ", "平安银行", "SZ", date(1991, 4, 3)),
    StockInfo("688001.SH", "新股", "SH", date(2024, 1, 5)),
]
CLOCK0 = datetime(2024, 3, 1, 19, 0)  # 收盘后:最近已收盘交易日 = 2024-03-01


def daily_df(symbol=SYM, start="2024-01-02", end="2024-02-29", price=lambda d: 10.0):
    days = pd.bdate_range(start, end)
    return pd.DataFrame(
        {
            "symbol": symbol,
            "trade_date": days,
            "open": [price(d) for d in days],
            "high": [price(d) + 1 for d in days],
            "low": [price(d) - 1 for d in days],
            "close": [price(d) for d in days],
            "volume": 1000.0,
            "amount": 10000.0,
            "turnover": 1.0,
        }
    )


def minute_df(symbol=SYM, freq=5, days=("2024-01-02", "2024-01-03"), price=lambda d: 10.0):
    rows = []
    for day in days:
        for t in ("09:35", "09:40", "09:45"):
            p = price(pd.Timestamp(day))
            rows.append(
                dict(symbol=symbol, freq=freq, bar_time=pd.Timestamp(f"{day} {t}"),
                     open=p, high=p + 1, low=p - 1, close=p, volume=500.0, amount=5000.0)
            )
    return pd.DataFrame(rows)


@pytest.fixture
def env():
    db = Database(":memory:")
    clock = {"t": CLOCK0}
    src = FakeSource(stocks=list(STOCKS), daily={SYM: daily_df()})
    adapter = Adapter(
        db, Settings(retries=0, request_interval=0, max_fetch_requests=1000), sources=src, now=lambda: clock["t"]
    )
    yield adapter, src, db, clock
    adapter.close()
    db.close()


def ranges(src, method="fetch_daily_bars"):
    return [(c[-2], c[-1]) for c in src.calls_of(method)]


# ---- 日 K:先查库,缺则取数入库,再查库 ----


def test_daily_first_query_fetches_then_cached(env):
    ad, src, db, _ = env
    out = ad.get_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))
    assert list(out.columns) == DAILY_BAR_COLUMNS
    assert len(out) == len(pd.bdate_range("2024-01-02", "2024-01-31"))
    assert ranges(src) == [(date(2024, 1, 1), date(2024, 1, 31))]
    # 数据确实进了数据库
    assert len(db.query_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))) == len(out)
    again = ad.get_daily_bars("sh.600000", date(2024, 1, 1), date(2024, 1, 31))
    pd.testing.assert_frame_equal(out, again)
    assert len(src.calls_of("fetch_daily_bars")) == 1  # 第二次不取数


def test_daily_expanded_range_fetches_only_missing_parts(env):
    ad, src, _, _ = env
    ad.get_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))
    ad.get_daily_bars(SYM, date(2023, 12, 25), date(2024, 2, 5))
    assert ranges(src) == [
        (date(2024, 1, 1), date(2024, 1, 31)),
        (date(2023, 12, 25), date(2023, 12, 31)),
        (date(2024, 2, 1), date(2024, 2, 5)),
    ]


def test_weekend_and_empty_source_result_are_covered_not_refetched(env):
    ad, src, _, _ = env
    out = ad.get_daily_bars(SYM, date(2024, 1, 6), date(2024, 1, 7))  # 周末:没有数据行
    assert out.empty and list(out.columns) == DAILY_BAR_COLUMNS
    ad.get_daily_bars(SYM, date(2024, 1, 6), date(2024, 1, 7))
    assert len(src.calls_of("fetch_daily_bars")) == 1
    # 数据源对整段区间返回空表(如无该股数据)同样记为已获取
    out2 = ad.get_daily_bars("000001.SZ", date(2024, 1, 2), date(2024, 1, 31))
    assert out2.empty
    ad.get_daily_bars("000001", date(2024, 1, 2), date(2024, 1, 31))
    assert len(src.calls_of("fetch_daily_bars")) == 2


@pytest.mark.parametrize(
    "t,expected_end",
    [
        (datetime(2024, 3, 1, 17, 59), date(2024, 2, 29)),  # 收盘前:昨天
        (datetime(2024, 3, 1, 18, 0), date(2024, 3, 1)),  # 18 点后:今天
    ],
)
def test_default_end_is_latest_closed_day(env, t, expected_end):
    ad, src, _, clock = env
    clock["t"] = t
    ad.get_daily_bars(SYM, date(2024, 2, 1))
    assert ranges(src) == [(date(2024, 2, 1), expected_end)]
    ad.get_daily_bars(SYM, date(2024, 2, 1), date(2024, 12, 31))  # end 晚于它时被截断
    assert len(src.calls_of("fetch_daily_bars")) == 1


def test_default_start_is_list_date_and_start_is_clipped(env):
    ad, src, _, _ = env
    ad.get_daily_bars("688001.SH")  # 默认从上市日起
    assert ranges(src) == [(date(2024, 1, 5), date(2024, 3, 1))]
    ad.get_daily_bars("688001.SH", date(2020, 1, 1), date(2024, 1, 10))  # 早于上市日的部分不取
    assert len(src.calls_of("fetch_daily_bars")) == 1


def test_default_start_without_list_date_uses_history_start(env):
    ad, src, db, _ = env
    src.stocks = [StockInfo(SYM, "浦发银行", "SH", None)]
    ad.get_daily_bars(SYM)
    got = ranges(src)
    assert got[0][0] == date(2005, 1, 1) and got[-1][1] == date(2024, 3, 1)  # 起点是 history_start


def test_start_after_end_returns_empty_without_fetch(env):
    ad, src, _, _ = env
    out = ad.get_daily_bars(SYM, date(2024, 3, 5), date(2024, 3, 10))  # 晚于最近已收盘交易日
    assert out.empty and list(out.columns) == DAILY_BAR_COLUMNS
    assert src.calls_of("fetch_daily_bars") == []
    assert src.calls_of("fetch_adj_factors") == []


# ---- 复权 ----


def test_adj_factors_fetched_and_adjustments_correct(env):
    ad, src, db, _ = env
    src.daily = {SYM: daily_df(price=lambda d: 10.0 if d < pd.Timestamp("2024-01-03") else 5.0)}
    src.factors = {
        SYM: pd.DataFrame({"symbol": SYM, "ex_date": [pd.Timestamp("2024-01-03")], "factor": [2.0]})
    }
    args = (SYM, date(2024, 1, 2), date(2024, 1, 4))
    none = ad.get_daily_bars(*args)
    assert src.calls_of("fetch_adj_factors") == [("fetch_adj_factors", SYM)]
    hfq = ad.get_daily_bars(*args, adjust="hfq")
    qfq = ad.get_daily_bars(*args, adjust="qfq")
    assert none["close"].tolist() == [10, 5, 5]
    assert hfq["close"].tolist() == [10, 10, 10]
    assert qfq["close"].tolist() == [5, 5, 5]
    assert qfq["close"].iloc[-1] == none["close"].iloc[-1]
    assert len(src.calls_of("fetch_daily_bars")) == 1  # 后两次直接读库


def test_invalid_adjust_checked_before_network(env):
    ad, src, _, _ = env
    with pytest.raises(InvalidAdjustError):
        ad.get_daily_bars(SYM, adjust="xx")
    with pytest.raises(InvalidAdjustError):
        ad.get_minute_bars(SYM, 5, adjust="xx")
    assert src.calls == []


# ---- 分钟 K ----


def test_minute_per_freq_fetch_adjust_and_paging(env):
    ad, src, db, _ = env
    src.minute = {(SYM, 5): minute_df(freq=5)}
    out = ad.get_minute_bars(SYM, 5, date(2024, 1, 1), date(2024, 1, 20))
    assert list(out.columns) == MINUTE_BAR_COLUMNS and len(out) == 6
    # 15/30/60 由 5 分钟合成:不新增取数请求
    m15 = ad.get_minute_bars(SYM, 15, date(2024, 1, 1), date(2024, 1, 20))
    assert len(m15) == 2 and m15["freq"].unique().tolist() == [15]
    m30 = ad.get_minute_bars(SYM, 30, date(2024, 1, 1), date(2024, 1, 20))
    assert m30.empty  # 每天 3 根凑不满 6 根一组
    assert [c[2] for c in src.calls_of("fetch_minute_bars")] == [5]  # 只取 5 分钟一次
    ad.get_minute_bars(SYM, 5, date(2024, 1, 1), date(2024, 1, 20))
    assert len(src.calls_of("fetch_minute_bars")) == 1
    # 5 分钟分页仍可用
    page1 = ad.get_minute_bars(SYM, 5, date(2024, 1, 1), date(2024, 1, 20), limit=4)
    page2 = ad.get_minute_bars(SYM, 5, date(2024, 1, 1), date(2024, 1, 20), limit=4, offset=4)
    pd.testing.assert_frame_equal(pd.concat([page1, page2], ignore_index=True), out)
    assert len(src.calls_of("fetch_minute_bars")) == 1


def test_minute_adjust_uses_trade_day_factor(env):
    ad, src, _, _ = env
    src.minute = {(SYM, 5): minute_df(price=lambda d: 10.0 if d < pd.Timestamp("2024-01-03") else 5.0)}
    src.factors = {
        SYM: pd.DataFrame({"symbol": SYM, "ex_date": [pd.Timestamp("2024-01-03")], "factor": [2.0]})
    }
    args = (SYM, 5, date(2024, 1, 2), date(2024, 1, 3))
    assert ad.get_minute_bars(*args)["close"].tolist() == [10] * 3 + [5] * 3
    assert ad.get_minute_bars(*args, adjust="hfq")["close"].tolist() == [10] * 6
    assert ad.get_minute_bars(*args, adjust="qfq")["close"].tolist() == [5] * 6


def test_minute_default_start_and_small_chunks(env):
    ad, src, _, _ = env
    ad.get_minute_bars(SYM, 5)
    got = ranges(src, "fetch_minute_bars")
    assert got[0][0] == date(2020, 1, 1) and got[-1][1] == date(2024, 3, 1)
    for (_, prev_end), (next_start, _) in zip(got, got[1:]):
        assert next_start == prev_end + timedelta(days=1)  # 分段首尾相接,没有遗漏
    assert all((e - s).days + 1 <= 20 for s, e in got)  # 每次最多 20 天
    assert len(got) == 77  # 2020-01-01 ~ 2024-03-01 共 1521 天
    ad.get_minute_bars(SYM, 5)
    assert len(src.calls_of("fetch_minute_bars")) == 77


def test_daily_requests_are_at_most_one_year(env):
    ad, src, _, _ = env
    ad.get_daily_bars(SYM, date(2020, 1, 1), date(2024, 3, 1))
    got = ranges(src)
    assert all((e - s).days + 1 <= 365 for s, e in got)
    assert got[0][0] == date(2020, 1, 1) and got[-1][1] == date(2024, 3, 1)
    for (_, prev_end), (next_start, _) in zip(got, got[1:]):
        assert next_start == prev_end + timedelta(days=1)
    assert len(src.calls_of("fetch_adj_factors")) == 1  # 复权因子每次补取只取一次


def test_invalid_freq_checked_before_network(env):
    ad, src, _, _ = env
    with pytest.raises(InvalidFreqError):
        ad.get_minute_bars(SYM, 1)
    assert src.calls == []


# ---- 股票列表 ----


def test_stock_list_fetched_once_then_cached_within_a_day(env):
    ad, src, _, _ = env
    assert [s.symbol for s in ad.get_stocks()] == ["000001.SZ", "600000.SH", "688001.SH"]
    assert [s.symbol for s in ad.get_stocks(exchange="SH", keyword="浦发")] == ["600000.SH"]
    assert len(ad.get_stocks(limit=1, offset=1)) == 1
    assert ad.get_stock("sh.600000").name == "浦发银行"
    assert len(src.calls_of("list_stocks")) == 1


def test_stock_list_refreshed_after_a_day(env):
    ad, src, _, clock = env
    ad.get_stocks()
    src.stocks = STOCKS + [StockInfo("000002.SZ", "万科A", "SZ", date(1991, 1, 29))]
    clock["t"] = datetime.now() + timedelta(days=3)
    assert len(ad.get_stocks()) == 4
    assert len(src.calls_of("list_stocks")) == 2


def test_stale_stock_list_update_failure_keeps_old_list(env):
    ad, src, _, clock = env
    ad.get_stocks()
    clock["t"] = datetime.now() + timedelta(days=3)
    src.fail_next["list_stocks"] = 1
    assert len(ad.get_stocks()) == 3  # 更新失败,继续使用旧列表
    assert len(src.calls_of("list_stocks")) == 2


def test_no_stock_list_and_source_fails_raises(env):
    ad, src, _, _ = env
    src.fail_next["list_stocks"] = 1
    with pytest.raises(SourceError):
        ad.get_stocks()
    assert len(ad.get_stocks()) == 3  # 源恢复后成功


def test_stock_not_found_and_symbol_errors(env):
    ad, src, _, _ = env
    with pytest.raises(StockNotFoundError):
        ad.get_stock("600519")
    with pytest.raises(StockNotFoundError):
        ad.get_daily_bars("920000.BJ")  # 北交所不在列表中
    with pytest.raises(StockNotFoundError):
        ad.get_minute_bars("600519", 5)
    n = len(src.calls)
    with pytest.raises(InvalidSymbolError):
        ad.get_daily_bars("abc")
    assert len(src.calls) == n  # 代码非法时不访问网络
    a = ad.get_daily_bars("600000", date(2024, 1, 2), date(2024, 1, 10))
    for spelling in ("sh.600000", "SH600000", "600000.sh"):
        pd.testing.assert_frame_equal(a, ad.get_daily_bars(spelling, date(2024, 1, 2), date(2024, 1, 10)))
    assert len(src.calls_of("fetch_daily_bars")) == 1


# ---- 失败、重试与限速 ----


def make(retries, interval=0.0, **kw):
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: daily_df()}, **kw)
    ad = Adapter(
        db,
        Settings(retries=retries, request_interval=interval, retry_wait=0, max_fetch_requests=1000),
        sources=src,
        now=lambda: CLOCK0,
    )
    return ad, src, db


def test_retries_enough_succeeds():
    ad, src, db = make(retries=2)
    src.fail_next["fetch_daily_bars"] = 2
    out = ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert len(out) > 0 and len(src.calls_of("fetch_daily_bars")) == 3
    db.close()


def test_retries_not_enough_raises_source_error_and_recovers():
    ad, src, db = make(retries=1)
    src.fail_next["fetch_daily_bars"] = 2
    with pytest.raises(SourceError, match="已尝试 2 次"):
        ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    # 失败的区间没有被记为已获取,不返回不完整的数据
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 2), date(2024, 1, 10)) == [
        (date(2024, 1, 2), date(2024, 1, 10))
    ]
    out = ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))  # 源恢复后重试成功
    assert len(out) == len(pd.bdate_range("2024-01-02", "2024-01-10"))
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 2), date(2024, 1, 10)) == []
    db.close()


def small_cap_adapter(cap=12, stocks=None):
    db = Database(":memory:")
    src = FakeSource(stocks=stocks or list(STOCKS), daily={SYM: daily_df()})
    src.minute = {(SYM, 5): minute_df()}
    ad = Adapter(
        db,
        Settings(retries=0, request_interval=0, max_fetch_requests=cap),
        sources=src,
        now=lambda: CLOCK0,
    )
    return ad, src, db


def test_range_too_large_rejected_without_touching_source():
    ad, src, db = small_cap_adapter()
    # 分钟 K 每段 20 天,13 段 = 260 天 > 12 次上限
    with pytest.raises(RangeTooLargeError, match="请求范围过大"):
        ad.get_minute_bars(SYM, 5, date(2023, 6, 1), date(2024, 2, 16))
    assert src.calls_of("fetch_minute_bars") == [] and src.calls_of("fetch_adj_factors") == []
    # 日 K 13 年 > 12 次
    with pytest.raises(RangeTooLargeError):
        ad.get_daily_bars(SYM, date(2010, 1, 1), date(2024, 3, 1))
    assert src.calls_of("fetch_daily_bars") == []
    db.close()


def test_range_within_cap_ok_and_cached_part_not_counted():
    ad, src, db = small_cap_adapter()
    ad.get_minute_bars(SYM, 5, date(2023, 1, 1), date(2023, 1, 20))  # 1 段
    n = len(src.calls_of("fetch_minute_bars"))
    # 已取过的 1 段不计入:新增 12 段(240 天)恰好等于上限,允许
    ad.get_minute_bars(SYM, 5, date(2023, 1, 1), date(2023, 1, 20) + timedelta(days=240))
    assert len(src.calls_of("fetch_minute_bars")) == n + 12
    db.close()


def test_minute_start_clipped_to_list_date():
    ad, src, db = small_cap_adapter()
    # 688001.SH 上市日 2024-01-05:之前的区间不向数据源要
    ad.get_minute_bars("688001.SH", 5, date(2023, 1, 1), date(2024, 2, 1))
    got = [(c[-2], c[-1]) for c in src.calls_of("fetch_minute_bars")]
    assert got[0][0] == date(2024, 1, 5)
    db.close()


def test_retry_waits_before_each_retry(monkeypatch):
    waits = []
    monkeypatch.setattr("quantlab.datasource.hub.time.sleep", lambda s: waits.append(s))
    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: daily_df()})
    ad = Adapter(db, Settings(retries=2, request_interval=0, retry_wait=5), sources=src, now=lambda: CLOCK0)
    src.fail_next["fetch_daily_bars"] = 2
    ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert waits == [5, 10]  # 第 1 次重试前等 5 秒,第 2 次等 10 秒
    db.close()


class RefusingSource(FakeSource):
    def fetch_daily_bars(self, symbol, start, end):
        self.calls.append(("fetch_daily_bars", symbol, start, end))
        raise SourceRefusedError("BaoStock 登录失败: 10001011 黑名单用户")


def test_refusal_is_not_retried_and_pauses_requests():
    clock = {"t": CLOCK0}
    db = Database(":memory:")
    src = RefusingSource(stocks=list(STOCKS), daily={SYM: daily_df()})
    ad = Adapter(db, Settings(retries=2, request_interval=0, retry_wait=0), sources=src, now=lambda: clock["t"])
    with pytest.raises(SourceError, match=r"已暂停请求,约 19:30 后再试"):
        ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert len(src.calls_of("fetch_daily_bars")) == 1  # 不重试
    n = len(src.calls)

    clock["t"] = CLOCK0 + timedelta(minutes=10)  # 冷却期内:不访问数据源
    with pytest.raises(SourceError, match="已暂停请求"):
        ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert len(src.calls) == n
    # 数据库里已有的数据照常查询
    assert ad.get_stocks(keyword="浦发")[0].symbol == SYM

    clock["t"] = CLOCK0 + timedelta(minutes=31)  # 冷却结束后重新尝试
    with pytest.raises(SourceError):
        ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert len(src.calls_of("fetch_daily_bars")) == 2
    db.close()


def test_adj_factor_failure_counts_as_fetch_failure():
    ad, src, db = make(retries=0)
    src.fail_next["fetch_adj_factors"] = 1
    with pytest.raises(SourceError):
        ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert src.calls_of("fetch_daily_bars") == []
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 2), date(2024, 1, 10)) != []
    db.close()


def test_request_interval_enforced_between_requests():
    ad, src, db = make(retries=0, interval=0.05)
    ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))  # list_stocks、复权因子、日 K 三次请求
    times = src.call_times
    assert len(times) == 3
    assert all(b - a >= 0.045 for a, b in zip(times, times[1:]))
    db.close()


def test_partial_progress_kept_when_later_chunk_fails():
    ad, src, db = make(retries=0)
    src.minute = {(SYM, 5): minute_df(days=("2020-01-02", "2024-01-02"))}
    real = src.fetch_minute_bars
    state = {"n": 0}

    def flaky(symbol, freq, start, end):
        state["n"] += 1
        if state["n"] == 2:
            raise RuntimeError("第二段失败")
        return real(symbol, freq, start, end)

    src.fetch_minute_bars = flaky
    with pytest.raises(SourceError):
        ad.get_minute_bars(SYM, 5)
    missing = db.missing_ranges(SYM, "minute_5", date(2020, 1, 1), date(2024, 3, 1))
    assert missing and missing[0][0] > date(2020, 1, 1)  # 第一段已保留,第二段起仍缺
    assert len(db.query_minute_bars(SYM, 5, date(2020, 1, 1), date(2020, 12, 31))) == 3
    out = ad.get_minute_bars(SYM, 5)  # 重试:只补缺的部分
    assert len(out) == 6
    db.close()


# ---- 主备数据源 ----


class DownSource(FakeSource):
    """除股票列表外全部拒绝访问(如被拉黑)。"""

    def fetch(self, dataset, **p):
        if dataset == "stock_list":
            return super().fetch(dataset, **p)
        self.calls.append((dataset, *p.values()))
        raise SourceRefusedError("BaoStock 登录失败: 10001011 黑名单用户")


def two_sources(primary_refuses=False, **kw):
    db = Database(":memory:")
    clock = {"t": CLOCK0}
    primary = DownSource(stocks=list(STOCKS), daily={SYM: daily_df()}, name="main") if primary_refuses else FakeSource(stocks=list(STOCKS), daily={SYM: daily_df()}, name="main")
    backup = FakeSource(
        stocks=list(STOCKS),
        daily={SYM: daily_df(price=lambda d: 11.0)},
        factors={SYM: pd.DataFrame({"symbol": SYM, "ex_date": pd.to_datetime(["2024-01-20"]), "factor": [2.0]})},
        name="backup",
    )
    ad = Adapter(
        db,
        Settings(retries=0, request_interval=0, max_fetch_requests=1000, **kw),
        sources=[primary, backup],
        now=lambda: clock["t"],
    )
    return ad, primary, backup, db, clock


def test_backup_source_used_when_primary_refuses_and_source_recorded():
    ad, primary, backup, db, clock = two_sources(primary_refuses=True)
    out = ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert len(out) > 0 and (out["close"] == 11.0).all()  # 来自备用源的数据
    assert len([c for c in primary.calls if c[0] == "adj_factors"]) == 1
    assert db.covered_ranges(SYM, "daily") == [(date(2024, 1, 2), date(2024, 1, 10), "backup")]
    assert db.adj_factor_source(SYM) == "backup"  # 没有因子时用备用源的因子并记下来源
    # 主源冷却期内再次需要取数:直接走备用源,不访问主源
    n = len(primary.calls)
    ad.get_daily_bars(SYM, date(2024, 1, 11), date(2024, 1, 20))
    assert len(primary.calls) == n
    assert db.covered_ranges(SYM, "daily")[-1][2] == "backup"
    # 冷却结束后后续的段回到主源(这里主源仍拒绝,再次冷却并回退到备用源)
    clock["t"] = CLOCK0 + timedelta(minutes=31)
    ad.get_daily_bars(SYM, date(2024, 1, 21), date(2024, 1, 31))
    assert len(primary.calls) > n  # 冷却结束后重新尝试主源(仍被拒绝)
    db.close()


def test_primary_recovers_after_cooldown_and_covers_later_ranges():
    ad, primary, backup, db, clock = two_sources()
    primary.fail_next["fetch_daily_bars"] = 1
    ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))  # 主源失败一次 -> 备用源
    ad.get_daily_bars(SYM, date(2024, 1, 11), date(2024, 1, 20))  # 主源已恢复
    sources = [c[2] for c in db.covered_ranges(SYM, "daily")]
    assert sources == ["backup", "main"]
    db.close()


def test_existing_factors_stay_with_their_source_when_refresh_fails():
    ad, primary, backup, db, clock = two_sources()
    ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert db.adj_factor_source(SYM) == "main"
    # 主源的因子刷新失败:不改用备用源的因子,保留已有因子,日 K 仍可补取
    primary.fail_next["fetch_adj_factors"] = 1
    ad.get_daily_bars(SYM, date(2024, 1, 11), date(2024, 1, 20))
    assert db.adj_factor_source(SYM) == "main"
    assert backup.calls_of("fetch_adj_factors") == []
    db.close()


def test_legacy_factors_without_source_belong_to_primary():
    ad, primary, backup, db, clock = two_sources()
    db.save_adj_factors(SYM, pd.DataFrame({"symbol": SYM, "ex_date": pd.to_datetime(["2024-01-08"]), "factor": [3.0]}))
    assert db.adj_factor_source(SYM) == "unknown"
    primary.fail_next["fetch_adj_factors"] = 1
    ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 10))
    assert db.adj_factor_source(SYM) == "unknown"  # 保留旧因子,不被备用源替换
    assert backup.calls_of("fetch_adj_factors") == []
    ad.get_daily_bars(SYM, date(2024, 1, 11), date(2024, 1, 20))
    assert db.adj_factor_source(SYM) == "main"  # 主源恢复后刷新并记下来源
    db.close()


# ---- 并发 ----


def test_concurrent_same_query_downloads_once():
    ad, src, db = make(retries=0, delay=0.1)
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda _: ad.get_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 31)), range(8)))
    assert len(src.calls_of("fetch_daily_bars")) == 1
    assert all(len(r) == len(results[0]) > 0 for r in results)
    assert len(src.calls_of("list_stocks")) == 1
    db.close()


# ---- 默认数据源 ----


def test_default_source_needs_no_sdk_until_first_request(monkeypatch):
    monkeypatch.setitem(sys.modules, "baostock", None)  # 模拟未安装
    db = Database(":memory:")
    ad = Adapter(db, Settings(retries=0, request_interval=0))
    ad.close()  # 没有取过数,关闭安全
    with pytest.raises(SourceError):
        ad.get_stocks()
    db.close()


def test_close_closes_source_but_not_db(env):
    ad, src, db, _ = env
    ad.close()
    assert src.closed
    db.list_stocks()  # db 仍可用


# ---- 联网测试(默认跳过) ----


@pytest.mark.network
def test_live_end_to_end(tmp_path):
    db = Database(tmp_path / "live.duckdb")
    ad = Adapter(db, Settings(request_interval=0.1))
    try:
        assert ad.get_stock("600000").list_date == date(1999, 11, 10)
        raw = ad.get_daily_bars("600000", date(2024, 7, 15), date(2024, 7, 22))
        assert len(raw) == 6
        hfq = ad.get_daily_bars("600000", date(2024, 7, 15), date(2024, 7, 22), "hfq")
        qfq = ad.get_daily_bars("600000", date(2024, 7, 15), date(2024, 7, 22), "qfq")
        assert (hfq["close"] >= raw["close"]).all() and (qfq["close"] <= raw["close"]).all()
        minute = ad.get_minute_bars("600000", 5, date(2024, 1, 2), date(2024, 1, 3))
        assert len(minute) == 96
        # 复权与 BaoStock 自身的后复权价对比
        import baostock as bs

        assert bs.login().error_code == "0"
        try:
            rs = bs.query_history_k_data_plus(
                "sh.600000", "date,close", start_date="2024-07-15", end_date="2024-07-22",
                frequency="d", adjustflag="1",
            )
            ref = {}
            while rs.next():
                d, c = rs.get_row_data()
                ref[pd.Timestamp(d)] = float(c)
        finally:
            bs.logout()
        for _, r in hfq.iterrows():
            assert r["close"] == pytest.approx(ref[r["trade_date"]], rel=1e-3)
    finally:
        ad.close()
        db.close()


# ---- 读写分离:fetch = none / background / wait ----


def _wait_tasks(ad, result):
    for t in result.tasks:
        ad._sync.wait(t.id, timeout=5)


def test_fetch_none_reads_local_only_and_reports_missing(env):
    ad, src, _, _ = env
    ad.get_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 10))
    n = len(src.calls)
    r = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="none")
    assert len(src.calls) == n  # 不访问网络
    assert r.tasks == [] and len(ad.list_tasks()) == 1  # 只有前面 wait 留下的那一个
    assert len(r.bars) == len(pd.bdate_range("2024-01-02", "2024-01-10"))
    assert r.missing == [(date(2024, 1, 11), date(2024, 1, 31))]


def test_fetch_background_returns_local_now_and_downloads_missing_later(env):
    ad, src, _, _ = env
    src.delay = 0.1
    ad.get_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 10))
    r = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="background")
    assert len(r.bars) == len(pd.bdate_range("2024-01-02", "2024-01-10"))  # 立即返回本地已有的
    assert r.missing == [(date(2024, 1, 11), date(2024, 1, 31))]
    assert len(r.tasks) == 1 and r.tasks[0].state in ("queued", "running")
    _wait_tasks(ad, r)
    full = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="none")
    assert full.missing == [] and len(full.bars) == len(pd.bdate_range("2024-01-02", "2024-01-31"))


def test_fetch_background_does_not_block_on_slow_source(env):
    ad, src, _, _ = env
    ad.get_stock(SYM)  # 先把股票列表取好
    src.delay = 0.5
    t0 = pd.Timestamp.now()
    r = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="background")
    assert (pd.Timestamp.now() - t0).total_seconds() < 0.3
    assert len(r.bars) == 0 and r.missing and len(r.tasks) == 1
    ad.cancel_task(r.tasks[0].id)


def test_fetch_wait_has_no_missing_and_no_tasks(env):
    ad, _, _, _ = env
    r = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="wait")
    assert r.missing == [] and r.tasks == [] and len(r.bars) > 0


def test_fetch_wait_propagates_source_error(env):
    ad, src, _, _ = env
    src.fail_next["fetch_daily_bars"] = 1
    with pytest.raises(SourceError):
        ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="wait")


def test_fetch_invalid_value_and_range_too_large_checked_before_network(env):
    ad, src, _, _ = env
    with pytest.raises(ValueError):
        ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="later")
    small = Adapter(Database(":memory:"), Settings(retries=0, request_interval=0, max_fetch_requests=1),
                    sources=FakeSource(stocks=list(STOCKS)), now=lambda: CLOCK0)
    with pytest.raises(RangeTooLargeError):
        small.read_minute_bars(SYM, 5, date(2024, 1, 1), date(2024, 2, 29), fetch="background")
    small.close()


def test_task_lookup_and_cancel(env):
    ad, src, _, _ = env
    src.delay = 0.2
    r = ad.read_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31), fetch="background")
    tid = r.tasks[0].id
    assert ad.get_task(tid).id == tid and [t.id for t in ad.list_tasks()] == [tid]
    assert ad.cancel_task(tid).state in ("queued", "running", "cancelled")
    assert ad.get_task(999) is None and ad.cancel_task(999) is None


# ---- 与补全共用下载服务 ----


def test_shared_sync_is_not_closed_and_user_tasks_listed_only():
    from quantlab.datasource import DataSources
    from quantlab.db import UNKNOWN_SOURCE
    from quantlab.sync import SyncService

    db = Database(":memory:")
    src = FakeSource(stocks=list(STOCKS), daily={SYM: daily_df()})
    settings = Settings(retries=0, request_interval=0, max_fetch_requests=1000, backfill_extra_interval=0)
    sources = DataSources(settings, plugins=[src], now=lambda: CLOCK0, state=db)
    sync = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
    ad = Adapter(db, settings, sources=sources, now=lambda: CLOCK0, sync=sync)
    try:
        sync.set_backfill_paused(True)
        bf = sync.submit(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31), priority="backfill")
        assert ad.list_tasks() == []  # 补全任务不在其中
        assert ad.get_task(bf.id) is None and ad.cancel_task(bf.id) is None
        assert sync.get(bf.id).state == "queued"  # 没被取消
        r = ad.read_daily_bars(SYM, date(2024, 2, 1), date(2024, 2, 29), fetch="background")
        assert r.tasks[0].priority == "user"
        assert [t.id for t in ad.list_tasks()] == [r.tasks[0].id]
        sync.wait(r.tasks[0].id, timeout=5)
        ad.close()
        assert src.closed is False  # 不关闭共用的数据源
        sync.set_backfill_paused(False)
        assert sync.wait(bf.id, timeout=5).state == "done"  # sync 仍可用
    finally:
        sync.close()
        sources.close()
        db.close()
