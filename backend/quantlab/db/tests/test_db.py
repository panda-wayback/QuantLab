from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from quantlab.db import (
    Database,
    DbError,
    InvalidAdjustError,
    InvalidDatasetError,
)
from quantlab.models import (
    DAILY_BAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
    InvalidFreqError,
    InvalidSymbolError,
    MissingColumnError,
    StockInfo,
)

SYM = "600000.SH"


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def daily(rows, symbol=SYM):
    """rows: (trade_date, open, high, low, close[, volume])"""
    data = []
    for r in rows:
        vol = r[5] if len(r) > 5 else 1000.0
        data.append(
            dict(symbol=symbol, trade_date=r[0], open=r[1], high=r[2], low=r[3], close=r[4],
                 volume=vol, amount=vol * r[4], turnover=1.5)
        )
    return pd.DataFrame(data)


def minute(rows, freq=5, symbol=SYM):
    """rows: (bar_time, open, high, low, close)"""
    return pd.DataFrame(
        [
            dict(symbol=symbol, freq=freq, bar_time=r[0], open=r[1], high=r[2], low=r[3],
                 close=r[4], volume=500.0, amount=500.0 * r[4])
            for r in rows
        ]
    )


def factors(rows, symbol=SYM):
    return pd.DataFrame([dict(symbol=symbol, ex_date=d, factor=f) for d, f in rows])


# ---- 打开与持久化 ----


def test_open_creates_missing_path_and_data_persists(tmp_path):
    path = tmp_path / "a" / "b" / "q.duckdb"
    d = Database(path)
    d.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 10.5)]))
    d.close()
    assert path.exists()
    d2 = Database(path)
    out = d2.query_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))
    assert len(out) == 1 and out.loc[0, "close"] == 10.5
    d2.close()


