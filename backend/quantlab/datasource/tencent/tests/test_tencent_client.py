import sys
import types
from datetime import date

import pandas as pd
import pytest

from quantlab.datasource.tencent import TencentSource, create
from quantlab.models import DAILY_BAR_COLUMNS, validate_daily_bars


class FakeAk(types.ModuleType):
    def __init__(self):
        super().__init__("akshare")
        self.calls = []

    def stock_zh_a_hist_tx(self, symbol, start_date="19000101", end_date="20500101", adjust=""):
        self.calls.append((symbol, start_date, end_date, adjust))
        return pd.DataFrame(
            {
                "date": ["2024-01-02", "2024-01-03", "2024-01-04"],
                "open": [6.63, 6.59, 6.64],
                "close": [6.60, 6.64, 6.62],
                "high": [6.65, 6.65, 6.67],
                "low": [6.60, 6.59, 6.55],
                "volume": [22066700.0, 0.0, 28886000.0],  # 中间一天停牌
                "turnover": [0.0008, 0.0, 0.0010],
                "amount": [146066300.0, 0.0, 190580600.0],
            }
        )


@pytest.fixture
def ak(monkeypatch):
    f = FakeAk()
    monkeypatch.setitem(sys.modules, "akshare", f)
    return f


def test_daily_bars_mapping_and_suspension_filter(ak):
    df = create().fetch("daily_bars", symbol="sh.600000", start=date(2024, 1, 2), end=date(2024, 1, 4))
    assert ak.calls == [("sh600000", "20240102", "20240104", "")]
    assert list(df.columns) == DAILY_BAR_COLUMNS
    assert df["symbol"].unique().tolist() == ["600000.SH"]
    assert [d.strftime("%m-%d") for d in df["trade_date"]] == ["01-02", "01-04"]  # 停牌日被丢弃
    assert df["close"].tolist() == [6.60, 6.62]
    assert df["volume"].tolist() == [22066700.0, 28886000.0]
    assert df["turnover"].isna().all()  # 腾讯换手率精度不够,不提供
    pd.testing.assert_frame_equal(df, validate_daily_bars(df))


def test_shenzhen_code_and_unsupported(ak):
    src = create()
    src.fetch("daily_bars", symbol="000001.SZ", start=date(2024, 1, 2), end=date(2024, 1, 4))
    assert ak.calls[0][0] == "sz000001"
    for dataset in ("minute_bars", "adj_factors", "stock_list"):
        with pytest.raises(ValueError):
            src.fetch(dataset, symbol="600000.SH")
    with pytest.raises(ValueError):
        src.fetch("daily_bars", symbol="920000.BJ", start=date(2024, 1, 2), end=date(2024, 1, 4))


def test_capabilities_and_limits():
    src = create()
    assert src.name == "tencent"
    assert [(c.dataset, c.max_bars, c.since) for c in src.capabilities] == [("daily_bars", 250, None)]
    assert src.capabilities[0].span_days() == 350
    lim = src.limits
    assert (lim.request_interval, lim.request_jitter, lim.retries, lim.retry_wait) == (3.0, 1.0, 2, 5.0)
    assert (lim.cooldown_minutes, lim.max_cooldown_minutes, lim.per_minute, lim.per_day) == (60, 720, 20, 15000)


def test_create_and_close_need_no_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "akshare", None)  # 模拟未安装
    src = create()
    src.close()
    with pytest.raises(ImportError):
        src.fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 2), end=date(2024, 1, 4))


@pytest.mark.network
def test_live_daily_bars_match_baostock_values():
    df = TencentSource().fetch("daily_bars", symbol="600000.SH", start=date(2024, 1, 2), end=date(2024, 1, 5))
    assert len(df) == 4
    assert df.iloc[0]["close"] == pytest.approx(6.60)
    assert df.iloc[0]["volume"] == pytest.approx(22066700, rel=0.001)
    assert df.iloc[0]["amount"] == pytest.approx(146066300, rel=0.001)
