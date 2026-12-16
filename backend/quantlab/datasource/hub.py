from __future__ import annotations

import importlib
import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from quantlab.config import Settings
from quantlab.datasource.errors import SourceError, SourceRefusedError, SourceUnavailableError
from quantlab.datasource.types import DATASETS

_BEIJING = ZoneInfo("Asia/Shanghai")
log = logging.getLogger("quantlab.datasource")

# 数据源没有声明单次请求上限时使用的默认区间(天)
_DEFAULT_SPAN_DAYS = {"daily_bars": 365, "daily_status": 365, "minute_bars": 20}


def _beijing_now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    return value


class _Slot:
    """一个数据源插件及其独立的限速、冷却状态。"""

    def __init__(self, plugin) -> None:
        self.plugin = plugin
        self.name: str = plugin.name
        self.lock = threading.RLock()  # 同一个源的请求串行
        self.last_request_end: float | None = None
        self.cooldown_until: datetime | None = None
        self.refusal_count = 0
        self.last_refused_at: datetime | None = None
        self.loaded = False  # 是否已从状态存储读入冷却状态
        self.minute_window: deque[float] = deque()  # 最近一分钟内的请求时刻(monotonic)
        self.day_counts: dict[date, int] = {}  # 内存里的每日请求数(没有状态存储时使用)