def test_open_file_locked_by_other_process_raises(tmp_path):
    path = str(tmp_path / "q.duckdb")
    code = (
        "import duckdb,sys,time\n"
        "c=duckdb.connect(sys.argv[1])\n"
        "print('ready',flush=True)\n"
        "time.sleep(30)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code, path], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        with pytest.raises(DbError):
            Database(path)
    finally:
        proc.kill()
        proc.wait()


# ---- 股票 ----


def stock(symbol, name, ld=None, dd=None, status="L", exchange=None):
    return StockInfo(symbol, name, exchange or symbol.split(".")[1], ld, dd, status)


def test_stocks_save_is_idempotent_and_keeps_existing_dates(db):
    assert db.stocks_updated_at() is None
    db.save_stocks([stock("600000.SH", "浦发银行", date(1999, 11, 10)), stock("000001.SZ", "平安银行")])
    db.save_stocks([stock("600000.SH", "浦发银行(新)", None, None, "L")])
    assert len(db.list_stocks()) == 2
    got = db.get_stock("sh.600000")
    assert got.name == "浦发银行(新)"
    assert got.list_date == date(1999, 11, 10)  # 缺失的上市日期不覆盖已有值
    db.save_stocks([stock("600000.SH", "浦发银行", date(1999, 11, 10), date(2030, 1, 1), "D")])
    assert db.get_stock("600000").status == "D"
    assert db.get_stock("600000").delist_date == date(2030, 1, 1)


def test_stocks_missing_in_new_data_are_kept_and_updated_at_set(db):
    db.save_stocks([stock("600000.SH", "浦发银行"), stock("000001.SZ", "平安银行")])
    t1 = db.stocks_updated_at()
    assert isinstance(t1, datetime)
    assert abs((datetime.now() - t1).total_seconds()) < 24 * 3600
    db.save_stocks([stock("600000.SH", "浦发银行")])
    assert {s.symbol for s in db.list_stocks()} == {"600000.SH", "000001.SZ"}
    assert db.stocks_updated_at() >= t1


def test_list_stocks_filters_and_paging(db):
    db.save_stocks(
        [
            stock("600000.SH", "浦发银行"),
            stock("600519.SH", "贵州茅台"),
            stock("000001.SZ", "平安银行"),
            stock("000002.SZ", "万科A", status="D"),
        ]
    )
    assert [s.symbol for s in db.list_stocks()] == [
        "000001.SZ", "000002.SZ", "600000.SH", "600519.SH"
    ]
    assert [s.symbol for s in db.list_stocks(exchange="SH")] == ["600000.SH", "600519.SH"]
    assert [s.symbol for s in db.list_stocks(status="D")] == ["000002.SZ"]
    assert [s.symbol for s in db.list_stocks(keyword="银行")] == ["000001.SZ", "600000.SH"]
    assert [s.symbol for s in db.list_stocks(keyword="6005")] == ["600519.SH"]
    assert [s.symbol for s in db.list_stocks(keyword="万科a")] == ["000002.SZ"]
    assert [s.symbol for s in db.list_stocks(keyword="银行", exchange="SZ")] == ["000001.SZ"]
    assert [s.symbol for s in db.list_stocks(limit=2, offset=1)] == ["000002.SZ", "600000.SH"]
    assert [s.symbol for s in db.list_stocks(offset=3)] == ["600519.SH"]
    assert db.list_stocks(keyword="%") == []


def test_get_stock_missing_returns_none(db):
    assert db.get_stock("600000.SH") is None
    with pytest.raises(InvalidSymbolError):
        db.get_stock("abc")


# ---- 已获取范围 ----


def d(day):
    return date(2024, 1, day)


def test_missing_ranges_empty_coverage_returns_whole_range(db):
    assert db.missing_ranges(SYM, "daily", d(1), d(10)) == [(d(1), d(10))]


def test_missing_ranges_after_mark_covered(db):
    db.mark_covered(SYM, "daily", d(3), d(5))
    assert db.missing_ranges(SYM, "daily", d(1), d(10)) == [(d(1), d(2)), (d(6), d(10))]
    assert db.missing_ranges(SYM, "daily", d(3), d(5)) == []
    assert db.missing_ranges(SYM, "daily", d(4), d(4)) == []
    assert db.missing_ranges(SYM, "daily", d(1), d(3)) == [(d(1), d(2))]
    assert db.missing_ranges(SYM, "daily", d(5), d(8)) == [(d(6), d(8))]


def test_mark_covered_merges_adjacent_and_overlapping(db):
    db.mark_covered(SYM, "daily", d(1), d(3))
    db.mark_covered(SYM, "daily", d(4), d(6))  # 相邻
    db.mark_covered(SYM, "daily", d(5), d(9))  # 重叠
    db.mark_covered(SYM, "daily", d(15), d(20))
    assert db.missing_ranges(SYM, "daily", d(1), d(20)) == [(d(10), d(14))]
    db.mark_covered(SYM, "daily", d(10), d(14))
    assert db.missing_ranges(SYM, "daily", d(1), d(20)) == []


def test_covered_without_data_rows_is_not_missing(db):
    db.mark_covered(SYM, "daily", d(6), d(7))  # 周末,没有数据行
    assert db.missing_ranges(SYM, "daily", d(6), d(7)) == []
    assert db.query_daily_bars(SYM, d(6), d(7)).empty


def test_coverage_is_per_symbol_and_dataset(db):
    db.mark_covered(SYM, "daily", d(1), d(10))
    assert db.missing_ranges(SYM, "minute_5", d(1), d(10)) == [(d(1), d(10))]
    assert db.missing_ranges("000001.SZ", "daily", d(1), d(10)) == [(d(1), d(10))]
    assert db.missing_ranges("600000", "daily", d(1), d(10)) == []  # 写法不同,同一只股票


def test_missing_ranges_start_after_end_and_mark_noop(db):
    assert db.missing_ranges(SYM, "daily", d(10), d(1)) == []
    db.mark_covered(SYM, "daily", d(10), d(1))  # 无效区间,忽略
    assert db.missing_ranges(SYM, "daily", d(1), d(10)) == [(d(1), d(10))]


def test_invalid_dataset(db):
    with pytest.raises(InvalidDatasetError):
        db.missing_ranges(SYM, "minute_1", d(1), d(2))
    with pytest.raises(InvalidDatasetError):
        db.mark_covered(SYM, "weekly", d(1), d(2))


# ---- 日 K ----


def test_daily_save_query_order_and_closed_range(db):
    n = db.save_daily_bars(
        daily([("2024-01-04", 3, 4, 2, 3.5), ("2024-01-02", 1, 2, 0.5, 1.5), ("2024-01-03", 2, 3, 1, 2.5)])
    )
    assert n == 3
    out = db.query_daily_bars(SYM, d(2), d(3))
    assert list(out.columns) == DAILY_BAR_COLUMNS
    assert out["trade_date"].tolist() == [pd.Timestamp("2024-01-02"), pd.Timestamp("2024-01-03")]
    assert out["close"].tolist() == [1.5, 2.5]
    assert str(out["trade_date"].dtype).startswith("datetime64")


def test_daily_empty_result_has_columns(db):
    out = db.query_daily_bars(SYM, d(1), d(31))
    assert out.empty and list(out.columns) == DAILY_BAR_COLUMNS
    assert db.query_daily_bars(SYM, d(31), d(1)).empty


def test_daily_resave_later_wins_without_duplicates(db):
    db.save_daily_bars(daily([("2024-01-02", 1, 2, 0.5, 1.5)]))
    db.save_daily_bars(daily([("2024-01-02", 1, 3, 0.5, 2.5)]))
    out = db.query_daily_bars(SYM, d(1), d(31))
    assert len(out) == 1 and out.loc[0, "close"] == 2.5 and out.loc[0, "high"] == 3


def test_daily_invalid_rows_dropped(db):
    n = db.save_daily_bars(
        daily(
            [
                ("2024-01-02", 1, 2, 0.5, 0),  # 收盘价为 0
                ("2024-01-03", 1, 1, 2, 1.5),  # 最高低于最低
                ("2024-01-04", None, 2, 1, 1.5),  # 开盘为空
                ("2024-01-05", 1, 2, 0.5, 1.5),  # 有效
            ]
        )
    )
    assert n == 1
    out = db.query_daily_bars(SYM, d(1), d(31))
    assert out["trade_date"].tolist() == [pd.Timestamp("2024-01-05")]
    assert db.save_daily_bars(daily([("2024-01-06", 1, 2, 3, 0)])) == 0


def test_daily_missing_column_raises(db):
    with pytest.raises(MissingColumnError):
        db.save_daily_bars(pd.DataFrame({"symbol": [SYM]}))


def test_daily_symbol_spellings_equivalent_and_normalized(db):
    db.save_daily_bars(daily([("2024-01-02", 1, 2, 0.5, 1.5)], symbol="sh.600000"))
    for s in ("600000", "sh.600000", "600000.SH", "SH600000"):
        out = db.query_daily_bars(s, d(1), d(31))
        assert out["symbol"].tolist() == [SYM]
    with pytest.raises(InvalidSymbolError):
        db.query_daily_bars("abc", d(1), d(31))


def test_daily_turnover_optional_column_nan(db):
    df = daily([("2024-01-02", 1, 2, 0.5, 1.5)]).drop(columns=["turnover"])
    db.save_daily_bars(df)
    assert pd.isna(db.query_daily_bars(SYM, d(1), d(31)).loc[0, "turnover"])


# ---- 分钟 K ----


def minute_rows():
    rows = []
    for day, base in (("2024-01-02", 10.0), ("2024-01-03", 5.0)):
        for i, t in enumerate(("09:35", "09:40", "09:45")):
            rows.append((f"{day} {t}", base, base + 1, base - 1, base + 0.1 * i))
    return rows


def full_minute_rows():
    """每天 12 根连续的 5 分钟 bar(09:35~10:30),便于合成 15/30/60。"""
    rows = []
    t0 = datetime(2024, 1, 2, 9, 35)
    for day, base in (("2024-01-02", 10.0), ("2024-01-03", 5.0)):
        for i in range(12):
            t = (t0 + timedelta(minutes=5 * i)).strftime("%H:%M")
            rows.append((f"{day} {t}", base, base + 1, base - 1, base + 0.1 * i))
    return rows


def test_minute_save_query_and_freq_isolation(db):
    assert db.save_minute_bars(minute(minute_rows(), 5)) == 6
    out = db.query_minute_bars(SYM, 5, d(2), d(3))
    assert list(out.columns) == MINUTE_BAR_COLUMNS
    assert len(out) == 6 and out["freq"].unique().tolist() == [5]
    assert out["bar_time"].is_monotonic_increasing
    assert len(db.query_minute_bars(SYM, 5, d(3), d(3))) == 3  # 按交易日取闭区间
    # 15/30/60 由 5 分钟合成:minute_rows 每天 3 根 → 15 分钟每天 1 组,30/60 凑不满一组
    assert len(db.query_minute_bars(SYM, 15, d(2), d(3))) == 2
    assert db.query_minute_bars(SYM, 30, d(2), d(3)).empty
    assert db.query_minute_bars(SYM, 60, d(2), d(3)).empty


def test_minute_paging_concatenates_to_full(db):
    db.save_minute_bars(minute(minute_rows(), 5))
    full = db.query_minute_bars(SYM, 5, d(1), d(31))
    parts = [
        db.query_minute_bars(SYM, 5, d(1), d(31), limit=4, offset=0),
        db.query_minute_bars(SYM, 5, d(1), d(31), limit=4, offset=4),
    ]
    assert len(parts[0]) == 4 and len(parts[1]) == 2
    pd.testing.assert_frame_equal(pd.concat(parts, ignore_index=True), full)
    assert len(db.query_minute_bars(SYM, 5, d(1), d(31), offset=5)) == 1


def test_minute_invalid_rows_dropped_and_resave(db):
    rows = minute_rows()
    bad = (rows[0][0], 1, 2, 3, 0)
    assert db.save_minute_bars(minute([bad], 5)) == 0
    db.save_minute_bars(minute(rows, 5))
    db.save_minute_bars(minute(rows, 5))
    assert len(db.query_minute_bars(SYM, 5, d(1), d(31))) == 6


def test_minute_invalid_freq(db):
    with pytest.raises(InvalidFreqError):
        db.query_minute_bars(SYM, 1, d(1), d(31))
    with pytest.raises(InvalidFreqError):
        db.save_minute_bars(minute(minute_rows(), 1))


# ---- 15/30/60 由 5 分钟合成 ----


def test_minute_aggregate_ohlcv(db):
    db.save_minute_bars(minute(full_minute_rows(), 5))
    m15 = db.query_minute_bars(SYM, 15, d(2), d(3))
    assert list(m15.columns) == MINUTE_BAR_COLUMNS
    assert len(m15) == 8  # 每天 12 根 → 4 组,两天 8 组
    assert m15["freq"].unique().tolist() == [15]
    day1 = m15["bar_time"].dt.date == d(2)
    # 第一组(09:35/09:40/09:45):开=10,收=10.2,高=11,低=9,量=1500
    r = m15.loc[day1].iloc[0]
    assert (r["open"], r["close"], r["high"], r["low"], r["volume"]) == (10.0, 10.2, 11.0, 9.0, 1500.0)
    # 时间戳取组内最后一根
    assert m15.loc[day1, "bar_time"].dt.strftime("%H:%M").tolist() == ["09:45", "10:00", "10:15", "10:30"]


def test_minute_aggregate_partial_group_dropped(db):
    rows = full_minute_rows()
    del rows[2]  # 第一组缺一根 → 09:35/09:40 两根,不足 3 根,该组整组丢弃
    db.save_minute_bars(minute(rows, 5))
    m15 = db.query_minute_bars(SYM, 15, d(2), d(3))
    day1 = m15["bar_time"].dt.date == d(2)
    assert len(m15) == 7  # 第一天 3 组(缺根组丢弃),第二天 4 组
    # 丢的是 09:35/09:40 两根那组;剩余连续组最后一根为 09:50、10:05、10:20
    assert m15.loc[day1, "bar_time"].dt.strftime("%H:%M").tolist() == ["09:50", "10:05", "10:20"]


def test_minute_aggregate_30_60_and_paging(db):
    db.save_minute_bars(minute(full_minute_rows(), 5))
    m30 = db.query_minute_bars(SYM, 30, d(2), d(3))
    assert len(m30) == 4 and m30["freq"].unique().tolist() == [30]
    r = m30.loc[m30["bar_time"].dt.date == d(2)].iloc[0]
    assert (r["open"], r["close"], r["high"], r["low"], r["volume"]) == (10.0, 10.5, 11.0, 9.0, 3000.0)
    m60 = db.query_minute_bars(SYM, 60, d(2), d(3))
    assert len(m60) == 2
    r = m60.loc[m60["bar_time"].dt.date == d(2)].iloc[0]
    assert (r["open"], r["close"], r["high"], r["low"], r["volume"]) == (10.0, 11.1, 11.0, 9.0, 6000.0)
    # 分页作用于合成结果
    parts = [db.query_minute_bars(SYM, 15, d(2), d(3), limit=3, offset=i * 3) for i in range(3)]
    full = db.query_minute_bars(SYM, 15, d(2), d(3))
    pd.testing.assert_frame_equal(pd.concat(parts, ignore_index=True), full)


def test_minute_aggregate_adjust_after_aggregation(db):
    db.save_minute_bars(minute(full_minute_rows(), 5))
    db.save_adj_factors(SYM, factors([("2024-01-03", 2.0)]))
    none = db.query_minute_bars(SYM, 15, d(2), d(3), "none")
    hfq = db.query_minute_bars(SYM, 15, d(2), d(3), "hfq")
    qfq = db.query_minute_bars(SYM, 15, d(2), d(3), "qfq")
    day1 = none["bar_time"].dt.date == d(2)
    # 第一天因子未生效,后复权不变;第二天 ×2
    assert hfq.loc[day1, "close"].tolist() == none.loc[day1, "close"].tolist()
    assert hfq.loc[~day1, "close"].tolist() == (none.loc[~day1, "close"] * 2).round(4).tolist()
    # 前复权:最新因子 2.0,第一天 ÷2,第二天不变
    assert qfq.loc[day1, "close"].tolist() == (none.loc[day1, "close"] / 2).round(4).tolist()
    assert qfq.loc[~day1, "close"].tolist() == none.loc[~day1, "close"].round(4).tolist()
    assert hfq["volume"].tolist() == none["volume"].tolist()  # 量不调整


# ---- 复权 ----

EX = "2024-01-03"  # 除权日:10 送 10,价格减半,后复权因子 1 -> 2


def setup_adjust(db):
    db.save_daily_bars(
        daily([("2024-01-02", 10, 11, 9, 10, 1000.0), ("2024-01-03", 5, 5.5, 4.5, 5, 2000.0)])
    )
    db.save_minute_bars(minute(minute_rows(), 5))
    db.save_adj_factors(SYM, factors([(EX, 2.0)]))


def test_hfq_qfq_none_daily(db):
    setup_adjust(db)
    none = db.query_daily_bars(SYM, d(1), d(31), "none")
    hfq = db.query_daily_bars(SYM, d(1), d(31), "hfq")
    qfq = db.query_daily_bars(SYM, d(1), d(31), "qfq")
    assert none["close"].tolist() == [10, 5]
    assert hfq["close"].tolist() == [10, 10]  # 除权前后连续
    assert qfq["close"].tolist() == [5, 5]
    assert qfq.iloc[-1]["close"] == none.iloc[-1]["close"]  # 最新价的前复权等于原始价
    for col in ("open", "high", "low"):
        assert hfq[col].tolist() == [none[col][0], none[col][1] * 2]
        assert qfq[col].tolist() == [none[col][0] / 2, none[col][1]]
    for out in (hfq, qfq):  # 成交量、成交额、换手率不调整
        for col in ("volume", "amount", "turnover"):
            assert out[col].tolist() == none[col].tolist()


def test_adjust_minute_uses_trade_day_factor(db):
    setup_adjust(db)
    none = db.query_minute_bars(SYM, 5, d(1), d(31), "none")
    hfq = db.query_minute_bars(SYM, 5, d(1), d(31), "hfq")
    qfq = db.query_minute_bars(SYM, 5, d(1), d(31), "qfq")
    day1 = none["bar_time"].dt.date == d(2)
    assert hfq.loc[day1, "close"].tolist() == none.loc[day1, "close"].tolist()
    assert hfq.loc[~day1, "close"].tolist() == (none.loc[~day1, "close"] * 2).round(4).tolist()
    assert qfq.loc[~day1, "close"].tolist() == none.loc[~day1, "close"].round(4).tolist()
    assert qfq.loc[day1, "close"].tolist() == (none.loc[day1, "close"] / 2).round(4).tolist()
    assert hfq["volume"].tolist() == none["volume"].tolist()


def test_adjust_rounded_to_4_decimals(db):
    db.save_daily_bars(daily([("2024-01-02", 10, 10, 10, 10)]))
    db.save_adj_factors(SYM, factors([("2024-01-01", 1.23456789)]))
    out = db.query_daily_bars(SYM, d(1), d(31), "hfq")
    assert out.loc[0, "close"] == 12.3457


def test_adjust_multiple_factors(db):
    db.save_daily_bars(
        daily([("2024-01-02", 8, 8, 8, 8), ("2024-01-03", 6, 6, 6, 6), ("2024-01-04", 4, 4, 4, 4)])
    )
    db.save_adj_factors(SYM, factors([("2024-01-03", 1.5), ("2024-01-04", 2.0)]))
    assert db.query_daily_bars(SYM, d(1), d(9), "hfq")["close"].tolist() == [8, 9, 8]
    assert db.query_daily_bars(SYM, d(1), d(9), "qfq")["close"].tolist() == [4, 4.5, 4]


def test_no_factors_all_adjusts_equal(db):
    db.save_daily_bars(daily([("2024-01-02", 10.123456, 11, 9, 10.5)]))
    db.save_minute_bars(minute(minute_rows(), 5))
    a = [db.query_daily_bars(SYM, d(1), d(31), x) for x in ("none", "qfq", "hfq")]
    pd.testing.assert_frame_equal(a[0], a[1])
    pd.testing.assert_frame_equal(a[0], a[2])
    m = [db.query_minute_bars(SYM, 5, d(1), d(31), x) for x in ("none", "qfq", "hfq")]
    pd.testing.assert_frame_equal(m[0], m[1])
    pd.testing.assert_frame_equal(m[0], m[2])


def test_save_adj_factors_replaces_whole_set(db):
    db.save_daily_bars(daily([("2024-01-02", 10, 10, 10, 10)]))
    assert db.save_adj_factors(SYM, factors([("2023-06-01", 1.0), ("2023-12-01", 2.0)])) == 2
    assert db.save_adj_factors(SYM, factors([("2023-06-01", 3.0)])) == 1
    assert db.query_daily_bars(SYM, d(1), d(31), "hfq").loc[0, "close"] == 30
    assert db.save_adj_factors("000001.SZ", factors([("2023-06-01", 5.0)], "000001.SZ")) == 1
    assert db.query_daily_bars(SYM, d(1), d(31), "hfq").loc[0, "close"] == 30  # 他股不受影响


def test_save_adj_factors_drops_empty_factor_rows(db):
    df = factors([("2023-06-01", 2.0), ("2023-07-01", None)])
    assert db.save_adj_factors(SYM, df) == 1


def test_invalid_adjust(db):
    with pytest.raises(InvalidAdjustError):
        db.query_daily_bars(SYM, d(1), d(2), "xx")
    with pytest.raises(InvalidAdjustError):
        db.query_minute_bars(SYM, 5, d(1), d(2), "hfq ")


def test_adjust_on_empty_result(db):
    db.save_adj_factors(SYM, factors([("2023-06-01", 2.0)]))
    out = db.query_daily_bars(SYM, d(1), d(31), "qfq")
    assert out.empty and list(out.columns) == DAILY_BAR_COLUMNS


# ---- 并发 ----


def test_concurrent_saves_and_queries(db):
    symbols = [f"60000{i}.SH" for i in range(6)]

    def work(sym):
        start = date(2024, 1, 2)
        rows = [((start + timedelta(days=i)).isoformat(), 10, 11, 9, 10) for i in range(20)]
        db.save_daily_bars(daily(rows, sym))
        db.mark_covered(sym, "daily", start, start + timedelta(days=19))
        return len(db.query_daily_bars(sym, start, start + timedelta(days=19), "qfq"))

    with ThreadPoolExecutor(max_workers=6) as ex:
        assert list(ex.map(work, symbols)) == [20] * 6
    assert db.missing_ranges(symbols[0], "daily", date(2024, 1, 2), date(2024, 1, 21)) == []


# ---- 已获取范围的来源、复权因子来源、旧库升级 ----


def test_covered_ranges_keep_sources_and_merge_same_source_only():
    db = Database(":memory:")
    d = date
    db.mark_covered("600000", "daily", d(2024, 1, 1), d(2024, 1, 10), source="a")
    db.mark_covered("600000", "daily", d(2024, 1, 11), d(2024, 1, 20), source="a")
    db.mark_covered("600000", "daily", d(2024, 1, 21), d(2024, 1, 31), source="b")
    assert db.covered_ranges("600000", "daily") == [
        (d(2024, 1, 1), d(2024, 1, 20), "a"),
        (d(2024, 1, 21), d(2024, 1, 31), "b"),
    ]
    assert db.missing_ranges("600000", "daily", d(2024, 1, 1), d(2024, 1, 31)) == []
    # 后记录的覆盖重叠部分
    db.mark_covered("600000", "daily", d(2024, 1, 15), d(2024, 1, 25), source="c")
    assert db.covered_ranges("600000", "daily") == [
        (d(2024, 1, 1), d(2024, 1, 14), "a"),
        (d(2024, 1, 15), d(2024, 1, 25), "c"),
        (d(2024, 1, 26), d(2024, 1, 31), "b"),
    ]
    assert db.covered_ranges("600000", "minute_5") == []
    db.close()


def test_adj_factor_source_recorded_and_unknown_for_legacy():
    db = Database(":memory:")
    assert db.adj_factor_source("600000") is None
    f = pd.DataFrame({"symbol": "600000.SH", "ex_date": ["2024-01-08"], "factor": [2.0]})
    db.save_adj_factors("600000", f, source="baostock")
    assert db.adj_factor_source("600000") == "baostock"
    db.save_adj_factors("600000", f, source="akshare")
    assert db.adj_factor_source("600000") == "akshare"
    db._con.execute("DELETE FROM adj_factor_sources")  # 模拟旧库:有因子,没有来源记录
    assert db.adj_factor_source("600000") == "unknown"
    db.close()


def test_old_database_without_source_column_is_upgraded(tmp_path):
    import duckdb

    path = tmp_path / "old.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE coverage (symbol VARCHAR, dataset VARCHAR, start_date DATE, end_date DATE)")
    con.execute("INSERT INTO coverage VALUES ('600000.SH', 'daily', '2024-01-01', '2024-01-31')")
    con.close()
    db = Database(path)
    assert db.covered_ranges("600000", "daily") == [(date(2024, 1, 1), date(2024, 1, 31), None)]
    db.mark_covered("600000", "daily", date(2024, 2, 1), date(2024, 2, 5), source="a")
    assert db.missing_ranges("600000", "daily", date(2024, 1, 1), date(2024, 2, 5)) == []
    db.close()


