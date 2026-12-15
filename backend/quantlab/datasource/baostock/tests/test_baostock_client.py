import sys
import types
from datetime import date

import pandas as pd
import pytest

from quantlab.datasource.baostock import BaostockClient, create
from quantlab.datasource import SourceRefusedError, SourceUnavailableError
from quantlab.models import (
    ADJ_FACTOR_COLUMNS,
    DAILY_BAR_COLUMNS,
    DAILY_STATUS_COLUMNS,
    TRADE_CALENDAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
)

SYM = "600000.SH"


class ResultSet:
    """模拟 BaoStock 的结果集;故意不提供 get_data(其在新版 pandas 上会报错)。"""

    def __init__(self, fields, rows, error_code="0", error_msg="success"):
        self.fields = fields
        self._rows = rows
        self._i = -1
        self.error_code = error_code
        self.error_msg = error_msg

    def next(self):
        self._i += 1
        return self._i < len(self._rows)

    def get_row_data(self):
        return self._rows[self._i]


class StubBaostock(types.ModuleType):
    def __init__(self):
        super().__init__("baostock")
        self.calls: list[tuple] = []
        self.login_count = 0
        self.logout_count = 0
        self.login_error = "0"
        self.responses: dict[str, list] = {}  # func -> 依次返回的 ResultSet 队列

    def login(self):
        self.login_count += 1
        self.calls.append(("login",))
        return types.SimpleNamespace(error_code=self.login_error, error_msg="login msg")

    def logout(self):
        self.logout_count += 1
        self.calls.append(("logout",))

    def _answer(self, name, kwargs):
        self.calls.append((name, kwargs))
        queue = self.responses[name]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def query_history_k_data_plus(self, **kw):
        return self._answer("query_history_k_data_plus", kw)

    def query_adjust_factor(self, **kw):
        return self._answer("query_adjust_factor", kw)

    def query_stock_basic(self, **kw):
        return self._answer("query_stock_basic", kw)

    def query_trade_dates(self, **kw):
        return self._answer("query_trade_dates", kw)


@pytest.fixture
def stub(monkeypatch):
    s = StubBaostock()
    monkeypatch.setitem(sys.modules, "baostock", s)
    return s


DAILY_FIELDS = ["date", "code", "open", "high", "low", "close", "volume", "amount", "turn", "tradestatus"]


def daily_rs(rows):
    return ResultSet(DAILY_FIELDS, rows)


def make_source():
    return BaostockClient()


def test_creation_requires_neither_sdk_nor_network(monkeypatch):
    monkeypatch.setitem(sys.modules, "baostock", None)  # 模拟未安装
    client = make_source()
    client.close()  # 没有登录过,关闭安全
    with pytest.raises(ImportError):  # 真正请求时才需要 SDK
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))


# --------------------------------------------------------------------- 日 K
def test_daily_bars_mapping_and_suspension_filter(stub):
    stub.responses["query_history_k_data_plus"] = [
        daily_rs(
            [
                ["2024-01-02", "sh.600000", "6.6300", "6.6500", "6.6000", "6.6000", "22066700", "146066304.0000", "0.075200", "1"],
                ["2024-01-03", "sh.600000", "6.6000", "6.6000", "6.6000", "6.6000", "0", "0.0000", "", "0"],  # 停牌
                ["2024-01-04", "sh.600000", "6.6400", "6.6700", "6.5500", "6.6200", "28885978", "190580610.0000", "0.098400", "1"],
            ]
        )
    ]
    df = make_source().fetch_daily_bars("sh.600000", date(2024, 1, 1), date(2024, 1, 31))
    assert list(df.columns) == DAILY_BAR_COLUMNS
    assert len(df) == 2
    assert list(df["trade_date"].dt.strftime("%Y-%m-%d")) == ["2024-01-02", "2024-01-04"]
    assert (df["symbol"] == SYM).all()
    first = df.iloc[0]
    assert (first["open"], first["high"], first["low"], first["close"]) == (6.63, 6.65, 6.60, 6.60)
    assert first["volume"] == 22066700.0 and first["amount"] == 146066304.0
    assert first["turnover"] == pytest.approx(0.0752)

    _, kw = [c for c in stub.calls if c[0] == "query_history_k_data_plus"][0]
    assert kw["code"] == "sh.600000"
    assert kw["frequency"] == "d" and kw["adjustflag"] == "3"  # 不复权
    assert kw["start_date"] == "2024-01-01" and kw["end_date"] == "2024-01-31"


