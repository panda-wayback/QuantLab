from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, timedelta

from quantlab.config import Settings
from quantlab.datasource import DataSources, SourceError
from quantlab.sync.errors import RangeTooLargeError, TaskCancelledError

log = logging.getLogger("quantlab.sync")

_DAILY_CHUNK_DAYS = 365  # 数据源没有声明单次请求区间时的默认值
_MINUTE_CHUNK_DAYS = 20
_KEEP_FINISHED = 200  # 最多保留多少个已结束的任务供查询

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
_ACTIVE = (QUEUED, RUNNING)


@dataclass(frozen=True)
class TaskInfo:
    id: int
    symbol: str
    dataset: str  # daily | minute_5 | minute_15 | minute_30 | minute_60
    start: date
    end: date
    state: str
    done: int  # 已完成的小段数
    total: int  # 共需要的小段数
    error: str | None = None


class _Task:
    def __init__(self, id: int, symbol: str, dataset: str, lo: date, hi: date, freq, total: int):
        self.id = id
        self.symbol = symbol
        self.dataset = dataset
        self.lo = lo
        self.hi = hi
        self.freq = freq
        self.state = QUEUED
        self.done = 0
        self.total = total
        self.exc: Exception | None = None
        self.cancel_requested = False

    def info(self) -> TaskInfo:
        return TaskInfo(
            self.id, self.symbol, self.dataset, self.lo, self.hi,
            self.state, self.done, self.total,
            None if self.exc is None else str(self.exc),
        )


def _chunks(start: date, end: date, days: int):
    cur = start
    while cur <= end:
        chunk_end = min(cur + timedelta(days=days - 1), end)
        yield cur, chunk_end
        cur = chunk_end + timedelta(days=1)