# ---- 来源保护、快照与数据集登记 ----


def _close_of(db):
    return db.query_daily_bars(SYM, date(2024, 1, 1), date(2024, 1, 31))["close"].tolist()


def test_other_source_does_not_overwrite_but_same_source_does(db):
    row = [("2024-01-02", 10, 11, 9, 10.5)]
    assert db.save_daily_bars(daily(row), source="a") == 1
    assert db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 99.0)]), source="b") == 0
    assert _close_of(db) == [10.5]
    assert db.save_daily_bars(
        daily([("2024-01-02", 10, 11, 9, 88.0), ("2024-01-03", 10, 11, 9, 7.0)]), source="b"
    ) == 1  # 已有的一行不覆盖,新的一行写入
    assert _close_of(db) == [10.5, 7.0]
    assert db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 20.0)]), source="a") == 1
    assert _close_of(db) == [20.0, 7.0]
    assert db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 30.0)])) == 0  # 未给来源也不覆盖有来源的行


def test_legacy_rows_without_source_can_be_claimed(db):
    db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 10.5)]))
    assert db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 12.0)]), source="a") == 1
    assert _close_of(db) == [12.0]
    assert db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 13.0)]), source="b") == 0


def test_minute_and_stocks_follow_same_source_rule(db):
    assert db.save_minute_bars(minute(minute_rows(), 5), source="a") == 6
    assert db.save_minute_bars(minute(minute_rows(), 5), source="b") == 0
    assert db.save_minute_bars(minute(minute_rows(), 5), source="a") == 6
    db.save_stocks([stock("600000.SH", "浦发银行")], source="a")
    assert db.save_stocks([stock("600000.SH", "别名"), stock("000001.SZ", "平安银行")], source="b") == 1
    assert db.get_stock("600000").name == "浦发银行"
    assert db.snapshot_info("stock_list")[1] == "b"


