from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from quantlab.db import Database, InvalidDatasetError
from quantlab.models import DAILY_STATUS_COLUMNS, TRADE_CALENDAR_COLUMNS, StockInfo

SYM = "600000.SH"
T0 = datetime(2026, 12, 14, 10, 0)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def cal(rows):
    return pd.DataFrame([dict(trade_date=d, is_trading=t) for d, t in rows])


def status(rows, symbol=SYM):
    """rows: (date, is_st, trade_status, pe)"""
    return pd.DataFrame(
        [dict(symbol=symbol, trade_date=d, is_st=st, trade_status=ts, pe_ttm=pe,
              pb_mrq=1.0, ps_ttm=2.0, pcf_ttm=3.0) for d, st, ts, pe in rows]
    )


def stock(sym, name="x", status_="L"):
    return StockInfo(symbol=sym, name=name, exchange=sym[-2:], list_date=None, delist_date=None, status=status_)


# ---- 交易日历 ----

def test_trade_calendar_replace_and_query(db):
    assert list(db.query_trade_calendar().columns) == TRADE_CALENDAR_COLUMNS
    assert db.query_trade_calendar().empty
    n = db.save_trade_calendar(cal([("2024-01-01", False), ("2024-01-02", True), ("2024-01-03", True)]), source="bs")
    assert n == 3
    got = db.query_trade_calendar(date(2024, 1, 2), date(2024, 1, 3))
    assert list(got["trade_date"].dt.strftime("%Y-%m-%d")) == ["2024-01-02", "2024-01-03"]
    assert list(got["is_trading"]) == [True, True]
    assert db.snapshot_info("trade_calendar")[1] == "bs"
    db.save_trade_calendar(cal([("2024-02-01", True)]), source="ak")  # 整体替换
    assert len(db.query_trade_calendar()) == 1
    assert db.snapshot_info("trade_calendar")[1] == "ak"
    assert db.snapshot_stale("trade_calendar") is False


# ---- 每日状态 ----

def test_daily_status_save_query_dedupe_and_sources(db):
    df = status([("2024-01-03", False, False, None), ("2024-01-02", True, True, 5.5), ("2024-01-02", False, True, 6.0)])
    assert db.save_daily_status(df, source="bs") == 2
    got = db.query_daily_status(SYM, date(2024, 1, 1), date(2024, 1, 31))
    assert list(got.columns) == DAILY_STATUS_COLUMNS
    assert list(got["trade_date"].dt.strftime("%Y-%m-%d")) == ["2024-01-02", "2024-01-03"]
    assert got.iloc[0]["pe_ttm"] == 6.0 and bool(got.iloc[0]["is_st"]) is False  # 以最后一次为准
    assert bool(got.iloc[1]["trade_status"]) is False  # 停牌日保留
    assert pd.isna(got.iloc[1]["pe_ttm"])
    # 来源不同不覆盖
    assert db.save_daily_status(status([("2024-01-02", True, True, 9.9)]), source="other") == 0
    assert db.query_daily_status(SYM, date(2024, 1, 2), date(2024, 1, 2)).iloc[0]["pe_ttm"] == 6.0
    assert db.query_daily_status(SYM, date(2025, 1, 1), date(2025, 2, 1)).empty
    assert db.query_daily_status(SYM, date(2024, 2, 1), date(2024, 1, 1)).empty


def test_daily_status_coverage_independent_from_daily(db):
    db.mark_covered(SYM, "daily_status", date(2024, 1, 1), date(2024, 1, 31), source="bs")
    assert db.missing_ranges(SYM, "daily_status", date(2024, 1, 1), date(2024, 2, 10)) == [(date(2024, 2, 1), date(2024, 2, 10))]
    assert db.missing_ranges(SYM, "daily", date(2024, 1, 1), date(2024, 1, 31)) == [(date(2024, 1, 1), date(2024, 1, 31))]


