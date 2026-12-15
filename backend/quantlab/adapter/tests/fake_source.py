"""测试用内存数据源插件,满足 quantlab.datasource 的数据源插件约定。"""

from __future__ import annotations

import threading
import time
from datetime import date

import pandas as pd

from quantlab.datasource import Capability, Limits, SourceRefusedError
from quantlab.models import (
    StockInfo,
    empty_adj_factors,
    empty_daily_bars,
    empty_daily_status,
    empty_minute_bars,
    empty_trade_calendar,
)


class FakeSource:
    capabilities = [
        Capability("stock_list"),
        Capability("trade_calendar"),
        Capability("daily_bars", max_bars=261, bulk_bars=2610),
        Capability("daily_status", max_bars=261, bulk_bars=2610),
        Capability("minute_bars", freqs=(5, 15, 30, 60), max_bars=960),
        Capability("adj_factors"),
    ]
    # 测试里不限速不重试;需要时由 Settings 显式配置
    limits = Limits(request_interval=0, retries=0, retry_wait=0, cooldown_minutes=30)

    def __init__(
        self, stocks=None, daily=None, minute=None, factors=None, delay=0.0, name="fake",
        calendar=None, status=None,
    ):
        self.name = name
        self.stocks: list[StockInfo] = stocks or []
        self.daily: dict[str, pd.DataFrame] = daily or {}
        self.minute: dict[tuple[str, int], pd.DataFrame] = minute or {}
        self.factors: dict[str, pd.DataFrame] = factors or {}
        self.calendar = calendar
        self.status: dict[str, pd.DataFrame] = status or {}
        self.delay = delay
        self.refuse_next = 0  # 接下来这么多次请求抛 SourceRefusedError(模拟被拒绝)
        self.calls: list[tuple] = []
        self.call_times: list[float] = []
        self.fail_next: dict[str, int] = {}  # 方法名 -> 接下来要失败的次数
        self.closed = False
        self._lock = threading.Lock()

    def _enter(self, method: str, *args) -> None:
        with self._lock:
            self.calls.append((method, *args))
            self.call_times.append(time.monotonic())
            if self.refuse_next > 0:
                self.refuse_next -= 1
                raise SourceRefusedError(f"{method} 模拟被拒绝")
            if self.fail_next.get(method, 0) > 0:
                self.fail_next[method] -= 1
                raise RuntimeError(f"{method} 模拟失败")
        if self.delay:
            time.sleep(self.delay)

    def fetch(self, dataset: str, **p):
        if dataset == "stock_list":
            return self.list_stocks()
        if dataset == "trade_calendar":
            self._enter("fetch_trade_calendar")
            return empty_trade_calendar() if self.calendar is None else self.calendar.copy()
        if dataset == "daily_status":
            self._enter("fetch_daily_status", p["symbol"], p["start"], p["end"])
            df = self.status.get(p["symbol"])
            if df is None:
                return empty_daily_status()
            days = df["trade_date"]
            mask = (days >= pd.Timestamp(p["start"])) & (days <= pd.Timestamp(p["end"]))
            return df[mask].reset_index(drop=True)
        if dataset == "daily_bars":
            return self.fetch_daily_bars(p["symbol"], p["start"], p["end"])
        if dataset == "minute_bars":
            return self.fetch_minute_bars(p["symbol"], p["freq"], p["start"], p["end"])
        if dataset == "adj_factors":
            return self.fetch_adj_factors(p["symbol"])
        raise ValueError(dataset)

    def calls_of(self, method: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == method]

    def list_stocks(self):
        self._enter("list_stocks")
        return list(self.stocks)

    def fetch_daily_bars(self, symbol, start: date, end: date):
        self._enter("fetch_daily_bars", symbol, start, end)
        df = self.daily.get(symbol)
        if df is None:
            return empty_daily_bars()
        mask = (df["trade_date"] >= pd.Timestamp(start)) & (df["trade_date"] <= pd.Timestamp(end))
        return df[mask].reset_index(drop=True)

    def fetch_minute_bars(self, symbol, freq, start: date, end: date):
        self._enter("fetch_minute_bars", symbol, freq, start, end)
        df = self.minute.get((symbol, freq))
        if df is None:
            return empty_minute_bars()
        days = df["bar_time"].dt.normalize()
        mask = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
        return df[mask].reset_index(drop=True)

    def fetch_adj_factors(self, symbol):
        self._enter("fetch_adj_factors", symbol)
        return self.factors.get(symbol, empty_adj_factors()).copy()

    def close(self):
        self.closed = True
