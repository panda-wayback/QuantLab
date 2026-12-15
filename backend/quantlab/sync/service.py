from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from quantlab.config import Settings
from quantlab.datasource import DataSources, SourceError
from quantlab.sync.errors import RangeTooLargeError, TaskCancelledError

log = logging.getLogger("quantlab.sync")

_DAILY_CHUNK_DAYS = 365  # 数据源没有声明单次请求区间时的默认值
_MINUTE_CHUNK_DAYS = 20
_KEEP_FINISHED = 200  # 每种优先级最多保留多少个已结束的任务供查询

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
_ACTIVE = (QUEUED, RUNNING)
USER, BACKFILL = "user", "backfill"
_SNAPSHOT_DATASETS = ("stock_list", "trade_calendar", "adj_factors")
_RANGE_SOURCE = {"daily": "daily_bars", "daily_status": "daily_status"}  # 其余为 minute_bars


@dataclass(frozen=True)
class TaskInfo:
    id: int
    symbol: str  # 快照任务为 key
    dataset: str
    start: date | None
    end: date | None  # 快照任务的 start、end 为 None
    state: str
    done: int  # 已完成的小段数
    total: int  # 共需要的小段数
    error: str | None = None
    priority: str = USER
    retry_after: datetime | None = None


class _Task:
    def __init__(self, id, symbol, dataset, lo, hi, freq, total, priority, snapshot=False):
        self.id = id
        self.symbol = symbol
        self.dataset = dataset
        self.lo = lo
        self.hi = hi
        self.freq = freq
        self.snapshot = snapshot
        self.priority = priority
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
            self.priority,
            getattr(self.exc, "retry_after", None) if isinstance(self.exc, SourceError) else None,
        )


def _chunks(start: date, end: date, days: int):
    cur = start
    while cur <= end:
        chunk_end = min(cur + timedelta(days=days - 1), end)
        yield cur, chunk_end
        cur = chunk_end + timedelta(days=1)


def _chunks_desc(start: date, end: date, days: int):
    """从 end 往前切,最近的小段在前。"""
    cur_end = end
    while cur_end >= start:
        s = max(start, cur_end - timedelta(days=days - 1))
        yield s, cur_end
        cur_end = s - timedelta(days=1)