class SyncService:
    """后台下载:缺口任务排队、去重、串行取数、逐段写入。"""

    def __init__(
        self, store, sources: DataSources, settings: Settings, unknown_source: str = "unknown"
    ) -> None:
        self._store = store
        self._unknown_source = unknown_source
        self._sources = sources
        self._settings = settings
        self._cond = threading.Condition()
        self._tasks: OrderedDict[int, _Task] = OrderedDict()
        self._queue: list[_Task] = []
        self._next_id = 1
        self._closed = False
        self._worker: threading.Thread | None = None

    # ------------------------------------------------------------ 对外
    def submit(
        self, symbol: str, dataset: str, lo: date, hi: date, freq: int | None = None
    ) -> TaskInfo | None:
        """为 [lo, hi] 里数据库缺的部分提交下载;没有缺口返回 None。"""
        gaps = self._store.missing_ranges(symbol, dataset, lo, hi)
        if not gaps:
            return None
        total = self._count(gaps, freq)
        limit = self._settings.max_fetch_requests
        if total > limit:
            raise RangeTooLargeError(
                f"请求范围过大,请缩小起止日期(该区间需向数据源请求 {total} 次,上限 {limit} 次)"
            )
        with self._cond:
            if self._closed:
                raise RuntimeError("SyncService 已关闭")
            for t in self._tasks.values():
                if t.state in _ACTIVE and (t.symbol, t.dataset, t.lo, t.hi) == (symbol, dataset, lo, hi):
                    return t.info()
            task = _Task(self._next_id, symbol, dataset, lo, hi, freq, total)
            self._next_id += 1
            self._tasks[task.id] = task
            self._queue.append(task)
            self._trim()
            self._ensure_worker()
            self._cond.notify_all()
            return task.info()

    def wait(self, task_id: int, timeout: float | None = None) -> TaskInfo:
        """等任务结束;失败时抛出原错误(如 SourceError),被取消时抛 TaskCancelledError。"""
        with self._cond:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            if not self._cond.wait_for(lambda: task.state not in _ACTIVE, timeout):
                raise TimeoutError(f"等待下载任务 {task_id} 超时")
            if task.state == FAILED and task.exc is not None:
                raise task.exc
            if task.state == CANCELLED:
                raise TaskCancelledError(f"下载任务 {task_id} 已取消")
            return task.info()

    def get(self, task_id: int) -> TaskInfo | None:
        with self._cond:
            task = self._tasks.get(task_id)
            return None if task is None else task.info()

    def list(self) -> list[TaskInfo]:
        with self._cond:
            return [t.info() for t in self._tasks.values()]

    def cancel(self, task_id: int) -> TaskInfo | None:
        """取消排队中的任务立即生效;进行中的任务取完当前一小段即停;已结束的原样返回。不存在返回 None。"""
        with self._cond:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task.state == QUEUED:
                self._queue.remove(task)
                task.state = CANCELLED
                self._cond.notify_all()
            elif task.state == RUNNING:
                task.cancel_requested = True
            return task.info()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            for t in self._queue:
                t.state = CANCELLED
            self._queue.clear()
            for t in self._tasks.values():
                if t.state == RUNNING:
                    t.cancel_requested = True
            self._cond.notify_all()
            worker = self._worker
        if worker is not None:
            worker.join(timeout=10)

    # ------------------------------------------------------------ 内部
    def _count(self, gaps, freq) -> int:
        days = self._span_days(freq)
        return sum(len(list(_chunks(a, b, days))) for a, b in gaps)

    def _span_days(self, freq) -> int:
        if freq is None:
            return self._sources.max_span_days("daily_bars") or _DAILY_CHUNK_DAYS
        return self._sources.max_span_days("minute_bars", freq) or _MINUTE_CHUNK_DAYS

    def _trim(self) -> None:
        finished = [i for i, t in self._tasks.items() if t.state not in _ACTIVE]
        for i in finished[: max(0, len(finished) - _KEEP_FINISHED)]:
            del self._tasks[i]

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="quantlab-sync", daemon=True)
            self._worker.start()

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                task = self._queue.pop()  # 最近提交的优先
                task.state = RUNNING
                self._cond.notify_all()
            try:
                self._run(task)
                state, exc = DONE, None
            except _Stopped:
                state, exc = CANCELLED, None
            except Exception as e:  # noqa: BLE001 任何失败都记在任务上
                log.warning("下载任务 %s 失败: %s", task.id, e)
                state, exc = FAILED, e
            with self._cond:
                task.state = state
                task.exc = exc
                self._cond.notify_all()

    def _stop_requested(self, task: _Task) -> bool:
        with self._cond:
            return task.cancel_requested or self._closed

    def _run(self, task: _Task) -> None:
        sym, dataset, freq = task.symbol, task.dataset, task.freq
        # 排队期间别的任务可能已补上一部分:开始时重新算缺口
        gaps = self._store.missing_ranges(sym, dataset, task.lo, task.hi)
        days = self._span_days(freq)
        plan = [s for g in gaps for s in _chunks(g[0], g[1], days)]
        with self._cond:
            task.total = len(plan)
            task.done = 0
        if not plan:
            return
        if self._stop_requested(task):
            raise _Stopped
        self._refresh_factors(sym)
        for s, e in plan:
            if self._stop_requested(task):
                raise _Stopped
            if freq is None:
                df, source = self._sources.fetch("daily_bars", symbol=sym, start=s, end=e)
                self._store.save_daily_bars(df, source)
            else:
                df, source = self._sources.fetch(
                    "minute_bars", symbol=sym, freq=freq, start=s, end=e
                )
                self._store.save_minute_bars(df, source)
            self._store.mark_covered(sym, dataset, s, e, source=source)
            with self._cond:
                task.done += 1

    def _refresh_factors(self, sym: str) -> None:
        """刷新复权因子。不同数据源的因子口径不同,所以整体来自同一个源:
        库里已有某个源的因子时只向该源刷新,失败则保留已有因子;库里没有时按优先级取。"""
        current = self._store.adj_factor_source(sym)
        if current is None:
            df, source = self._sources.fetch("adj_factors", symbol=sym)
            self._store.save_adj_factors(sym, df, source)
            return
        owner = self._sources.primary("adj_factors") if current == self._unknown_source else current
        try:
            df, source = self._sources.fetch("adj_factors", only=[owner], symbol=sym)
        except SourceError as e:
            log.warning("复权因子刷新失败,保留已有因子(来源 %s): %s", current, e)
            return
        self._store.save_adj_factors(sym, df, source)


class _Stopped(Exception):
    pass