class DataSources:
    def __init__(
        self,
        settings: Settings,
        plugins: list | None = None,
        now: Callable[[], datetime] | None = None,
        state=None,
    ) -> None:
        self._settings = settings
        self._now = now or _beijing_now
        self._state = state  # 状态存储:冷却与每日请求数落盘,重启后继续生效;None 只存内存
        self._slots: dict[str, _Slot] = {}
        self._priority: dict[str, list[str]] = {}
        if plugins is None:
            for name, module_path in settings.sources.items():
                plugin = importlib.import_module(module_path).create()
                self._slots[name] = _Slot(plugin)
            self._priority = {d: list(settings.priority.get(d, [])) for d in DATASETS}
        else:
            for plugin in plugins:
                self._slots[plugin.name] = _Slot(plugin)
            names = list(self._slots)
            self._priority = {d: list(names) for d in DATASETS}

    # ------------------------------------------------------------ 选源
    def _candidates(self, dataset: str, params: dict, only: list[str] | None) -> list[_Slot]:
        if dataset not in DATASETS:
            raise ValueError(f"未知的数据集: {dataset!r}")
        today = self._now().date()
        norm = {k: _as_date(v) if k in ("start", "end") else v for k, v in params.items()}
        out = []
        for name in self._priority.get(dataset, []):
            slot = self._slots.get(name)
            if slot is None or (only is not None and name not in only):
                continue
            if any(c.covers(dataset, norm, today) for c in slot.plugin.capabilities):
                out.append(slot)
        return out

    def max_span_days(self, dataset: str, freq: int | None = None, bulk: bool = False) -> int | None:
        spans = []
        for name in self._priority.get(dataset, []):
            slot = self._slots.get(name)
            if slot is None:
                continue
            for c in slot.plugin.capabilities:
                if c.dataset != dataset or (c.max_bars is None and c.bulk_bars is None):
                    continue
                if c.freqs is not None and freq is not None and freq not in c.freqs:
                    continue
                span = c.span_days(freq, bulk)
                if span is not None:
                    spans.append(span)
        return min(spans) if spans else None

    def span_days_for(
        self, dataset: str, source: str, freq: int | None = None, bulk: bool = False
    ) -> int | None:
        """某个源对该数据集的单次请求最长区间天数;它没声明上限时为 None。"""
        slot = self._slots.get(source)
        if slot is None:
            return None
        spans = []
        for c in slot.plugin.capabilities:
            if c.dataset != dataset or (c.max_bars is None and c.bulk_bars is None):
                continue
            if c.freqs is not None and freq is not None and freq not in c.freqs:
                continue
            span = c.span_days(freq, bulk)
            if span is not None:
                spans.append(span)
        return min(spans) if spans else None

    def plan(
        self,
        dataset: str,
        start: date,
        end: date,
        freq: int | None = None,
        bulk: bool = False,
        exclude: list[str] | None = None,
    ) -> list[tuple[str, date, date]]:
        """按实际会用到的源规划小段:选第一个能覆盖本次请求的源,用它的单次最大区间切分。

        返回每段的(源名字, 段起, 段止)。该源没有声明上限时用默认区间切分。
        """
        if start > end:
            return []
        excluded = set(exclude or ())
        today = self._now().date()
        norm = {"freq": freq, "start": start, "end": end}
        for name in self._priority.get(dataset, []):
            if name in excluded:
                continue
            slot = self._slots.get(name)
            if slot is None:
                continue
            covering = [
                c
                for c in slot.plugin.capabilities
                if c.dataset == dataset and c.covers(dataset, norm, today)
            ]
            if not covering:
                continue
            spans = [s for s in (c.span_days(freq, bulk) for c in covering) if s is not None]
            days = min(spans) if spans else _DEFAULT_SPAN_DAYS.get(dataset, 365)
            out = []
            cur = start
            while cur <= end:
                chunk_end = min(cur + timedelta(days=days - 1), end)
                out.append((name, cur, chunk_end))
                cur = chunk_end + timedelta(days=1)
            return out
        return []

    def primary(self, dataset: str) -> str | None:
        """该数据集优先级里的第一个源名字(已启用的)。"""
        for name in self._priority.get(dataset, []):
            if name in self._slots:
                return name
        return None

    def source_names(self) -> list[str]:
        """已启用的数据源名字(按加载顺序)。"""
        return list(self._slots)

    def can_cover(self, dataset: str, source: str, **params) -> bool:
        """该源是否能够覆盖这次请求(判断规则与选源一致)。"""
        return source in [s.name for s in self._candidates(dataset, params, None)]

    def capable_sources(self, dataset: str, **params) -> list[str]:
        """能覆盖这次请求的源名字,按该数据集的优先级顺序。"""
        return [slot.name for slot in self._candidates(dataset, params, None)]

    # ------------------------------------------------------------ 取数
    def fetch(
        self,
        dataset: str,
        only: list[str] | None = None,
        low_priority: bool = False,
        **params,
    ):
        candidates = self._candidates(dataset, params, only)
        if not candidates:
            raise SourceError(f"没有数据源能提供 {dataset}({_describe(params)})")
        reasons: list[str] = []
        retry_times: list[datetime] = []
        all_cooling = True
        for slot in candidates:
            try:
                return self._call(slot, dataset, params, low_priority), slot.name
            except SourceError as e:
                reasons.append(f"[{slot.name}] {e}")
                if e.retry_after is None:
                    all_cooling = False
                else:
                    retry_times.append(e.retry_after)
                log.warning("数据源 %s 取 %s 失败,尝试下一个: %s", slot.name, dataset, e)
        retry_after = min(retry_times) if (all_cooling and retry_times) else None
        raise SourceError("; ".join(reasons), retry_after=retry_after)

    def status(self) -> dict[str, dict]:
        """各数据源当前状态:冷却到几点(没有冷却为 None)、今天已请求次数、累计被拒绝次数。"""
        out = {}
        now = self._now()
        for name, slot in self._slots.items():
            with slot.lock:
                self._load(slot)
                until = slot.cooldown_until if slot.cooldown_until and slot.cooldown_until > now else None
                used = self._requests_today(slot)
                per_day = slot.plugin.limits.per_day
                out[name] = {
                    "cooldown_until": until,
                    "requests_today": used,
                    "refusal_count": slot.refusal_count,
                    "budget_remaining": None if per_day is None else max(0, per_day - used),
                }
        return out

    def _refused_error(self, until: datetime, reason: str = "") -> SourceError:
        tail = f"({reason})" if reason else ""
        fmt = "%H:%M" if until.date() == self._now().date() else "%m-%d %H:%M"
        return SourceError(
            f"数据源拒绝访问,已暂停请求,约 {until.strftime(fmt)} 后再试{tail}", retry_after=until
        )

    def _limit(self, slot: _Slot, field: str):
        value = getattr(self._settings, field, None)
        return value if value is not None else getattr(slot.plugin.limits, field)

    # ---- 冷却与请求数的存取 ----
    def _load(self, slot: _Slot) -> None:
        if slot.loaded:
            return
        slot.loaded = True
        if self._state is None:
            return
        saved = self._state.load_source_state(slot.name)
        if saved:
            slot.cooldown_until = saved.get("cooldown_until")
            slot.refusal_count = saved.get("refusal_count") or 0
            slot.last_refused_at = saved.get("last_refused_at")

    def _save(self, slot: _Slot) -> None:
        if self._state is not None:
            self._state.save_source_state(
                slot.name, slot.cooldown_until, slot.refusal_count, slot.last_refused_at
            )

    def _requests_today(self, slot: _Slot) -> int:
        day = self._now().date()
        if self._state is not None:
            return self._state.source_requests(slot.name, day)
        return slot.day_counts.get(day, 0)

    def _count_request(self, slot: _Slot) -> None:
        day = self._now().date()
        slot.minute_window.append(time.monotonic())
        slot.day_counts = {day: slot.day_counts.get(day, 0) + 1}
        if self._state is not None:
            self._state.add_source_requests(slot.name, day, 1)

    def _check_budget(self, slot: _Slot) -> None:
        limits = slot.plugin.limits
        if limits.per_minute is not None:
            cutoff = time.monotonic() - 60
            while slot.minute_window and slot.minute_window[0] < cutoff:
                slot.minute_window.popleft()
            if len(slot.minute_window) >= limits.per_minute:
                wait = max(0.0, slot.minute_window[0] + 60 - time.monotonic())
                raise SourceError(
                    f"数据源每分钟请求预算已用完({limits.per_minute} 次),请稍后再试",
                    retry_after=self._now() + timedelta(seconds=wait),
                )
        if limits.per_day is not None and self._requests_today(slot) >= limits.per_day:
            tomorrow = datetime.combine(self._now().date() + timedelta(days=1), datetime.min.time())
            raise SourceError(
                f"数据源今日请求预算已用完({limits.per_day} 次),明天再试", retry_after=tomorrow
            )

    def _enter_cooldown(self, slot: _Slot) -> None:
        """被拒绝:冷却 base×2^(次数-1) 分钟(同一个源 30 天内再次被拒绝才加倍),不超过上限,并落盘。"""
        now = self._now()
        if slot.last_refused_at is not None and now - slot.last_refused_at > timedelta(days=30):
            slot.refusal_count = 0
        slot.refusal_count += 1
        slot.last_refused_at = now
        limits = slot.plugin.limits
        cap = max(limits.max_cooldown_minutes, limits.cooldown_minutes)
        minutes = min(limits.cooldown_minutes * 2 ** (slot.refusal_count - 1), cap)
        slot.cooldown_until = now + timedelta(minutes=minutes)
        self._save(slot)

    def _call(self, slot: _Slot, dataset: str, params: dict, low_priority: bool = False):
        """串行、限速、重试地向一个数据源取数;重试后仍失败抛 SourceError。
        数据源明确拒绝(SourceRefusedError)时不重试,该源冷却一段时间;
        数据源暂时不可用(SourceUnavailableError)时不重试、不冷却,由调用方换源。"""
        if low_priority:
            # 后台补全:在占用该源的请求通道之前先多等一会儿,不会挡住用户的请求
            extra = getattr(self._settings, "backfill_extra_interval", 0) or 0
            if extra > 0:
                time.sleep(extra)
        with slot.lock:
            self._load(slot)
            if slot.cooldown_until is not None:
                if self._now() < slot.cooldown_until:
                    raise self._refused_error(slot.cooldown_until)
                slot.cooldown_until = None
                self._save(slot)
            attempts = self._limit(slot, "retries") + 1
            interval = self._limit(slot, "request_interval")
            jitter = slot.plugin.limits.request_jitter
            retry_wait = self._limit(slot, "retry_wait")
            last: Exception | None = None
            for k in range(attempts):
                if k > 0 and retry_wait > 0:
                    time.sleep(retry_wait * k)  # 第 1 次重试前等 1 倍,第 2 次 2 倍
                self._check_budget(slot)
                if slot.last_request_end is not None and (interval > 0 or jitter > 0):
                    wait = interval + random.uniform(0, jitter) - (time.monotonic() - slot.last_request_end)
                    if wait > 0:
                        time.sleep(wait)
                reached_server = True
                try:
                    return slot.plugin.fetch(dataset, **params)
                except SourceRefusedError as e:
                    self._enter_cooldown(slot)
                    log.warning(
                        "数据源 %s 拒绝访问(第 %d 次),冷却到 %s: %s",
                        slot.name, slot.refusal_count, slot.cooldown_until, e,
                    )
                    raise self._refused_error(slot.cooldown_until, str(e)) from e
                except SourceUnavailableError as e:
                    reached_server = False
                    raise SourceError(f"数据源暂时不可用: {e}") from e
                except Exception as e:  # noqa: BLE001 - 数据源 SDK 异常类型不可预知
                    last = e
                finally:
                    if reached_server:
                        self._count_request(slot)
                    slot.last_request_end = time.monotonic()
            raise SourceError(
                f"数据源请求失败(已尝试 {attempts} 次): {type(last).__name__}: {last}"
            ) from last

    def close(self) -> None:
        for slot in self._slots.values():
            with slot.lock:
                close = getattr(slot.plugin, "close", None)
                if close is not None:
                    close()


def _describe(params: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in params.items()) or "无参数"