def test_datasets_registry_has_new_ones(db):
    names = [d.name for d in db.datasets()]
    for n in ("stock_list", "trade_calendar", "daily", "daily_status", "minute_5", "adj_factors"):
        assert n in names
    assert all(d.fields for d in db.datasets())
    with pytest.raises(InvalidDatasetError):
        db.mark_snapshot("daily_status")  # 区间型
    with pytest.raises(InvalidDatasetError):
        db.mark_covered(SYM, "trade_calendar", date(2024, 1, 1), date(2024, 1, 2))


# ---- 单元 ----

def test_units_ensure_idempotent_and_ordered(db):
    assert db.units_ensure([("daily", "a"), ("daily", "b"), ("stock_list", "")]) == 3
    assert db.units_ensure([("daily", "b"), ("daily", "c")]) == 1
    got = db.units_next(["stock_list", "daily"], T0, 10)
    assert got == [("stock_list", ""), ("daily", "a"), ("daily", "b"), ("daily", "c")]
    assert db.units_next(["daily"], T0, 2) == [("daily", "a"), ("daily", "b")]
    assert db.units_next(["adj_factors"], T0, 5) == []  # 不在 datasets 里的不返回
    assert db.unit_get("daily", "zzz") is None
    u = db.unit_get("daily", "a")
    assert (u.dataset, u.key, u.state, u.attempts, u.error, u.next_try_at) == ("daily", "a", "pending", 0, None, None)


def test_unit_update_and_next_rules(db):
    db.units_ensure([("daily", k) for k in "abcde"])
    db.unit_update("daily", "a", "running")
    db.unit_update("daily", "b", "done")
    db.unit_update("daily", "c", "failed", error="boom", next_try_at=T0 + timedelta(hours=1), count_attempt=True)
    db.unit_update("daily", "d", "gave_up", error="x", count_attempt=True)
    assert db.unit_get("daily", "c").attempts == 1 and db.unit_get("daily", "c").error == "boom"
    assert db.units_next(["daily"], T0, 10) == [("daily", "e")]  # c 未到期
    assert ("daily", "c") in db.units_next(["daily"], T0 + timedelta(hours=1), 10)
    db.unit_update("daily", "c", "done")
    u = db.unit_get("daily", "c")
    assert u.state == "done" and u.error is None and u.next_try_at is None


def test_units_retry_and_reset_running(db):
    db.units_ensure([("daily", "a"), ("daily", "b"), ("adj_factors", "a")])
    db.unit_update("daily", "a", "failed", error="e", count_attempt=True)
    db.unit_update("daily", "b", "gave_up", error="e", count_attempt=True)
    db.unit_update("adj_factors", "a", "done")
    assert db.units_retry(dataset="daily", key="a") == 1
    assert db.unit_get("daily", "a").state == "pending" and db.unit_get("daily", "a").attempts == 0
    assert db.units_retry() == 1  # 只剩 daily b
    assert db.unit_get("adj_factors", "a").state == "done"
    db.unit_update("daily", "a", "running")
    db.unit_update("daily", "b", "running")
    assert db.units_reset_running() == 2
    assert db.unit_get("daily", "a").state == "pending"


def test_unit_counts_and_list(db):
    assert db.unit_counts() == {}
    db.units_ensure([("daily", "a"), ("daily", "b"), ("daily", "c"), ("stock_list", "")])
    db.unit_update("daily", "a", "done")
    db.unit_update("daily", "b", "failed", error="e", count_attempt=True)
    counts = db.unit_counts()
    assert counts["daily"] == {"pending": 1, "running": 0, "done": 1, "failed": 1, "gave_up": 0}
    assert counts["stock_list"]["pending"] == 1
    assert list(db.unit_counts("daily")) == ["daily"]
    items, total = db.units_list(states=["failed", "done"], dataset="daily")
    assert total == 2 and {u.key for u in items} == {"a", "b"}
    assert items[0].key == "b"  # 最近更新在前
    page, total = db.units_list(limit=1, offset=1)
    assert total == 4 and len(page) == 1


