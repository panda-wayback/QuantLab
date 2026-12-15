import pandas as pd
import pytest

from quantlab.models import (
    DAILY_STATUS_COLUMNS,
    TRADE_CALENDAR_COLUMNS,
    InvalidSymbolError,
    MissingColumnError,
    board_of,
    empty_daily_status,
    empty_trade_calendar,
    validate_daily_status,
    validate_trade_calendar,
)


def test_validate_trade_calendar_dedup_sort_types():
    df = pd.DataFrame(
        {
            "trade_date": ["2026-12-02", "2026-12-01", "2026-12-02"],
            "is_trading": [1, "0", "1"],
        }
    )
    out = validate_trade_calendar(df)
    assert list(out.columns) == TRADE_CALENDAR_COLUMNS
    assert out["trade_date"].tolist() == [pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-02")]
    assert out["is_trading"].tolist() == [False, True]
    assert out["is_trading"].dtype == bool
    assert str(out["trade_date"].dtype).startswith("datetime64")


def test_validate_trade_calendar_missing_column():
    with pytest.raises(MissingColumnError):
        validate_trade_calendar(pd.DataFrame({"trade_date": ["2026-12-01"]}))


def test_validate_daily_status_types_and_dedup():
    df = pd.DataFrame(
        {
            "symbol": ["600000.SH", "600000.SH", "600000.SH"],
            "trade_date": ["2026-12-02", "2026-12-01", "2026-12-01"],
            "is_st": ["0", "1", "0"],
            "trade_status": [1, 0, "1"],
            "pe_ttm": ["5.5", "x", "6.0"],
            "pb_mrq": [0.5, 0.6, 0.7],
        }
    )
    out = validate_daily_status(df)
    assert list(out.columns) == DAILY_STATUS_COLUMNS
    assert len(out) == 2
    first, second = out.iloc[0], out.iloc[1]
    assert first["trade_date"] == pd.Timestamp("2026-12-01")
    # 重复保留最后一条
    assert first["is_st"] is False or first["is_st"] == False  # noqa: E712
    assert first["pe_ttm"] == 6.0
    assert str(out["is_st"].dtype) == "boolean"
    assert str(out["trade_status"].dtype) == "boolean"
    # 缺失的可选列补缺失值
    assert out["ps_ttm"].isna().all()
    assert out["pcf_ttm"].isna().all()
    assert second["trade_status"] == True  # noqa: E712


def test_validate_daily_status_unparseable_is_missing():
    df = pd.DataFrame(
        {
            "symbol": ["600000.SH"],
            "trade_date": ["2026-12-01"],
            "is_st": [None],
            "pe_ttm": ["abc"],
        }
    )
    out = validate_daily_status(df)
    assert pd.isna(out.loc[0, "is_st"])
    assert pd.isna(out.loc[0, "trade_status"])
    assert pd.isna(out.loc[0, "pe_ttm"])


def test_validate_daily_status_missing_required_column_and_input_unchanged():
    with pytest.raises(MissingColumnError):
        validate_daily_status(pd.DataFrame({"symbol": ["600000.SH"]}))
    df = pd.DataFrame({"symbol": ["600000.SH"], "trade_date": ["2026-12-01"], "is_st": ["1"]})
    before = df.copy()
    validate_daily_status(df)
    pd.testing.assert_frame_equal(df, before)


def test_empty_status_frames_roundtrip():
    cal = empty_trade_calendar()
    st = empty_daily_status()
    assert list(cal.columns) == TRADE_CALENDAR_COLUMNS and cal.empty
    assert list(st.columns) == DAILY_STATUS_COLUMNS and st.empty
    assert validate_trade_calendar(cal).empty
    assert validate_daily_status(st).empty


@pytest.mark.parametrize(
    "raw,board",
    [
        ("600000", "主板"),
        ("601398.SH", "主板"),
        ("000001", "主板"),
        ("002415", "主板"),
        ("300750", "创业板"),
        ("301269.SZ", "创业板"),
        ("688981", "科创板"),
        ("689009.SH", "科创板"),
        ("920000", "北交所"),
        ("830799.BJ", "北交所"),
    ],
)
def test_board_of(raw, board):
    assert board_of(raw) == board


def test_board_of_invalid():
    with pytest.raises(InvalidSymbolError):
        board_of("abc")
