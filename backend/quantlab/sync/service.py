from __future__ import annotations

import logging
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from quantlab.config import Settings
from quantlab.datasource import DataSources, SourceError
from quantlab.sync.errors import RangeTooLargeError, TaskCancelledError

log = logging.getLogger("quantlab.sync")

_BEIJING = timezone(timedelta(hours=8))
_DAILY_CHUNK_DAYS = 365  # 数据源没有声明单次请求区间时的默认值
_MINUTE_CHUNK_DAYS = 20
# 补全大段上限:再大也拆开,否则一次请求可拖很久、用户任务无法插队
_MAX_BACKFILL_CHUNK_DAYS = 500
_KEEP_FINISHED = 200  # 每种优先级最多保留多少个已结束的任务供查询
_ATTEMPT_FAIL_KEEP = 100
_ACTIVITY_KINDS = ("running", "recent", "failed")


def _beijing_now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
_ACTIVE = (QUEUED, RUNNING)
USER, BACKFILL = "user", "backfill"
_SNAPSHOT_DATASETS = ("stock_list", "trade_calendar", "adj_factors")
_RANGE_SOURCE = {
    "daily": "daily_bars",
    "daily_status": "daily_status",
    "minute_5": "minute_bars",
}  # 分钟数据只取 5 分钟,15/30/60 由 db 查询时合成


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
        self.excluded: set[str] = set()  # 取数失败、本任务不再使用的数据源
        self.current_source: str | None = None
        self.last_source: str | None = None
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None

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
    """后台下载:任务排队(用户、补全两级优先级)、去重、每个数据源一个消费者并行取数、逐段写入。"""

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
        self._workers: list[threading.Thread] = []
        self._busy: set[str] = set()  # 正在执行任务的源名字
        self._attempt_failures: deque[dict] = deque(maxlen=_ATTEMPT_FAIL_KEEP)
        self._done_today = 0
        self._failed_today = 0
        self._today: date = _beijing_now().date()
        # 观察快照:干活的线程发布,订阅方只读,不抢 _cond
        self._obs_lock = threading.Lock()
        self._obs: dict = {
            "queue": {
                "queued_user": 0,
                "queued_backfill": 0,
                "running": 0,
                "done_today": 0,
                "failed_today": 0,
            },
            "queued": 0,
            "queued_items": [],
            "currents": {},
            "running": [],
            "recent": [],
            "failed": [],
        }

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
                if t.state not in _ACTIVE or t.snapshot:
                    continue
                if (t.symbol, t.dataset) != (symbol, dataset):
                    continue
                # 完全同一区间 → 复用并升优先级
                if (t.lo, t.hi) == (lo, hi):
                    self._upgrade(t, priority)
                    return t.info()
                # 用户查看落在已有未结束任务的覆盖范围内 → 升为高优并复用(避免另排一条干等)
                if (
                    priority == USER
                    and t.lo is not None
                    and t.hi is not None
                    and t.lo <= lo
                    and t.hi >= hi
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
            self._kick()

    def source_status(self) -> dict[str, dict]:
        return self._sources.status()

    def queue_summary(self) -> dict[str, int]:
        """订阅快照:不抢工作锁。"""
        with self._obs_lock:
            return dict(self._obs["queue"])

    def consumers(self) -> dict[str, dict]:
        """订阅快照 + 数据源状态(锁外);不抢工作锁。"""
        status = self._sources.status()
        with self._obs_lock:
            currents = dict(self._obs["currents"])
            queued = self._obs["queued"]
        out = {}
        for name in self._sources.source_names():
            st = status.get(name, {})
            until = st.get("cooldown_until")
            out[name] = {
                "state": "cooling" if until is not None else "normal",
                "cooldown_until": until,
                "requests_today": int(st.get("requests_today", 0)),
                "budget_remaining": st.get("budget_remaining"),
                "claimable": queued,
                "current": currents.get(name),
            }
        return out

    def activity(self, kind: str, limit: int = 50) -> list[dict]:
        """订阅快照:不抢工作锁。"""
        if kind not in _ACTIVITY_KINDS:
            raise ValueError(f"kind 必须是 {list(_ACTIVITY_KINDS)} 之一: {kind!r}")
        limit = max(1, min(int(limit), 200))
        with self._obs_lock:
            items = list(self._obs[kind])
        if kind == "running":
            # 耗时按读的时刻重算,其余字段来自快照
            now = _beijing_now()
            refreshed = []
            for it in items:
                row = dict(it)
                started = row.pop("_started_at", None)
                if started is not None:
                    row["elapsed_seconds"] = max(0.0, (now - started).total_seconds())
                refreshed.append(row)
            items = refreshed
        return items[:limit]

    def view(self, limit: int = 50) -> dict:
        """整页观察快照:队列摘要 + 各源 + 排队/在途/最近完成/失败;不抢工作锁。"""
        limit = max(1, min(int(limit), 200))
        status = self._sources.status()
        with self._obs_lock:
            queue = dict(self._obs["queue"])
            currents = dict(self._obs["currents"])
            queued_count = int(self._obs["queued"])
            queued_items = list(self._obs.get("queued_items", []))
            running = list(self._obs["running"])
            recent = list(self._obs["recent"])
            failed = list(self._obs["failed"])
        now = _beijing_now()

        def _refresh(it: dict) -> dict:
            row = dict(it)
            started = row.pop("_started_at", None)
            if started is not None:
                row["elapsed_seconds"] = max(0.0, (now - started).total_seconds())
            return row

        workers = {}
        for name in self._sources.source_names():
            st = status.get(name, {})
            until = st.get("cooldown_until")
            cur = currents.get(name)
            workers[name] = {
                "state": "cooling" if until is not None else "normal",
                "cooldown_until": until,
                "requests_today": int(st.get("requests_today", 0)),
                "budget_remaining": st.get("budget_remaining"),
                "claimable": queued_count,
                "current": None if cur is None else _refresh(cur),
            }
        return {
            "queue": queue,
            "workers": workers,
            "queued": [_refresh(it) for it in queued_items[:limit]],
            "queued_total": queued_count,
            "running": [_refresh(it) for it in running[:limit]],
            "recent": [dict(it) for it in recent[:limit]],
            "failed": [dict(it) for it in failed[:limit]],
        }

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
                self._kick()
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
            self._kick()
            workers = list(self._workers)
        for worker in workers:
            worker.join(timeout=10)

    # ------------------------------------------------------------ 内部
    def _kick(self) -> None:
        """调用时持有 _cond:发布观察快照并唤醒工人。"""
        self._publish_obs()
        self._cond.notify_all()

    def _publish_obs(self) -> None:
        """调用时持有 _cond:把当前队列/在途等打成只读快照,供订阅方无锁阅读。"""
        self._roll_today()
        running = [
            self._activity_item(t, source=t.current_source, for_obs=True)
            for t in self._tasks.values()
            if t.state == RUNNING
        ]
        running.sort(key=lambda x: x.get("at") or datetime.min, reverse=True)
        recent = [
            self._activity_item(t, source=t.last_source)
            for t in self._tasks.values()
            if t.state == DONE
        ]
        recent.sort(key=lambda x: x.get("at") or datetime.min, reverse=True)
        failed = list(self._attempt_failures)
        failed.reverse()
        currents = {
            t.current_source: self._activity_item(t, source=t.current_source, for_obs=True)
            for t in self._tasks.values()
            if t.state == RUNNING and t.current_source
        }
        # 排队展示顺序与领任务一致:用户最近提交优先,补全按提交先后
        queued_items = [
            self._activity_item(t, source=None)
            for t in reversed(self._queues[USER])
        ] + [
            self._activity_item(t, source=None)
            for t in self._queues[BACKFILL]
        ]
        queued = len(queued_items)
        snap = {
            "queue": {
                "queued_user": len(self._queues[USER]),
                "queued_backfill": len(self._queues[BACKFILL]),
                "running": sum(1 for t in self._tasks.values() if t.state == RUNNING),
                "done_today": self._done_today,
                "failed_today": self._failed_today,
            },
            "queued": queued,
            "queued_items": queued_items[:50],
            "currents": currents,
            "running": running[:50],
            "recent": recent[:50],
            "failed": failed[:50],
        }
        with self._obs_lock:
            self._obs = snap

    def _enqueue(self, task: _Task) -> TaskInfo:
        self._next_id += 1
        self._tasks[task.id] = task
        self._queues[task.priority].append(task)
        self._trim()
        self._ensure_workers()
        self._kick()
        return task.info()

    def _upgrade(self, task: _Task, priority: str) -> None:
        """同一任务被更高优先级再次提交:升为用户优先级(排队中的移到用户队列)。"""
        if priority == USER and task.priority == BACKFILL:
            if task.state == QUEUED:
                self._queues[BACKFILL].remove(task)
                self._queues[USER].append(task)
            task.priority = USER
            self._kick()

    def _span_days(self, dataset: str, freq, bulk: bool) -> int:
        """各候选源的单次最大区间里最小的那个(保证任何一个候选源都接得住)。"""
        name = _RANGE_SOURCE[dataset]
        if freq is None:
            return self._sources.max_span_days(name, None, bulk) or _DAILY_CHUNK_DAYS
        return self._sources.max_span_days(name, freq, bulk) or _MINUTE_CHUNK_DAYS

    def _source_dataset(self, dataset: str, freq) -> str:
        """区间型任务对应的数据源数据集名。"""
        return _RANGE_SOURCE[dataset]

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

    def _roll_today(self) -> None:
        """调用时持有锁:跨北京时间自然日则今日计数归零。"""
        today = _beijing_now().date()
        if today != self._today:
            self._today = today
            self._done_today = 0
            self._failed_today = 0

    def _activity_item(self, task: _Task, source: str | None, *, for_obs: bool = False) -> dict:
        now = _beijing_now()
        elapsed = None
        at = task.finished_at or task.started_at
        if task.state == RUNNING and task.started_at is not None:
            elapsed = max(0.0, (now - task.started_at).total_seconds())
            at = task.started_at
        elif task.started_at is not None and task.finished_at is not None:
            elapsed = max(0.0, (task.finished_at - task.started_at).total_seconds())
        item = {
            "id": task.id,
            "source": source,
            "priority": task.priority,
            "dataset": task.dataset,
            "symbol": task.symbol,
            "start": task.lo,
            "end": task.hi,
            "state": task.state,
            "error": None if task.exc is None else str(task.exc),
            "elapsed_seconds": elapsed,
            "at": at,
        }
        if for_obs and task.started_at is not None:
            item["_started_at"] = task.started_at
        return item

    def _record_attempt_failure(self, task: _Task, source: str, exc: BaseException | None) -> None:
        """调用时持有锁:写入消费失败环缓。"""
        self._attempt_failures.append(
            {
                "id": task.id,
                "source": source,
                "priority": task.priority,
                "dataset": task.dataset,
                "symbol": task.symbol,
                "start": task.lo,
                "end": task.hi,
                "state": "failed",
                "error": None if exc is None else str(exc),
                "elapsed_seconds": None,
                "at": _beijing_now(),
            }
        )

    def _trim(self) -> None:
        for prio in (USER, BACKFILL):
            finished = [i for i, t in self._tasks.items() if t.priority == prio and t.state not in _ACTIVE]
            for i in finished[: max(0, len(finished) - _KEEP_FINISHED)]:
                del self._tasks[i]

    def _ensure_workers(self) -> None:
        names = self._sources.source_names()
        if len(self._workers) == len(names):
            return
        started = {t.name for t in self._workers}
        for name in names:
            thread_name = f"quantlab-sync-{name}"
            if thread_name in started:
                continue
            t = threading.Thread(target=self._loop, args=(name,), name=thread_name, daemon=True)
            t.start()
            self._workers.append(t)

    # ---- 每个数据源一个消费者:能做什么由数据源能力声明决定 ----
    def _cap_query(self, task: _Task) -> tuple[str, dict]:
        """取数时对应的(数据源数据集名, 能力判断参数)。"""
        if task.snapshot:
            if task.dataset == "adj_factors":
                return task.dataset, {"symbol": task.symbol}
            return task.dataset, {}
        return self._source_dataset(task.dataset, task.freq), {
            "freq": task.freq, "start": task.lo, "end": task.hi,
        }

    def _can_handle(self, task: _Task, source: str) -> bool:
        name, params = self._cap_query(task)
        return self._sources.can_cover(name, source, **params)

    def _available_sources(self, task: _Task) -> list[str]:
        name, params = self._cap_query(task)
        return [s for s in self._sources.capable_sources(name, **params) if s not in task.excluded]

    def _cooling_sources(self) -> frozenset[str]:
        """锁外调用:当前仍在冷却的源。"""
        now = _beijing_now()
        out: set[str] = set()
        for name, st in self._sources.status().items():
            until = st.get("cooldown_until")
            if until is not None and until > now:
                out.add(name)
        return frozenset(out)

    def _source_idle(self, source: str, cooling: frozenset[str]) -> bool:
        """未在取数且未冷却。cooling 在锁外算好传入,禁止在锁内调 status()。"""
        return source not in self._busy and source not in cooling

    def _is_preferred(self, task: _Task, source: str, cooling: frozenset[str]) -> bool:
        """在空闲(且未冷却)且能做这个任务的源里,按优先级第一个源才有资格领它。"""
        for s in self._available_sources(task):
            if not self._source_idle(s, cooling):
                continue
            return s == source
        return False

    def _user_waiting_for(self, source: str) -> bool:
        """调用时持有锁:是否有该源能做的用户任务在排队。"""
        return any(
            source not in t.excluded and self._can_handle(t, source)
            for t in self._queues[USER]
        )

    def _next_task(self, source: str, cooling: frozenset[str]) -> _Task | None:
        """调用时持有锁:为这个消费者领一个它空闲时能做的任务。
        用户任务先于补全任务;用户任务最近提交的先做,补全任务按提交先后。"""
        for task in reversed(self._queues[USER]):
            if source in task.excluded or not self._can_handle(task, source):
                continue
            if not self._is_preferred(task, source, cooling):
                continue
            self._queues[USER].remove(task)
            return task
        if not self._paused:
            for task in self._queues[BACKFILL]:
                if source in task.excluded or not self._can_handle(task, source):
                    continue
                if not self._is_preferred(task, source, cooling):
                    continue
                self._queues[BACKFILL].remove(task)
                return task
        return None

    def _requeue(self, task: _Task) -> None:
        """调用时持有锁:任务回到排队状态(补全回队首,用户回队尾=最近提交优先)。"""
        task.state = QUEUED
        if task.priority == BACKFILL:
            self._queues[BACKFILL].insert(0, task)
        else:
            self._queues[USER].append(task)

    def _loop(self, source: str) -> None:
        while True:
            # 冷却集合在锁外算,避免持锁调 status 把观察接口堵死
            cooling = self._cooling_sources()
            with self._cond:
                if self._closed:
                    return
                task = self._next_task(source, cooling)
                if task is None:
                    # 超时醒来以便刷新冷却;有新任务时 notify 会立刻醒
                    self._cond.wait(timeout=2.0)
                    continue
                task.state = RUNNING
                task.current_source = source
                task.last_source = source
                task.started_at = _beijing_now()
                self._busy.add(source)
                self._kick()
            attempt_recorded = False
            try:
                self._run(task, source)
                state, exc = DONE, None
            except _Yield:
                with self._cond:
                    self._busy.discard(source)
                    task.current_source = None
                    if self._closed:
                        task.state = CANCELLED
                        task.finished_at = _beijing_now()
                    else:
                        self._requeue(task)
                    self._kick()
                continue
            except _Requeue as r:
                with self._cond:
                    task.excluded.add(source)
                    self._busy.discard(source)
                    task.current_source = None
                    self._record_attempt_failure(task, source, r.exc)
                    attempt_recorded = True
                    alternative = (not self._closed) and bool(self._available_sources(task))
                if alternative:
                    log.warning("数据源 %s 取任务 %s 失败,放回队列换下一个源: %s", source, task.id, r.exc)
                    with self._cond:
                        self._requeue(task)
                        self._kick()
                    continue
                if self._closed or task.cancel_requested:
                    state, exc = CANCELLED, None
                else:
                    log.warning("下载任务 %s 在数据源 %s 失败且没有其它源能做: %s", task.id, source, r.exc)
                    state, exc = FAILED, r.exc
            except _Stopped:
                state, exc = CANCELLED, None
            except Exception as e:  # noqa: BLE001 任何失败都记在任务上
                log.warning("下载任务 %s 失败: %s", task.id, e)
                state, exc = FAILED, e
            with self._cond:
                self._busy.discard(source)
                task.current_source = None
                task.state = state
                task.exc = exc
                task.finished_at = _beijing_now()
                if state == DONE:
                    self._roll_today()
                    self._done_today += 1
                elif state == FAILED:
                    self._roll_today()
                    self._failed_today += 1
                    if not attempt_recorded:
                        self._record_attempt_failure(task, source, exc)
                self._trim()
                self._kick()

    def _stop_requested(self, task: _Task) -> bool:
        with self._cond:
            return task.cancel_requested or self._closed

    def _should_yield(self, task: _Task, source: str) -> bool:
        with self._cond:
            if task.priority != BACKFILL:
                return False
            if self._paused:
                return True
            return self._user_waiting_for(source)

    def _fetch_from(self, task: _Task, dataset: str, source: str, **params):
        """只向指定的源取这一段。取数失败由消费者放回队列换源。"""
        if task.priority == BACKFILL:
            return self._sources.fetch(dataset, only=[source], low_priority=True, **params)
        return self._sources.fetch(dataset, only=[source], **params)

    def _run(self, task: _Task, source: str) -> None:
        if task.snapshot:
            return self._run_snapshot(task, source)
        # 领到补全任务时若已有用户任务在等,先让路(避免开跑一大段才发现)
        if task.priority == BACKFILL and self._should_yield(task, source):
            raise _Yield
        sym, dataset, freq = task.symbol, task.dataset, task.freq
        # 排队期间别的任务可能已补上一部分:开始时重新算缺口
        gaps = self._store.missing_ranges(sym, dataset, task.lo, task.hi)
        backfill = task.priority == BACKFILL
        # 补全从最近的缺口开始,用户任务从最早的缺口开始
        ranges = list(reversed(gaps)) if backfill else list(gaps)
        with self._cond:
            task.total = task.done + self._count_for_source(
                ranges, dataset, freq, backfill, source
            )
        if not ranges:
            return
        if self._stop_requested(task):
            raise _Stopped
        if not (backfill and dataset in ("daily", "daily_status")) and dataset != "daily_status":
            try:
                self._refresh_factors(sym, source)
            except SourceError as exc:
                raise _Requeue(exc) from exc
        for a, b in ranges:
            self._run_range(task, source, sym, dataset, freq, a, b, backfill)

    def _chunk_days(self, dataset, freq, backfill: bool, source: str) -> int:
        """单次请求区间天数。有用户任务在等时补全改用小段;大段再设上限便于让路。"""
        name = self._source_dataset(dataset, freq)
        use_bulk = backfill
        if use_bulk:
            with self._cond:
                if self._user_waiting_for(source):
                    use_bulk = False
        days = self._sources.span_days_for(name, source, freq=freq, bulk=use_bulk)
        if days is None:
            days = _DAILY_CHUNK_DAYS if freq is None else _MINUTE_CHUNK_DAYS
        if backfill and days > _MAX_BACKFILL_CHUNK_DAYS:
            days = _MAX_BACKFILL_CHUNK_DAYS
        return days

    def _count_for_source(self, ranges, dataset, freq, backfill, source) -> int:
        """按这个消费者自己的源的单次最大区间算需要几段。"""
        days = self._chunk_days(dataset, freq, backfill, source)
        n = 0
        for a, b in ranges:
            if a > b:
                continue
            n += len(list(_chunks_desc(a, b, days) if backfill else _chunks(a, b, days)))
        return n

    def _run_range(self, task: _Task, source: str, sym, dataset, freq, a, b, backfill) -> None:
        """消费者用自己这个源取一个缺口区间;取不了就放回队列,由别的源来领。"""
        # 边取边按是否有用户任务决定段长,好在让路点插入
        cur_lo, cur_hi = a, b
        while cur_lo <= cur_hi:
            if self._stop_requested(task):
                raise _Stopped
            if backfill and self._should_yield(task, source):
                raise _Yield
            days = self._chunk_days(dataset, freq, backfill, source)
            if backfill:
                # 从最近往早:先取尾巴
                chunk = list(_chunks_desc(cur_lo, cur_hi, days))
                if not chunk:
                    break
                s, e = chunk[0]
                rest_hi = s - timedelta(days=1)
            else:
                chunk = list(_chunks(cur_lo, cur_hi, days))
                if not chunk:
                    break
                s, e = chunk[0]
                rest_lo = e + timedelta(days=1)
            try:
                self._fetch_chunk(task, source, sym, dataset, freq, s, e)
            except SourceError as exc:
                raise _Requeue(exc) from exc
            with self._cond:
                task.done += 1
                self._publish_obs()
            if backfill:
                cur_hi = rest_hi
            else:
                cur_lo = rest_lo
            if backfill and self._should_yield(task, source):
                raise _Yield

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

    def _run_snapshot(self, task: _Task, source: str) -> None:
        if self._stop_requested(task):
            raise _Stopped
        dataset, key = task.dataset, task.symbol
        try:
            if dataset == "stock_list":
                data, src = self._fetch_from(task, "stock_list", source)
                self._store.save_stocks(data, src)
            elif dataset == "trade_calendar":
                data, src = self._fetch_from(task, "trade_calendar", source)
                self._store.save_trade_calendar(data, src)
            else:
                data, src = self._fetch_from(task, "adj_factors", source, symbol=key)
                self._store.save_adj_factors(key, data, src)
        except SourceError as exc:
            raise _Requeue(exc) from exc
        with self._cond:
            task.done = 1

    def _refresh_factors(self, sym: str, source: str) -> None:
        """用当前消费者自己的源刷新复权因子。不同数据源的因子口径不同,整体来自同一个源:
        库里没有因子时向自己这个源取(取不到由调用方放回队列换源);已有因子且属于自己时刷新,
        刷新失败保留已有因子;因子属于别的源时不碰(由那个源的消费者处理)。"""
        current = self._store.adj_factor_source(sym)
        if current is None:
            if not self._sources.can_cover("adj_factors", source, symbol=sym):
                return
            df, src = self._sources.fetch("adj_factors", only=[source], symbol=sym)
            self._store.save_adj_factors(sym, df, src)
            return
        owner = self._sources.primary("adj_factors") if current == self._unknown_source else current
        if owner != source:
            return
        try:
            df, src = self._sources.fetch("adj_factors", only=[owner], symbol=sym)
        except SourceError as e:
            log.warning("复权因子刷新失败,保留已有因子(来源 %s): %s", current, e)
            return
        self._store.save_adj_factors(sym, df, src)


def _check_priority(priority: str) -> None:
    if priority not in (USER, BACKFILL):
        raise ValueError(f"priority 必须是 'user' 或 'backfill': {priority!r}")


class _Stopped(Exception):
    pass


class _Yield(Exception):
    pass


class _Requeue(Exception):
    """当前数据源取不了这个任务:排除该源并把任务放回队列,等别的源来领。"""

    def __init__(self, exc: Exception) -> None:
        super().__init__(str(exc))
        self.exc = exc
