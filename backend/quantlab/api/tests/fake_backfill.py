"""测试用假 BackfillService,满足 quantlab.backfill 的接口约定。"""

from __future__ import annotations

from datetime import datetime, timedelta

from quantlab.backfill import (
    BackfillStatus,
    DatasetProgress,
    StockDetail,
    StockRow,
)
from quantlab.db import UnitInfo


class FakeBackfill:
    def __init__(self):
        self.pauses = 0
        self.resumes = 0
        self.retry_calls: list[tuple] = []
        self._status = BackfillStatus(
            "running", 100, 40, 5, 50, 5, 3600, datetime(2026, 12, 14, 12, 0)
        )
        self._datasets = [
            DatasetProgress("stock_list", "股票列表", 1, 1, 0, 0, 0),
            DatasetProgress("trade_calendar", "交易日历", 1, 1, 0, 0, 0),
            DatasetProgress("adj_factors", "复权因子", 5000, 2000, 5, 2995, 0),
            DatasetProgress("daily", "日 K 线", 5000, 1000, 0, 4000, 0),
            DatasetProgress("daily_status", "每日状态", 5000, 0, 0, 5000, 0),
        ]
        self._rows = [
            StockRow("000001.SZ", "平安银行", "SZ", "主板", "L", "done", 3, 3, 1.0),
            StockRow("600000.SH", "浦发银行", "SH", "主板", "L", "failed", 1, 3, 0.5),
            StockRow("600087.SH", "退市长油", "SH", "主板", "D", "queued", 0, 3, None),
            StockRow("688001.SH", "华兴源创", "SH", "科创板", "L", "running", 1, 3, 0.25),
        ]
        self._units = [
            UnitInfo("adj_factors", "600000.SH", "done", 0, None, None, datetime(2026, 12, 14, 10, 0)),
            UnitInfo("daily", "600000.SH", "failed", 1, "网络错误", datetime(2026, 12, 14, 13, 0), datetime(2026, 12, 14, 11, 0)),
            UnitInfo("daily_status", "600000.SH", "pending", 0, None, None, datetime(2026, 12, 14, 11, 0)),
        ]
        self._failures = [
            UnitInfo("daily", "600000.SH", "failed", 1, "网络错误", datetime(2026, 12, 14, 13, 0), datetime(2026, 12, 14, 11, 0)),
            UnitInfo("adj_factors", "000001.SZ", "gave_up", 3, "数据源不可用", None, datetime(2026, 12, 14, 9, 0)),
        ]
        self._sources = {"baostock": {"cooldown_until": None, "requests_today": 120, "refusal_count": 0}}

    def status(self):
        return self._status

    def datasets(self):
        return self._datasets

    def stocks(self, keyword=None, status=None, board=None, limit=50, offset=0):
        rows = self._rows
        if keyword:
            rows = [r for r in rows if keyword.lower() in r.symbol.lower() or keyword.lower() in r.name.lower()]
        if status:
            rows = [r for r in rows if r.status == status]
        if board:
            rows = [r for r in rows if r.board == board]
        return rows[offset:offset + limit], len(rows)

    def stock_detail(self, symbol):
        if symbol != "600000.SH":
            from quantlab.backfill import StockNotFoundError
            raise StockNotFoundError(f"股票不在股票列表中: {symbol}")
        return StockDetail("600000.SH", "浦发银行", "failed", self._units, 0.5)

    def failures(self, limit=50, offset=0):
        return self._failures[offset:offset + limit], len(self._failures)

    def sources(self):
        return self._sources

    def pause(self):
        self.pauses += 1
        return self.status()

    def resume(self):
        self.resumes += 1
        return self.status()

    def retry(self, dataset=None, key=None):
        self.retry_calls.append((dataset, key))
        return 3