def test_daily_bars_empty_result(stub):
    stub.responses["query_history_k_data_plus"] = [daily_rs([])]
    df = make_source().fetch_daily_bars(SYM, date(2024, 1, 6), date(2024, 1, 7))
    assert df.empty and list(df.columns) == DAILY_BAR_COLUMNS


def test_large_result_set_is_fully_fetched(stub):
    rows = [
        [d.strftime("%Y-%m-%d"), "sz.000001", "1", "2", "1", "1.5", "100", "150", "0.1", "1"]
        for d in pd.bdate_range("2000-01-03", periods=6000)
    ]
    stub.responses["query_history_k_data_plus"] = [daily_rs(rows)]
    df = make_source().fetch_daily_bars("000001", date(2000, 1, 1), date(2030, 1, 1))
    assert len(df) == 6000


# --------------------------------------------------------------------- 分钟 K
MINUTE_FIELDS = ["date", "time", "code", "open", "high", "low", "close", "volume", "amount"]


def test_minute_bars_time_is_bar_end_time(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(
            MINUTE_FIELDS,
            [
                ["2024-01-02", "20240102093500000", "sh.600000", "6.63", "6.64", "6.61", "6.62", "1902300", "12603192.0"],
                ["2024-01-02", "20240102094000000", "sh.600000", "6.61", "6.63", "6.61", "6.63", "692800", "4584196.0"],
            ],
        )
    ]
    df = make_source().fetch_minute_bars(SYM, 5, date(2024, 1, 2), date(2024, 1, 2))
    assert list(df.columns) == MINUTE_BAR_COLUMNS
    assert list(df["bar_time"]) == [pd.Timestamp("2024-01-02 09:35:00"), pd.Timestamp("2024-01-02 09:40:00")]
    assert (df["freq"] == 5).all() and (df["symbol"] == SYM).all()
    assert df.iloc[0]["volume"] == 1902300.0
    _, kw = [c for c in stub.calls if c[0] == "query_history_k_data_plus"][0]
    assert kw["frequency"] == "5" and kw["adjustflag"] == "3"


@pytest.mark.parametrize("freq", [15, 30, 60])
def test_minute_bars_other_freqs_pass_frequency(stub, freq):
    stub.responses["query_history_k_data_plus"] = [ResultSet(MINUTE_FIELDS, [])]
    df = make_source().fetch_minute_bars(SYM, freq, date(2024, 1, 2), date(2024, 1, 2))
    assert df.empty
    assert stub.calls[-1][1]["frequency"] == str(freq)


# ------------------------------------------------------------------- 复权因子
def test_adj_factors_mapping(stub):
    stub.responses["query_adjust_factor"] = [
        ResultSet(
            ["code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"],
            [
                ["sh.600000", "2023-07-21", "0.893976", "11.949786", "11.949786"],
                ["sh.600000", "2024-07-18", "0.926782", "12.388310", "12.388310"],
            ],
        )
    ]
    df = make_source().fetch_adj_factors("600000")
    assert list(df.columns) == ADJ_FACTOR_COLUMNS
    assert list(df["factor"]) == [11.949786, 12.388310]
    assert list(df["ex_date"].dt.strftime("%Y-%m-%d")) == ["2023-07-21", "2024-07-18"]
    assert (df["symbol"] == SYM).all()


def test_adj_factors_empty(stub):
    stub.responses["query_adjust_factor"] = [
        ResultSet(["code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"], [])
    ]
    df = make_source().fetch_adj_factors(SYM)
    assert df.empty and list(df.columns) == ADJ_FACTOR_COLUMNS