def test_duplicate_rows_inside_one_save_keep_last(db):
    db.save_daily_bars(daily([("2024-01-02", 10, 11, 9, 1.0), ("2024-01-02", 10, 11, 9, 2.0)]))
    assert _close_of(db) == [2.0]


def test_snapshot_info_and_staleness(db):
    assert db.snapshot_info("stock_list") is None
    assert db.snapshot_stale("stock_list") is True
    db.save_stocks([stock("600000.SH", "浦发银行")], source="a")
    t, src = db.snapshot_info("stock_list")
    assert src == "a" and db.stocks_updated_at() == t
    assert db.snapshot_stale("stock_list") is False
    assert db.snapshot_stale("stock_list", now=t + timedelta(hours=23)) is False
    assert db.snapshot_stale("stock_list", now=t + timedelta(days=1, minutes=1)) is True


def test_adj_factors_snapshot_per_symbol_never_expires(db):
    assert db.snapshot_stale("adj_factors", SYM) is True
    db.save_adj_factors(SYM, factors([("2024-01-08", 2.0)]), source="a")
    assert db.snapshot_info("adj_factors", "sh.600000")[1] == "a"
    assert db.snapshot_stale("adj_factors", SYM, now=datetime.now() + timedelta(days=3650)) is False
    assert db.snapshot_stale("adj_factors", "000001.SZ") is True
    db.mark_snapshot("adj_factors", "000001.SZ", source="b")
    assert db.snapshot_stale("adj_factors", "000001.SZ") is False