def test_units_persist_after_reopen(tmp_path):
    p = tmp_path / "q.duckdb"
    d = Database(p)
    d.units_ensure([("daily", "a")])
    d.unit_update("daily", "a", "failed", error="e", count_attempt=True)
    d.set_flag("paused", "1")
    d.close()
    d2 = Database(p)
    assert d2.unit_get("daily", "a").state == "failed"
    assert d2.get_flag("paused") == "1"
    d2.close()


def test_flags(db):
    assert db.get_flag("x") is None
    assert db.get_flag("x", "d") == "d"
    db.set_flag("x", "1")
    db.set_flag("x", "2")
    assert db.get_flag("x", "d") == "2"


# ---- 股票进度 ----

def seed(db):
    db.save_stocks([
        stock("600000.SH", "浦发银行"), stock("300750.SZ", "宁德时代"), stock("688981.SH", "中芯国际"),
        stock("000001.SZ", "平安银行"), stock("830799.BJ", "艾融软件"), stock("600087.SH", "退市长油", "D"),
    ])
    keys = ["000001.SZ", "300750.SZ", "600000.SH", "600087.SH", "688981.SH", "830799.BJ"]
    db.units_ensure([("stock_list", "")] + [(ds, k) for k in keys for ds in ("daily", "adj_factors")])


def test_stock_progress_status_filter_and_paging(db):
    seed(db)
    db.unit_update("daily", "000001.SZ", "done")
    db.unit_update("adj_factors", "000001.SZ", "done")      # done
    db.unit_update("daily", "300750.SZ", "done")             # running(部分完成)
    db.unit_update("daily", "600000.SH", "failed", error="e", count_attempt=True)
    db.unit_update("adj_factors", "600000.SH", "done")       # failed 优先
    db.unit_update("daily", "600087.SH", "gave_up", error="e")  # failed 含 gave_up
    db.unit_update("daily", "688981.SH", "running")          # running
    rows, total = db.stock_progress(limit=50)
    assert total == 6 and [r.symbol for r in rows] == sorted(r.symbol for r in rows)
    by = {r.symbol: r for r in rows}
    assert by["000001.SZ"].status == "done" and (by["000001.SZ"].total, by["000001.SZ"].done) == (2, 2)
    assert by["300750.SZ"].status == "running" and by["300750.SZ"].board == "创业板"
    assert by["600000.SH"].status == "failed" and by["600000.SH"].failed == 1 and by["600000.SH"].done == 1
    assert by["600087.SH"].status == "failed" and by["600087.SH"].list_status == "D"
    assert by["688981.SH"].status == "running" and by["688981.SH"].running == 1 and by["688981.SH"].board == "科创板"
    assert by["830799.BJ"].status == "queued" and by["830799.BJ"].board == "北交所"
    assert by["600000.SH"].name == "浦发银行" and by["600000.SH"].exchange == "SH"
    assert [r.symbol for r in db.stock_progress(status="failed")[0]] == ["600000.SH", "600087.SH"]
    assert db.stock_progress(status="queued")[1] == 1
    assert [r.symbol for r in db.stock_progress(board="创业板")[0]] == ["300750.SZ"]
    assert [r.symbol for r in db.stock_progress(keyword="银行")[0]] == ["000001.SZ", "600000.SH"]
    page, total = db.stock_progress(limit=2, offset=2)
    assert total == 6 and len(page) == 2 and page[0].symbol == rows[2].symbol


def test_stock_progress_only_stocks_in_list_and_stock_units(db):
    seed(db)
    db.units_ensure([("daily", "999999.SH")])  # 不在股票列表里
    assert db.stock_progress()[1] == 6
    us = db.stock_units("600000")
    assert [(u.dataset, u.key) for u in us] == [("daily", "600000.SH"), ("adj_factors", "600000.SH")]
    assert db.stock_units("111111.SH") == []
