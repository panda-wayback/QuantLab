import pandas as pd
import pytest

from quantlab.models import (
    ADJ_FACTOR_COLUMNS,
    DAILY_BAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
    MINUTE_FREQS,
    InvalidFreqError,
    InvalidSymbolError,
    MissingColumnError,
    StockInfo,
    empty_adj_factors,
    empty_daily_bars,
    empty_minute_bars,
    normalize_symbol,
    split_symbol,
    validate_adj_factors,
    validate_daily_bars,
    validate_minute_bars,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("600000", "600000.SH"),
        ("sh.600000", "600000.SH"),
        ("sh600000", "600000.SH"),
        ("SH600000", "600000.SH"),
        ("600000.sh", "600000.SH"),
        (" 000001 ", "000001.SZ"),
        ("sz.300750", "300750.SZ"),
        ("200001", "200001.SZ"),
        ("688981", "688981.SH"),
        ("900901", "900901.SH"),
        ("920000", "920000.BJ"),
        ("830799", "830799.BJ"),
        ("430047", "430047.BJ"),
    ],
)
def test_normalize_symbol(raw, expected):
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "12345", "1234567", "500000", "XX.600000", None, 600000])
def test_normalize_symbol_invalid(raw):
    with pytest.raises(InvalidSymbolError):
        normalize_symbol(raw)


def test_split_symbol():
    assert split_symbol("sz000001") == ("000001", "SZ")
    assert split_symbol("920000") == ("920000", "BJ")


def _raw_daily():
    return pd.DataFrame(
        {
            "symbol": ["600000.SH"] * 3,
            "trade_date": ["2024-01-03", "2024-01-02", "2024-01-02"],
            "open": ["1", "2", "3"],
            "high": [1, 2, 3],
            "low": [1, 2, "x"],
            "close": [1, 2, 3],
            "volume": [10, 20, 30],
            "amount": [100, 200, 300],
        }
    )


def test_validate_daily_bars_dedup_sort_types():
    raw = _raw_daily()
    before = raw.copy()
    out = validate_daily_bars(raw)
    assert list(out.columns) == DAILY_BAR_COLUMNS
    assert len(out) == 2
    assert out["trade_date"].is_monotonic_increasing
    assert str(out["trade_date"].dtype).startswith("datetime64")
    assert all(out[c].dtype == "float64" for c in DAILY_BAR_COLUMNS[2:])
    assert out.loc[0, "open"] == 3.0  # 重复日期保留最后一条
    assert pd.isna(out.loc[0, "low"])  # 无法转换的值变 NaN
    assert out["turnover"].isna().all()  # 缺 turnover 补 NaN
    pd.testing.assert_frame_equal(raw, before)  # 不修改入参


def test_validate_daily_bars_normalizes_time_part():
    df = _raw_daily().iloc[:1].copy()
    df["trade_date"] = "2024-01-03 15:00:00"
    assert validate_daily_bars(df).loc[0, "trade_date"] == pd.Timestamp("2024-01-03")


def test_validate_daily_bars_missing_column():
    with pytest.raises(MissingColumnError):
        validate_daily_bars(_raw_daily().drop(columns=["close"]))


def _raw_minute(freq=5):
    return pd.DataFrame(
        {
            "symbol": ["600000.SH"] * 3,
            "freq": [freq] * 3,
            "bar_time": ["2024-01-02 09:40:00", "2024-01-02 09:35:00", "2024-01-02 09:35:00"],
            "open": [1, 2, 3],
            "high": [1, 2, 3],
            "low": [1, 2, 3],
            "close": [1, 2, 3],
            "volume": [10, 20, 30],
            "amount": [100, 200, 300],
        }
    )


def test_validate_minute_bars():
    out = validate_minute_bars(_raw_minute())
    assert list(out.columns) == MINUTE_BAR_COLUMNS
    assert len(out) == 2
    assert out["bar_time"].is_monotonic_increasing
    assert out["bar_time"].iloc[0] == pd.Timestamp("2024-01-02 09:35:00")
    assert out["freq"].dtype == "int64"
    assert out.loc[0, "open"] == 3.0


@pytest.mark.parametrize("freq", [1, 3, 120, 0])
def test_validate_minute_bars_invalid_freq(freq):
    with pytest.raises(InvalidFreqError):
        validate_minute_bars(_raw_minute(freq))


def test_all_supported_freqs_accepted():
    for f in MINUTE_FREQS:
        assert len(validate_minute_bars(_raw_minute(f))) == 2


def test_validate_minute_bars_missing_column():
    with pytest.raises(MissingColumnError):
        validate_minute_bars(_raw_minute().drop(columns=["freq"]))


def test_validate_adj_factors():
    df = pd.DataFrame(
        {
            "symbol": ["600000.SH"] * 4,
            "ex_date": ["2020-01-01", "2019-01-01", "2020-01-01", "2021-01-01"],
            "factor": ["1.5", 1.2, None, 2.0],
        }
    )
    out = validate_adj_factors(df)
    assert list(out.columns) == ADJ_FACTOR_COLUMNS
    # 空因子行被丢弃,再去重、升序
    assert list(out["factor"]) == [1.2, 1.5, 2.0]
    assert out["ex_date"].is_monotonic_increasing


@pytest.mark.parametrize(
    "empty,validate,cols",
    [
        (empty_daily_bars, validate_daily_bars, DAILY_BAR_COLUMNS),
        (empty_minute_bars, validate_minute_bars, MINUTE_BAR_COLUMNS),
        (empty_adj_factors, validate_adj_factors, ADJ_FACTOR_COLUMNS),
    ],
)
def test_empty_frames_revalidate(empty, validate, cols):
    df = empty()
    assert list(df.columns) == cols and df.empty
    again = validate(df)
    assert list(again.columns) == cols and again.empty


def test_stock_info_fields():
    s = StockInfo(symbol="600000.SH", name="浦发银行", exchange="SH")
    assert s.status == "L" and s.list_date is None and s.delist_date is None
