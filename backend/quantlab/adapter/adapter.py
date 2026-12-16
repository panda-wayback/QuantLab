from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from quantlab.adapter.errors import StockNotFoundError
from quantlab.config import Settings
from quantlab.datasource import DataSources, SourceError
from quantlab.db import ADJUSTS, UNKNOWN_SOURCE, Database, InvalidAdjustError
from quantlab.models import MINUTE_FREQS, InvalidFreqError, StockInfo, normalize_symbol
from quantlab.sync import SyncService, TaskInfo

log = logging.getLogger("quantlab.adapter")
_BEIJING = ZoneInfo("Asia/Shanghai")


def _beijing_now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    return value


FETCH_MODES = ("none", "background", "wait")


@dataclass(frozen=True)
class BarsResult:
    """一次读取的结果。"""

    bars: pd.DataFrame
    missing: list[tuple[date, date]] = field(default_factory=list)  # 本地没获取过的日期范围
    tasks: list[TaskInfo] = field(default_factory=list)  # 为缺失部分提交或复用的后台下载任务


class Adapter:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        sources=None,
        now: Callable[[], datetime] | None = None,
        sync: SyncService | None = None,
    ) -> None:
        self._db = db
        self._settings = settings
        self._now = now or _beijing_now
        if isinstance(sources, DataSources):
            self._sources = sources
        elif sources is None:
            self._sources = DataSources(settings, now=self._now, state=db)
        else:
            plugins = list(sources) if isinstance(sources, (list, tuple)) else [sources]
            self._sources = DataSources(settings, plugins=plugins, now=self._now, state=db)
        self._owns_sync = sync is None  # 传入的 sync 与数据源由创建者关闭
        self._sync = sync or SyncService(db, self._sources, settings, unknown_source=UNKNOWN_SOURCE)
        self._stock_lock = threading.Lock()

    # ------------------------------------------------------------ 对外
    def get_stocks(
        self,
        status: str | None = None,
        exchange: str | None = None,
        keyword: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[StockInfo]:
        self._ensure_stocks()
        return self._db.list_stocks(status, exchange, keyword, limit, offset)

    def get_stock(self, symbol: str) -> StockInfo:
        sym = normalize_symbol(symbol)
        self._ensure_stocks()
        stock = self._db.get_stock(sym)
        if stock is None:
            raise StockNotFoundError(f"股票不在股票列表中: {sym}")
        return stock

    def get_daily_bars(
        self,
        symbol: str,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
    ) -> pd.DataFrame:
        """阻塞到补齐再返回(等同 read_daily_bars(fetch='wait').bars)。"""
        return self.read_daily_bars(symbol, start, end, adjust, fetch="wait").bars

    def get_minute_bars(
        self,
        symbol: str,
        freq: int,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
        limit: int | None = None,
        offset: int = 0,
    ) -> pd.DataFrame:
        return self.read_minute_bars(
            symbol, freq, start, end, adjust, limit, offset, fetch="wait"
        ).bars

    def read_daily_bars(
        self,
        symbol: str,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
        fetch: str = "background",
    ) -> BarsResult:
        self._check_adjust(adjust)
        self._check_fetch(fetch)
        stock = self.get_stock(symbol)
        s = self._settings
        earliest = max(s.history_start, stock.list_date or s.history_start)
        lo, hi = self._clip(start, end, earliest)
        tasks, missing = self._ensure(stock.symbol, "daily", lo, hi, None, fetch)
        bars = self._db.query_daily_bars(stock.symbol, lo, hi, adjust)
        return BarsResult(bars, missing, tasks)

    def read_minute_bars(
        self,
        symbol: str,
        freq: int,
        start: date | None = None,
        end: date | None = None,
        adjust: str = "none",
        limit: int | None = None,
        offset: int = 0,
        fetch: str = "background",
    ) -> BarsResult:
        if freq not in MINUTE_FREQS:
            raise InvalidFreqError(f"不支持的分钟周期: {freq!r},仅支持 {list(MINUTE_FREQS)}")
        self._check_adjust(adjust)
        self._check_fetch(fetch)
        stock = self.get_stock(symbol)
        s = self._settings
        earliest = max(s.minute_history_start, stock.list_date or s.minute_history_start)
        lo, hi = self._clip(start, end, earliest)
        # 15/30/60 由 5 分钟合成,缺口与下载一律按 minute_5 计算
        tasks, missing = self._ensure(stock.symbol, "minute_5", lo, hi, 5, fetch)
        bars = self._db.query_minute_bars(stock.symbol, freq, lo, hi, adjust, limit, offset)
        return BarsResult(bars, missing, tasks)

    def get_task(self, task_id: int) -> TaskInfo | None:
        info = self._sync.get(task_id)
        return info if info is not None and info.priority == "user" else None

    def list_tasks(self) -> list[TaskInfo]:
        return self._sync.list("user")

    def cancel_task(self, task_id: int) -> TaskInfo | None:
        if self.get_task(task_id) is None:
            return None
        return self._sync.cancel(task_id)

    def close(self) -> None:
        if self._owns_sync:
            self._sync.close()
            self._sources.close()

    # ------------------------------------------------------------ 内部
    @staticmethod
    def _check_adjust(adjust: str) -> None:
        if adjust not in ADJUSTS:
            raise InvalidAdjustError(f"adjust 必须是 {list(ADJUSTS)} 之一: {adjust!r}")

    def _latest_closed_day(self) -> date:
        now = self._now()
        today = now.date()
        return today if now.hour >= self._settings.close_hour else today - timedelta(days=1)

    def _clip(self, start, end, earliest: date) -> tuple[date, date]:
        latest = self._latest_closed_day()
        lo = max(_as_date(start), earliest) if start is not None else earliest
        hi = min(_as_date(end), latest) if end is not None else latest
        return lo, hi

    def _ensure_stocks(self) -> None:
        with self._stock_lock:
            if not self._db.snapshot_stale("stock_list", now=self._now()):
                return
            try:
                stocks, source = self._sources.fetch("stock_list")
            except SourceError:
                if self._db.stocks_updated_at() is None:
                    raise
                return  # 更新失败但已有旧列表,继续使用
            self._db.save_stocks(stocks, source)

    @staticmethod
    def _check_fetch(fetch: str) -> None:
        if fetch not in FETCH_MODES:
            raise ValueError(f"fetch 必须是 {list(FETCH_MODES)} 之一: {fetch!r}")

    def _ensure(self, sym: str, dataset: str, lo: date, hi: date, freq, fetch: str):
        """按 fetch 模式处理 [lo, hi] 的缺口,返回 (任务列表, 之后仍缺的范围)。"""
        if lo > hi:
            return [], []
        tasks: list[TaskInfo] = []
        if fetch != "none":
            task = self._sync.submit(sym, dataset, lo, hi, freq)
            if task is not None:
                tasks.append(task)
                if fetch == "wait":
                    self._sync.wait(task.id)
        missing = self._db.missing_ranges(sym, dataset, lo, hi)
        return ([] if fetch == "wait" else tasks), missing