# --------------------------------------------------------------------- 股票列表
def test_list_stocks_filters_and_maps(stub):
    fields = ["code", "code_name", "ipoDate", "outDate", "type", "status"]
    stub.responses["query_stock_basic"] = [
        ResultSet(
            fields,
            [
                ["sh.000001", "上证综合指数", "1991-07-15", "", "2", "1"],  # 指数
                ["sh.600000", "浦发银行", "1999-11-10", "", "1", "1"],
                ["sh.600001", "邯郸钢铁", "1998-01-22", "2009-12-29", "1", "0"],  # 退市
                ["sz.300750", "宁德时代", "2018-06-11", "", "1", "1"],
                ["sh.900901", "某B股", "1992-01-01", "", "1", "1"],  # B 股
                ["sz.200011", "某B股", "1992-01-01", "", "1", "1"],  # B 股
                ["sh.510050", "50ETF", "2005-02-23", "", "5", "1"],  # ETF
                ["sz.127001", "某转债", "2020-01-01", "", "4", "1"],  # 可转债
                ["sz.000002", "万科A", "", "", "1", "1"],  # 日期为空
            ],
        )
    ]
    stocks = {s.symbol: s for s in make_source().list_stocks()}
    assert set(stocks) == {"600000.SH", "600001.SH", "300750.SZ", "000002.SZ"}
    assert stocks["600000.SH"].name == "浦发银行"
    assert stocks["600000.SH"].exchange == "SH" and stocks["600000.SH"].status == "L"
    assert stocks["600000.SH"].list_date == date(1999, 11, 10)
    assert stocks["600000.SH"].delist_date is None
    assert stocks["600001.SH"].status == "D"
    assert stocks["600001.SH"].delist_date == date(2009, 12, 29)
    assert stocks["000002.SZ"].list_date is None


# ------------------------------------------------------------ 北交所 / 会话
def test_bj_symbol_rejected_without_sdk_call(stub):
    client = make_source()
    for call in (
        lambda: client.fetch_daily_bars("920000.BJ", date(2024, 1, 1), date(2024, 1, 2)),
        lambda: client.fetch_minute_bars("920000.BJ", 5, date(2024, 1, 1), date(2024, 1, 2)),
        lambda: client.fetch_adj_factors("920000.BJ"),
    ):
        with pytest.raises(ValueError):
            call()
    assert stub.calls == []


def test_login_once_then_logout_on_close(stub):
    stub.responses["query_history_k_data_plus"] = [daily_rs([])]
    client = make_source()
    for _ in range(3):
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))
    assert stub.login_count == 1 and stub.logout_count == 0
    client.close()
    assert stub.logout_count == 1
    client.close()  # 重复关闭安全
    assert stub.logout_count == 1


def test_relogin_on_next_call_after_session_error(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(DAILY_FIELDS, [], error_code="10001001", error_msg="用户未登录"),
        daily_rs(
            [["2024-01-02", "sh.600000", "6.63", "6.65", "6.60", "6.60", "100", "660", "0.1", "1"]]
        ),
    ]
    client = make_source()
    client.min_login_interval = 0  # 这里只验证会话失效后会重新登录;登录间隔另有测试
    with pytest.raises(RuntimeError, match="10001001"):
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 5))
    df = client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 5))
    assert len(df) == 1
    assert stub.login_count == 2  # 会话失效后下次调用自动重新登录


def test_relogin_blocked_until_min_login_interval_passes(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(DAILY_FIELDS, [], error_code="10001001", error_msg="网络接收错误"),
        daily_rs([]),
    ]
    now = {"t": 1000.0}
    client = make_source()
    client._clock = lambda: now["t"]
    with pytest.raises(RuntimeError):
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 5))
    assert stub.login_count == 1
    now["t"] += 299
    with pytest.raises(SourceUnavailableError):  # 距上次登录不足 5 分钟:不联网
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 5))
    assert stub.login_count == 1
    now["t"] += 2
    client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 5))
    assert stub.login_count == 2


def test_failed_login_also_counts_toward_login_interval(stub):
    stub.login_error = "10001"
    client = make_source()
    with pytest.raises(RuntimeError, match="登录失败"):
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))
    with pytest.raises(SourceUnavailableError):
        client.fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))
    assert stub.login_count == 1