def test_dataset_kind_mismatch_raises(db):
    with pytest.raises(InvalidDatasetError):
        db.snapshot_info("daily")
    with pytest.raises(InvalidDatasetError):
        db.mark_snapshot("nope")
    with pytest.raises(InvalidDatasetError):
        db.missing_ranges(SYM, "stock_list", date(2024, 1, 1), date(2024, 1, 2))
    with pytest.raises(InvalidDatasetError):
        db.mark_covered(SYM, "adj_factors", date(2024, 1, 1), date(2024, 1, 2))


def test_datasets_registry(db):
    specs = {s.name: s for s in db.datasets()}
    assert set(specs) == {
        "stock_list", "trade_calendar", "daily", "daily_status",
        "minute_5", "adj_factors",
    }
    assert specs["daily"].coverage == "range" and specs["daily"].time_field == "trade_date"
    assert specs["stock_list"].coverage == "snapshot" and specs["stock_list"].ttl_days == 1
    assert specs["adj_factors"].single_source is True
    assert all(s.fields and s.desc for s in specs.values())


def test_legacy_database_is_upgraded(tmp_path):
    import duckdb

    path = tmp_path / "legacy.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE meta (key VARCHAR PRIMARY KEY, value TIMESTAMP)")
    con.execute("INSERT INTO meta VALUES ('stocks_updated_at', '2024-05-01 10:00:00')")
    con.execute(
        """CREATE TABLE daily_bars (symbol VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE,
           low DOUBLE, close DOUBLE, volume DOUBLE, amount DOUBLE, turnover DOUBLE,
           updated_at TIMESTAMP, PRIMARY KEY (symbol, trade_date))"""
    )
    con.execute(
        "INSERT INTO daily_bars VALUES ('600000.SH', '2024-01-02', 1, 2, 0.5, 1.5, 10, 100, 0.1, '2024-05-01')"
    )
    con.close()
    db = Database(path)
    assert db.stocks_updated_at() == datetime(2024, 5, 1, 10, 0, 0)
    assert db.snapshot_info("stock_list") == (datetime(2024, 5, 1, 10, 0, 0), None)
    assert _close_of(db) == [1.5]  # 旧数据保留
    assert db.save_daily_bars(daily([("2024-01-02", 1, 2, 0.5, 1.8)]), source="a") == 1
    assert _close_of(db) == [1.8]
    db.close()


