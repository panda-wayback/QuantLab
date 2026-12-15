"""测试用假 SyncService:任务由测试手动完成 / 失败,满足 quantlab.sync 的接口约定。"""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import date

from quantlab.sync import TaskInfo


class FakeSync:
    def __init__(self):
        self._lock = threading.Lock()
        self.tasks: dict[int, TaskInfo] = {}
        self.calls: list[tuple] = []  # ("submit", symbol, dataset, lo, hi, priority) / ("snapshot", dataset, key, priority)
        self.cancelled: list[int] = []
        self.paused = False
        self.no_gap: set[tuple[str, str]] = set()  # (symbol, dataset):提交时没有缺口,返回 None
        self.status = {"fake": {"cooldown_until": None, "requests_today": 0, "refusal_count": 0}}
        self._next = 1

    def _new(self, symbol, dataset, start, end, priority) -> TaskInfo:
        t = TaskInfo(self._next, symbol, dataset, start, end, "queued", 0, 1, None, priority, None)
        self.tasks[t.id] = t
        self._next += 1
        return t

    def submit(self, symbol, dataset, lo, hi, freq=None, priority="user"):
        with self._lock:
            self.calls.append(("submit", symbol, dataset, lo, hi, priority))
            if (symbol, dataset) in self.no_gap:
                return None
            return self._new(symbol, dataset, lo, hi, priority)

    def submit_snapshot(self, dataset, key="", priority="backfill"):
        with self._lock:
            self.calls.append(("snapshot", dataset, key, priority))
            return self._new(key, dataset, None, None, priority)

    def get(self, task_id):
        with self._lock:
            return self.tasks.get(task_id)

    def cancel(self, task_id):
        with self._lock:
            self.cancelled.append(task_id)
            t = self.tasks.get(task_id)
            if t is not None and t.state in ("queued", "running"):
                self.tasks[task_id] = replace(t, state="cancelled")
            return self.tasks.get(task_id)

    def set_backfill_paused(self, paused):
        self.paused = paused

    def source_status(self):
        return self.status

    # ---- 测试用 ----
    def set_state(self, task_id, state, error=None, retry_after=None):
        with self._lock:
            t = self.tasks[task_id]
            self.tasks[task_id] = replace(t, state=state, error=error, retry_after=retry_after)

    def finish(self, task_id):
        self.set_state(task_id, "done")

    def fail(self, task_id, error="boom", retry_after=None):
        self.set_state(task_id, "failed", error, retry_after)

    def active(self):
        with self._lock:
            return [t for t in self.tasks.values() if t.state in ("queued", "running")]

    def find(self, dataset, symbol=None):
        with self._lock:
            return [t for t in self.tasks.values()
                    if t.dataset == dataset and (symbol is None or t.symbol == symbol)]

    def submit_calls(self):
        return [c for c in self.calls if c[0] == "submit"]