def test_idle_session_is_logged_out_automatically(stub):
    import time

    stub.responses["query_history_k_data_plus"] = [daily_rs([])]
    client = make_source()
    client.idle_logout = 0.1
    client.min_login_interval = 0
    client.fetch("daily_bars", symbol=SYM, start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert stub.login_count == 1 and stub.logout_count == 0
    time.sleep(0.5)
    assert stub.logout_count == 1  # 空闲超时自动登出
    client.fetch("daily_bars", symbol=SYM, start=date(2024, 1, 1), end=date(2024, 1, 2))
    assert stub.login_count == 2  # 下次使用再登录
    client.close()
    assert stub.logout_count == 2


def test_login_failure_raises(stub):
    stub.login_error = "10001"
    with pytest.raises(RuntimeError, match="登录失败"):
        make_source().fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))


def test_blacklist_login_raises_refused(stub):
    stub.login_error = "10001011"
    with pytest.raises(SourceRefusedError, match="10001011"):
        make_source().fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))


def test_blacklist_query_error_raises_refused(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(DAILY_FIELDS, [], error_code="10001011", error_msg="黑名单用户")
    ]
    with pytest.raises(SourceRefusedError):
        make_source().fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))


def test_query_error_raises(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(DAILY_FIELDS, [], error_code="10004012", error_msg="请求数据类型不正确")
    ]
    with pytest.raises(RuntimeError, match="10004012"):
        make_source().fetch_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 2))


# ============================================================ 联网测试(默认跳过)
@pytest.fixture(scope="module")
def live():
    src = BaostockClient()
    yield src
    src.close()


STATUS_FIELDS = ["date", "code", "tradestatus", "isST", "peTTM", "pbMRQ", "psTTM", "pcfNcfTTM"]


def test_trade_calendar_mapping(stub):
    stub.responses["query_trade_dates"] = [
        ResultSet(["calendar_date", "is_trading_day"], [["2024-01-01", "0"], ["2024-01-02", "1"]])
    ]
    df = make_source().fetch("trade_calendar")
    assert list(df.columns) == TRADE_CALENDAR_COLUMNS
    assert list(df["is_trading"]) == [False, True]
    assert list(df["trade_date"].dt.strftime("%Y-%m-%d")) == ["2024-01-01", "2024-01-02"]
    _, kw = [c for c in stub.calls if c[0] == "query_trade_dates"][0]
    assert kw["start_date"] == "1990-12-19"


def test_daily_status_mapping_keeps_suspended_days(stub):
    stub.responses["query_history_k_data_plus"] = [
        ResultSet(
            STATUS_FIELDS,
            [
                ["2024-01-02", "sh.600000", "1", "0", "5.1", "0.5", "1.2", "3.3"],
                ["2024-01-03", "sh.600000", "0", "1", "", "", "", ""],  # 停牌且 ST,估值为空
            ],
        )
    ]
    df = make_source().fetch("daily_status", symbol=SYM, start=date(2024, 1, 1), end=date(2024, 1, 31))
    assert list(df.columns) == DAILY_STATUS_COLUMNS
    assert len(df) == 2  # 停牌日也返回
    assert list(df["is_st"]) == [False, True]
    assert list(df["trade_status"]) == [True, False]
    assert df.iloc[0]["pe_ttm"] == 5.1 and df.iloc[0]["pcf_ttm"] == 3.3
    assert pd.isna(df.iloc[1]["pe_ttm"])
    assert (df["symbol"] == SYM).all()
    _, kw = [c for c in stub.calls if c[0] == "query_history_k_data_plus"][0]
    assert kw["frequency"] == "d" and kw["adjustflag"] == "3"
    assert "isST" in kw["fields"] and "peTTM" in kw["fields"]


def test_daily_status_rejects_bj(stub):
    with pytest.raises(ValueError):
        make_source().fetch("daily_status", symbol="920000.BJ", start=date(2024, 1, 1), end=date(2024, 1, 2))