# ---- 数据源状态存储 ----


def test_source_state_roundtrip_and_overwrite(db):
    assert db.load_source_state("baostock") is None
    t1, t2 = datetime(2026, 12, 13, 8, 0), datetime(2026, 12, 13, 20, 0)
    db.save_source_state("baostock", t2, 1, t1)
    assert db.load_source_state("baostock") == {
        "cooldown_until": t2, "refusal_count": 1, "last_refused_at": t1,
    }
    db.save_source_state("baostock", None, 2, t2)
    assert db.load_source_state("baostock") == {
        "cooldown_until": None, "refusal_count": 2, "last_refused_at": t2,
    }
    assert db.load_source_state("akshare") is None


def test_source_requests_counted_per_source_and_day(db):
    d1, d2 = date(2026, 12, 13), date(2026, 12, 14)
    assert db.source_requests("a", d1) == 0
    assert db.add_source_requests("a", d1) == 1
    assert db.add_source_requests("a", d1, 4) == 5
    assert db.add_source_requests("b", d1) == 1
    assert db.add_source_requests("a", d2) == 1
    assert (db.source_requests("a", d1), db.source_requests("a", d2), db.source_requests("b", d1)) == (5, 1, 1)


def test_source_state_persists_across_reopen(tmp_path):
    path = tmp_path / "s.duckdb"
    d = Database(path)
    d.save_source_state("baostock", datetime(2026, 12, 14, 8, 0), 1, datetime(2026, 12, 13, 20, 0))
    d.add_source_requests("baostock", date(2026, 12, 13), 7)
    d.close()
    d2 = Database(path)
    assert d2.load_source_state("baostock")["cooldown_until"] == datetime(2026, 12, 14, 8, 0)
    assert d2.source_requests("baostock", date(2026, 12, 13)) == 7
    d2.close()
