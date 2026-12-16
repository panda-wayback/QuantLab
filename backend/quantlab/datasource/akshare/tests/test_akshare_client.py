import sys
import types
from datetime import date

import pandas as pd
import pytest

from quantlab.datasource.akshare import AkshareSource, create
from quantlab.models import (
    DAILY_BAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
    validate_adj_factors,
    validate_daily_bars,
    validate_minute_bars,
)


class FakeAk(types.ModuleType):
    """新版 AKShare 的接口名是 stock_zh_a_hist_sina / stock_zh_a_hist_min_sina,旧版是
    stock_zh_a_daily / stock_zh_a_minute;模块里只放其中一套,像真实的 AKShare 那样。"""

    def __init__(self, new: bool):
        super().__init__("akshare")
        self.calls = []
        daily, minute = (
            ("stock_zh_a_hist_sina", "stock_zh_a_hist_min_sina")
            if new
            else ("stock_zh_a_daily", "stock_zh_a_minute")
        )
        setattr(self, "calendar_trade_date_hist_sina" if new else "tool_trade_date_hist_sina", self._calendar)
        setattr(self, daily, self._daily)
        setattr(self, minute, self._minute)

    def _calendar(self):
        self.calls.append(("calendar",))
        return pd.DataFrame({"trade_date": ["2024-01-02", "2024-01-03", "2024-01-05"]})

    def _daily(self, symbol, start_date="19900101", end_date="21000118", adjust=""):
        self.calls.append((symbol, start_date, end_date, adjust))
        if adjust == "hfq-factor":
            return pd.DataFrame(
                {
                    "date": pd.to_datetime(["2026-07-16", "2024-07-18", "1999-11-10", "1900-01-01"]),
                    "hfq_factor": ["17.39", "16.11", "1.0", "1.0"],
                }
            )
        return pd.DataFrame(
            {
                "date": ["2026-12-09", "2026-12-10", "2026-12-11"],
                "open": [10.32, 10.34, 10.42],
                "high": [10.34, 10.35, 10.43],
                "low": [10.12, 10.19, 10.24],
                "close": [10.32, 10.27, 10.38],
                "volume": [46473748.0, 0.0, 66600903.0],  # 中间一天停牌
                "amount": [477143022.0, 0.0, 689746246.0],
                "outstanding_share": 3.33e10,
                "turnover": [0.001395, 0.0, 0.002],
            }
        )

    def _minute(self, symbol, period="1", adjust=""):
        self.calls.append((symbol, period, adjust))
        return pd.DataFrame(
            {
                "day": [
                    "2026-12-09 14:55:00",
                    "2026-12-10 09:35:00",
                    "2026-12-11 15:00:00",
                ],
                "open": ["10.0", "10.1", "10.2"],
                "high": ["10.5", "10.5", "10.5"],
                "low": ["9.5", "9.5", "9.5"],
                "close": ["10.1", "10.2", "10.3"],
                "volume": ["1000", "2000", "3000"],
            }
        )


@pytest.fixture(params=[True, False], ids=["new_api", "old_api"])
def ak(request, monkeypatch):
    fake = FakeAk(new=request.param)
    monkeypatch.setitem(sys.modules, "akshare", fake)
    return fake


def test_daily_conversion_turnover_percent_and_suspension_dropped(ak):
    df = create().fetch("daily_bars", symbol="600000.SH", start=date(2026, 12, 9), end=date(2026, 12, 11))
    assert ak.calls == [("sh600000", "20261209", "20261211", "")]
    assert list(df.columns) == DAILY_BAR_COLUMNS
    assert [d.strftime("%m-%d") for d in df["trade_date"]] == ["12-09", "12-11"]
    assert df["turnover"].round(4).tolist() == [0.1395, 0.2]
    assert df["volume"].tolist() == [46473748.0, 66600903.0]
    pd.testing.assert_frame_equal(df, validate_daily_bars(df))


def test_adj_factors_conversion_drops_placeholder_row(ak):
    df = create().fetch("adj_factors", symbol="600000")
    assert ak.calls == [("sh600000", "19900101", "21000118", "hfq-factor")] or ak.calls[0][3] == "hfq-factor"
    assert [d.strftime("%Y-%m-%d") for d in df["ex_date"]] == ["1999-11-10", "2024-07-18", "2026-07-16"]
    assert df["factor"].tolist() == [1.0, 16.11, 17.39]
    pd.testing.assert_frame_equal(df, validate_adj_factors(df))


def test_minute_filtered_by_date_and_amount_missing(ak):
    df = create().fetch("minute_bars", symbol="000001.SZ", freq=30, start=date(2026, 12, 10), end=date(2026, 12, 11))
    assert ak.calls == [("sz000001", "30", "")]
    assert list(df.columns) == MINUTE_BAR_COLUMNS
    assert [t.strftime("%d %H:%M") for t in df["bar_time"]] == ["10 09:35", "11 15:00"]
    assert df["amount"].isna().all() and df["freq"].unique().tolist() == [30]
    pd.testing.assert_frame_equal(df, validate_minute_bars(df))


def test_trade_calendar_fills_non_trading_days(ak):
    from quantlab.models import TRADE_CALENDAR_COLUMNS

    df = create().fetch("trade_calendar")
    assert list(df.columns) == TRADE_CALENDAR_COLUMNS
    assert list(df["trade_date"].dt.strftime("%Y-%m-%d")) == [
        "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"
    ]
    assert list(df["is_trading"]) == [True, True, False, True]


def test_unsupported_dataset_and_bj_symbol(ak):
    src = create()
    with pytest.raises(ValueError):
        src.fetch("stock_list")
    with pytest.raises(ValueError):
        src.fetch("daily_status", symbol="600000.SH", start=date(2026, 1, 1), end=date(2026, 1, 2))
    with pytest.raises(ValueError):
        src.fetch("daily_bars", symbol="920000.BJ", start=date(2026, 1, 1), end=date(2026, 1, 2))


def test_capabilities_and_limits():
    src = create()
    assert src.name == "akshare"
    daily = [c for c in src.capabilities if c.dataset == "daily_bars"]
    assert len(daily) == 1 and daily[0].max_bars == 250 and daily[0].since is None
    assert daily[0].bulk_bars == 10000
    assert any(c.dataset == "trade_calendar" for c in src.capabilities)
    assert not any(c.dataset == "daily_status" for c in src.capabilities)
    assert any(c.dataset == "adj_factors" for c in src.capabilities)
    minute = [c for c in src.capabilities if c.dataset == "minute_bars"]
    assert len(minute) == 1 and minute[0].freqs == (5,) and minute[0].recent_days == 50
    assert not any(c.dataset == "stock_list" for c in src.capabilities)
    lim = src.limits
    assert (lim.request_interval, lim.request_jitter, lim.retries, lim.retry_wait) == (3.0, 1.0, 2, 5.0)
    assert (lim.cooldown_minutes, lim.max_cooldown_minutes, lim.per_minute, lim.per_day) == (60, 720, 20, 15000)


def test_create_and_close_need_no_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "akshare", None)  # 模拟未安装
    src = create()
    src.close()
    with pytest.raises(ImportError):
        src.fetch("adj_factors", symbol="600000")


@pytest.mark.network
def test_live_daily_and_factors_match_database_style():
    src = AkshareSource()
    df = src.fetch("daily_bars", symbol="600000.SH", start=date(2024, 7, 15), end=date(2024, 7, 22))
    assert len(df) == 6 and (df["high"] >= df["low"]).all()
    f = src.fetch("adj_factors", symbol="600000.SH")
    assert len(f) > 10 and (f["factor"] >= 1).all()