def test_plugin_declares_capabilities_and_limits():
    from datetime import date

    src = create()
    assert src.name == "baostock"
    caps = {c.dataset: c for c in src.capabilities}
    assert set(caps) == {
        "stock_list", "trade_calendar", "daily_bars", "daily_status", "minute_bars", "adj_factors"
    }
    assert caps["daily_bars"].bulk_bars == 10000 and caps["daily_status"].bulk_bars == 10000
    assert caps["daily_status"].max_bars == 250 and caps["daily_status"].since == date(1990, 12, 19)
    assert caps["daily_bars"].max_bars == 250 and caps["daily_bars"].since == date(1990, 12, 19)
    assert caps["daily_bars"].span_days() == 350
    assert [caps["minute_bars"].span_days(f) for f in (5, 15, 30, 60)] == [5, 15, 31, 62]
    assert caps["minute_bars"].freqs == (5, 15, 30, 60)
    assert caps["minute_bars"].since == date(2020, 1, 2) and caps["minute_bars"].max_bars == 250
    lim = src.limits
    assert (lim.request_interval, lim.request_jitter, lim.retries, lim.retry_wait) == (2.0, 1.0, 2, 5.0)
    assert (lim.cooldown_minutes, lim.max_cooldown_minutes) == (720, 4320)
    assert (lim.per_minute, lim.per_day) == (30, 2000)
    assert src.min_login_interval == 300 and src.idle_logout == 900
    with pytest.raises(ValueError):
        src.fetch("news")


@pytest.mark.network
def test_live_daily_bars(live):
    df = live.fetch_daily_bars(SYM, date(2024, 1, 2), date(2024, 1, 12))
    assert len(df) == 9
    assert df.iloc[0]["close"] == pytest.approx(6.60)
    assert df.iloc[0]["volume"] == pytest.approx(22066700, rel=0.01)  # 单位:股


@pytest.mark.network
@pytest.mark.parametrize("freq,per_day", [(5, 48), (15, 16), (30, 8), (60, 4)])
def test_live_minute_bars_count_and_time(live, freq, per_day):
    df = live.fetch_minute_bars(SYM, freq, date(2024, 1, 2), date(2024, 1, 3))
    assert len(df) == per_day * 2
    first_day = df[df["bar_time"].dt.date == date(2024, 1, 2)]
    expected_first = {5: "09:35", 15: "09:45", 30: "10:00", 60: "10:30"}[freq]
    assert first_day["bar_time"].iloc[0].strftime("%H:%M") == expected_first
    assert first_day["bar_time"].iloc[-1].strftime("%H:%M") == "15:00"


@pytest.mark.network
def test_live_minute_bars_before_2020_is_empty(live):
    assert live.fetch_minute_bars(SYM, 5, date(2015, 1, 5), date(2015, 1, 9)).empty


@pytest.mark.network
def test_live_adj_factors_and_hfq_matches_baostock(live):
    import baostock as bs

    factors = live.fetch_adj_factors(SYM)
    assert pd.Timestamp("2024-07-18") in set(factors["ex_date"])
    row = factors[factors["ex_date"] == pd.Timestamp("2024-07-18")].iloc[0]
    assert row["factor"] == pytest.approx(12.388310, rel=1e-6)

    raw = live.fetch_daily_bars(SYM, date(2024, 7, 15), date(2024, 7, 22))
    lg = bs.login()
    assert lg.error_code == "0"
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
    steps = factors.sort_values("ex_date")
    for _, r in raw.iterrows():
        f = steps[steps["ex_date"] <= r["trade_date"]]["factor"].iloc[-1]
        assert r["close"] * f == pytest.approx(ref[r["trade_date"]], rel=1e-3)


@pytest.mark.network
def test_live_list_stocks(live):
    live.close()  # 上一个测试直接用 SDK 登录并登出过,SDK 会话是进程全局的,这里重新登录
    stocks = {s.symbol: s for s in live.list_stocks()}
    assert sum(1 for s in stocks.values() if s.status == "L") > 4500
    assert any(s.status == "D" for s in stocks.values())
    assert stocks["600000.SH"].list_date == date(1999, 11, 10)
    assert not any(s.exchange == "BJ" for s in stocks.values())