class SyncService:
    """后台下载:任务排队(用户、补全两级优先级)、去重、串行取数、逐段写入。"""

    def __init__(
        self, store, sources: DataSources, settings: Settings, unknown_source: str = "unknown"
    ) -> None:
        self._store = store
        self._unknown_source = unknown_source
        self._sources = sources
        self._settings = settings
        self._cond = threading.Condition()
        self._tasks: OrderedDict[int, _Task] = OrderedDict()
        self._queues: dict[str, list[_Task]] = {USER: [], BACKFILL: []}
        self._paused = False
        self._next_id = 1
        self._closed = False
        self._worker: threading.Thread | None = None

    # ------------------------------------------------------------ 对外
    def submit(
        self,
        symbol: str,
        dataset: str,
        lo: date,
        hi: date,
        freq: int | None = None,
        priority: str = USER,
    ) -> TaskInfo | None:
        """为 [lo, hi] 里数据库缺的部分提交下载;没有缺口返回 None。"""
        _check_priority(priority)
        gaps = self._store.missing_ranges(symbol, dataset, lo, hi)
        if not gaps:
            return None
        bulk = priority == BACKFILL
        total = self._count_ranges(gaps, dataset, freq, bulk, None)
        if not bulk:
            limit = self._settings.max_fetch_requests
            if total > limit:
                raise RangeTooLargeError(
                    f"请求范围过大,请缩小起止日期(该区间需向数据源请求 {total} 次,上限 {limit} 次)"
                )
        with self._cond:
            if self._closed:
                raise RuntimeError("SyncService 已关闭")
            for t in self._tasks.values():
                if (
                    t.state in _ACTIVE
                    and not t.snapshot
                    and (t.symbol, t.dataset, t.lo, t.hi) == (symbol, dataset, lo, hi)
                ):
                    self._upgrade(t, priority)
                    return t.info()
            task = _Task(self._next_id, symbol, dataset, lo, hi, freq, total, priority)
            return self._enqueue(task)

    def submit_snapshot(self, dataset: str, key: str = "", priority: str = BACKFILL) -> TaskInfo:
        """提交一个快照型数据的获取任务;同一(数据集、key)已有未结束任务时返回它。"""
        _check_priority(priority)
        if dataset not in _SNAPSHOT_DATASETS:
            raise ValueError(f"不是快照型数据集: {dataset!r}")
        with self._cond:
            if self._closed:
                raise RuntimeError("SyncService 已关闭")
            for t in self._tasks.values():
                if t.state in _ACTIVE and t.snapshot and (t.dataset, t.symbol) == (dataset, key):
                    self._upgrade(t, priority)
                    return t.info()
            task = _Task(self._next_id, key, dataset, None, None, None, 1, priority, snapshot=True)
            return self._enqueue(task)

    def set_backfill_paused(self, paused: bool) -> None:
        with self._cond:
            self._paused = bool(paused)
            self._cond.notify_all()

    def source_status(self) -> dict[str, dict]:
        return self._sources.status()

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

    def list(self, priority: str | None = None) -> list[TaskInfo]:
        with self._cond:
            return [t.info() for t in self._tasks.values() if priority in (None, t.priority)]

    def cancel(self, task_id: int) -> TaskInfo | None:
        """取消排队中的任务立即生效;进行中的任务取完当前一小段即停;已结束的原样返回。不存在返回 None。"""
        with self._cond:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task.state == QUEUED:
                self._queues[task.priority].remove(task)
                task.state = CANCELLED
                self._cond.notify_all()
            elif task.state == RUNNING:
                task.cancel_requested = True
            return task.info()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            for q in self._queues.values():
                for t in q:
                    t.state = CANCELLED
                q.clear()
            for t in self._tasks.values():
                if t.state == RUNNING:
                    t.cancel_requested = True
            self._cond.notify_all()
            worker = self._worker
        if worker is not None:
            worker.join(timeout=10)

    # ------------------------------------------------------------ 内部
    def _enqueue(self, task: _Task) -> TaskInfo:
        self._next_id += 1
        self._tasks[task.id] = task
        self._queues[task.priority].append(task)
        self._trim()
        self._ensure_worker()
        self._cond.notify_all()
        return task.info()

    def _upgrade(self, task: _Task, priority: str) -> None:
        """同一任务被更高优先级再次提交:升为用户优先级(排队中的移到用户队列)。"""
        if priority == USER and task.priority == BACKFILL:
            if task.state == QUEUED:
                self._queues[BACKFILL].remove(task)
                self._queues[USER].append(task)
            task.priority = USER
            self._cond.notify_all()

    def _span_days(self, dataset: str, freq, bulk: bool) -> int:
        """各候选源的单次最大区间里最小的那个(保证任何一个候选源都接得住)。"""
        if freq is None:
            name = _RANGE_SOURCE[dataset]
            return self._sources.max_span_days(name, None, bulk) or _DAILY_CHUNK_DAYS
        return self._sources.max_span_days("minute_bars", freq, bulk) or _MINUTE_CHUNK_DAYS

    def _source_dataset(self, dataset: str, freq) -> str:
        """区间型任务对应的数据源数据集名。"""
        return _RANGE_SOURCE[dataset] if freq is None else "minute_bars"

    def _count_ranges(self, ranges, dataset, freq, backfill, excluded) -> int:
        """按当前可用的源算这些范围需要几段。"""
        name = self._source_dataset(dataset, freq)
        n = 0
        for a, b in ranges:
            if a > b:
                continue
            chunks = self._sources.plan(name, a, b, freq=freq, bulk=backfill, exclude=excluded)
            if chunks:
                n += len(chunks)
            else:
                days = self._span_days(dataset, freq, backfill)
                n += len(list(_chunks_desc(a, b, days) if backfill else _chunks(a, b, days)))
        return n

    def _trim(self) -> None:
        for prio in (USER, BACKFILL):
            finished = [i for i, t in self._tasks.items() if t.priority == prio and t.state not in _ACTIVE]
            for i in finished[: max(0, len(finished) - _KEEP_FINISHED)]:
                del self._tasks[i]

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="quantlab-sync", daemon=True)
            self._worker.start()

    def _next_task(self) -> _Task | None:
        """调用时持有锁:用户任务先于补全任务;用户任务最近提交的先做,补全任务按提交先后。"""
        if self._queues[USER]:
            return self._queues[USER].pop()
        if self._queues[BACKFILL] and not self._paused:
            return self._queues[BACKFILL].pop(0)
        return None

    def _loop(self) -> None:
        while True:
            with self._cond:
                task = None
                while not self._closed:
                    task = self._next_task()
                    if task is not None:
                        break
                    self._cond.wait()
                if self._closed:
                    return
                task.state = RUNNING
                self._cond.notify_all()
            try:
                self._run(task)
                state, exc = DONE, None
            except _Yield:
                with self._cond:
                    if task.priority == BACKFILL:
                        task.state = QUEUED
                        self._queues[BACKFILL].insert(0, task)
                    else:  # 让路期间被升为用户优先级
                        task.state = QUEUED
                        self._queues[USER].append(task)
                    self._cond.notify_all()
                continue
            except _Stopped:
                state, exc = CANCELLED, None
            except Exception as e:  # noqa: BLE001 任何失败都记在任务上
                log.warning("下载任务 %s 失败: %s", task.id, e)
                state, exc = FAILED, e
            with self._cond:
                task.state = state
                task.exc = exc
                self._trim()
                self._cond.notify_all()

    def _stop_requested(self, task: _Task) -> bool:
        with self._cond:
            return task.cancel_requested or self._closed

    def _should_yield(self, task: _Task) -> bool:
        with self._cond:
            if task.priority != BACKFILL:
                return False
            return bool(self._queues[USER]) or self._paused

    def _fetch(self, task: _Task, dataset: str, **params):
        if task.priority == BACKFILL:
            return self._sources.fetch(dataset, low_priority=True, **params)
        return self._sources.fetch(dataset, **params)

    def _fetch_from(self, task: _Task, dataset: str, source: str, **params):
        """只向指定的源取这一段。取数失败由调用方换源并重新切分。"""
        if task.priority == BACKFILL:
            return self._sources.fetch(dataset, only=[source], low_priority=True, **params)
        return self._sources.fetch(dataset, only=[source], **params)

    def _run(self, task: _Task) -> None:
        if task.snapshot:
            return self._run_snapshot(task)
        sym, dataset, freq = task.symbol, task.dataset, task.freq
        # 排队期间别的任务可能已补上一部分:开始时重新算缺口
        gaps = self._store.missing_ranges(sym, dataset, task.lo, task.hi)
        backfill = task.priority == BACKFILL
        # 补全从最近的缺口开始,用户任务从最早的缺口开始
        ranges = list(reversed(gaps)) if backfill else list(gaps)
        with self._cond:
            task.total = task.done + self._count_ranges(ranges, dataset, freq, backfill, None)
        if not ranges:
            return
        if self._stop_requested(task):
            raise _Stopped
        if not (backfill and dataset in ("daily", "daily_status")) and dataset != "daily_status":
            self._refresh_factors(sym)
        for a, b in ranges:
            self._run_range(task, sym, dataset, freq, a, b, backfill)

    def _run_range(self, task: _Task, sym, dataset, freq, a, b, backfill) -> None:
        """取一个缺口区间:按实际会用到的源切段;某个源取数失败就排除它,按新源能力重切。"""
        name = self._source_dataset(dataset, freq)
        excluded: set[str] = set()
        lo, hi = a, b
        last_error: Exception | None = None
        while (hi >= lo) if backfill else (lo <= hi):
            if self._stop_requested(task):
                raise _Stopped
            chunks = self._sources.plan(
                name, lo, hi, freq=freq, bulk=backfill, exclude=list(excluded)
            )
            if not chunks:
                if last_error is not None:
                    raise last_error
                raise SourceError(f"没有数据源能提供 {name}")
            src, s, e = chunks[-1] if backfill else chunks[0]
            try:
                self._fetch_chunk(task, src, sym, dataset, freq, s, e)
            except SourceError as exc:
                # 这个源取不了这一段:排除它,按下一个源的能力重新切分
                excluded.add(src)
                last_error = exc
                self._retotal(task, dataset, freq, backfill, lo, hi, excluded)
                continue
            if backfill:
                hi = s - timedelta(days=1)
            else:
                lo = e + timedelta(days=1)
            with self._cond:
                task.done += 1
            if self._should_yield(task) and ((hi >= lo) if backfill else (lo <= hi)):
                raise _Yield

    def _retotal(self, task: _Task, dataset, freq, backfill, lo, hi, excluded) -> None:
        """排除掉一个源后重新算剩余段数,让进度总数与实际一致。"""
        if (hi < lo) if backfill else (lo > hi):
            return
        with self._cond:
            task.total = task.done + self._count_ranges(
                [(lo, hi)], dataset, freq, backfill, list(excluded)
            )

    def _fetch_chunk(self, task: _Task, src: str, sym, dataset, freq, s: date, e: date) -> None:
        if dataset == "daily":
            df, source = self._fetch_from(task, "daily_bars", src, symbol=sym, start=s, end=e)
            self._store.save_daily_bars(df, source)
        elif dataset == "daily_status":
            df, source = self._fetch_from(task, "daily_status", src, symbol=sym, start=s, end=e)
            self._store.save_daily_status(df, source)
        else:
            df, source = self._fetch_from(
                task, "minute_bars", src, symbol=sym, freq=freq, start=s, end=e
            )
            self._store.save_minute_bars(df, source)
        self._store.mark_covered(sym, dataset, s, e, source=source)

    def _run_snapshot(self, task: _Task) -> None:
        if self._stop_requested(task):
            raise _Stopped
        dataset, key = task.dataset, task.symbol
        if dataset == "stock_list":
            data, source = self._fetch(task, "stock_list")
            self._store.save_stocks(data, source)
        elif dataset == "trade_calendar":
            data, source = self._fetch(task, "trade_calendar")
            self._store.save_trade_calendar(data, source)
        else:
            data, source = self._fetch(task, "adj_factors", symbol=key)
            self._store.save_adj_factors(key, data, source)
        with self._cond:
            task.done = 1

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


def _check_priority(priority: str) -> None:
    if priority not in (USER, BACKFILL):
        raise ValueError(f"priority 必须是 'user' 或 'backfill': {priority!r}")


class _Stopped(Exception):
    pass


class _Yield(Exception):
    pass
