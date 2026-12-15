from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from quantlab.backfill.errors import StockNotFoundError
from quantlab.config import Settings
from quantlab.db import Database, StockProgress, UnitInfo
from quantlab.models import normalize_symbol

log = logging.getLogger("quantlab.backfill")
_BEIJING = ZoneInfo("Asia/Shanghai")

DATASET_ORDER = ["stock_list", "trade_calendar", "adj_factors", "daily", "daily_status"]
STOCK_DATASETS = ["adj_factors", "daily", "daily_status"]
LABELS = {
    "stock_list": "股票列表",
    "trade_calendar": "交易日历",
    "adj_factors": "复权因子",
    "daily": "日 K 线",
    "daily_status": "每日状态(ST、停牌、估值)",
}
_EARLIEST = date(1990, 12, 19)
_PAUSE_FLAG = "backfill_paused"
_REGISTER_EVERY = timedelta(hours=1)
_ETA_WINDOW = 600.0  # 秒:按最近 10 分钟内的完成速度估算


def _beijing_now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)


@dataclass(frozen=True)
class BackfillStatus:
    state: str  # idle | running | paused | cooling | done
    total: int
    done: int
    running: int
    pending: int
    failed: int  # 含已放弃
    eta_seconds: int | None
    retry_at: datetime | None


@dataclass(frozen=True)
class DatasetProgress:
    dataset: str
    label: str
    total: int
    done: int
    running: int
    pending: int
    failed: int


@dataclass(frozen=True)
class StockRow:
    symbol: str
    name: str
    exchange: str
    board: str
    list_status: str
    status: str  # done | running | queued | failed
    done: int
    total: int
    daily_progress: float | None


@dataclass(frozen=True)
class StockDetail:
    symbol: str
    name: str
    status: str
    units: list[UnitInfo]
    daily_progress: float | None


class BackfillService:
    """后台补全:把缺口变成一个个单元,滚动地以低优先级提交给 sync,记录结果与重试。"""

    def __init__(
        self,
        db: Database,
        sync,
        settings: Settings,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._db = db
        self._sync = sync
        self._settings = settings
        self._now = now or _beijing_now
        self.poll_interval = 0.5  # 规划线程每隔多少秒检查一次任务进展
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._paused = False
        self._active: dict[tuple[str, str], int] = {}  # (数据集, 对象) -> sync 任务编号
        self._completions: deque[datetime] = deque()
        self._started_at: datetime | None = None
        self._last_register: datetime | None = None

    # ------------------------------------------------------------ 控制
    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._db.units_reset_running()
            self._paused = self._db.get_flag(_PAUSE_FLAG, "0") == "1"
            self._sync.set_backfill_paused(self._paused)
            self._db.units_ensure([("stock_list", ""), ("trade_calendar", "")])
            self._started_at = self._now()
            self._last_register = None
            self._thread = threading.Thread(target=self._loop, name="quantlab-backfill", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            self._stop.set()
        if thread is not None:
            thread.join(timeout=10)
        with self._lock:
            self._thread = None
            for (dataset, key), task_id in list(self._active.items()):
                try:
                    self._sync.cancel(task_id)
                except Exception:  # noqa: BLE001
                    log.exception("取消补全任务 %s 失败", task_id)
                self._db.unit_update(dataset, key, "pending")
            self._active.clear()

    def pause(self):
        with self._lock:
            self._paused = True
            self._db.set_flag(_PAUSE_FLAG, "1")
            self._sync.set_backfill_paused(True)
        return self.status()

    def resume(self):
        with self._lock:
            self._paused = False
            self._db.set_flag(_PAUSE_FLAG, "0")
            self._sync.set_backfill_paused(False)
        return self.status()

    def retry(self, dataset: str | None = None, key: str | None = None) -> int:
        return self._db.units_retry(dataset, key)

    # ------------------------------------------------------------ 查询
    def status(self) -> BackfillStatus:
        counts = self._db.unit_counts()
        total = done = running = pending = failed = 0
        for ds in DATASET_ORDER:
            c = counts.get(ds)
            if not c:
                continue
            total += sum(c.values())
            done += c["done"]
            running += c["running"]
            pending += c["pending"]
            failed += c["failed"] + c["gave_up"]
        now = self._now()
        state, retry_at = "running", None
        if total == 0:
            state = "idle"
        elif done == total:
            state = "done"
        elif self._paused:
            state = "paused"
        elif pending > 0 or running > 0 or self._active:
            state = "running"
        else:
            items, _ = self._db.units_list(states=["failed"])
            waiting = [u.next_try_at for u in items if u.next_try_at is not None and u.next_try_at > now]
            if len(waiting) == len(items) and waiting:
                state, retry_at = "cooling", min(waiting)
            elif items:
                state = "running"  # 有到期的失败单元,规划线程马上会重新提交
            else:
                state = "done"  # 只剩已放弃的单元:自动补全已经结束
        return BackfillStatus(state, total, done, running, pending, failed, self._eta(now, pending + running), retry_at)

    def datasets(self) -> list[DatasetProgress]:
        counts = self._db.unit_counts()
        out = []
        for ds in DATASET_ORDER:
            c = counts.get(ds)
            if not c:
                out.append(DatasetProgress(ds, LABELS[ds], 0, 0, 0, 0, 0))
            else:
                out.append(
                    DatasetProgress(
                        ds, LABELS[ds], sum(c.values()), c["done"], c["running"],
                        c["pending"], c["failed"] + c["gave_up"],
                    )
                )
        return out

    def stocks(
        self,
        keyword: str | None = None,
        status: str | None = None,
        board: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StockRow], int]:
        rows, total = self._db.stock_progress(keyword, status, board, limit, offset)
        lo_hi = self._daily_window()
        return [self._row(r, lo_hi) for r in rows], total

    def stock_detail(self, symbol: str) -> StockDetail:
        sym = normalize_symbol(symbol)
        stock = self._db.get_stock(sym)
        if stock is None:
            raise StockNotFoundError(f"股票不在股票列表中: {sym}")
        units = self._db.stock_units(sym)
        total = len(units)
        done = sum(u.state == "done" for u in units)
        running = sum(u.state == "running" for u in units)
        failed = sum(u.state in ("failed", "gave_up") for u in units)
        if failed:
            status = "failed"
        elif total and done == total:
            status = "done"
        elif done or running:
            status = "running"
        else:
            status = "queued"
        return StockDetail(sym, stock.name, status, units, self._daily_progress(sym, self._daily_window()))

    def failures(self, limit: int = 50, offset: int = 0) -> tuple[list[UnitInfo], int]:
        return self._db.units_list(states=["failed", "gave_up"], limit=limit, offset=offset)

    def sources(self) -> dict[str, dict]:
        return self._sync.source_status()

    # ------------------------------------------------------------ 进度辅助
    def _latest_closed_day(self) -> date:
        now = self._now()
        return now.date() if now.hour >= self._settings.close_hour else now.date() - timedelta(days=1)

    def _daily_window(self) -> date:
        return self._latest_closed_day()

    def _stock_range(self, stock, hi: date) -> tuple[date, date]:
        lo = max(stock.list_date, _EARLIEST) if stock is not None and stock.list_date else _EARLIEST
        return lo, hi

    def _daily_progress(self, symbol: str, hi: date) -> float | None:
        if self._db.unit_get("daily", symbol) is None:
            return None
        lo, hi = self._stock_range(self._db.get_stock(symbol), hi)
        span = (hi - lo).days + 1
        if span <= 0:
            return 1.0
        covered = 0
        for a, b, _ in self._db.covered_ranges(symbol, "daily"):
            covered += max(0, (min(b, hi) - max(a, lo)).days + 1)
        return min(1.0, covered / span)

    def _row(self, r: StockProgress, hi: date) -> StockRow:
        return StockRow(
            r.symbol, r.name, r.exchange, r.board, r.list_status, r.status, r.done, r.total,
            self._daily_progress(r.symbol, hi),
        )

    def _eta(self, now: datetime, remaining: int) -> int | None:
        with self._lock:
            while self._completions and (now - self._completions[0]).total_seconds() > _ETA_WINDOW:
                self._completions.popleft()
            n = len(self._completions)
            started = self._started_at
        if n == 0 or remaining <= 0 and n == 0:
            return None
        elapsed = (now - started).total_seconds() if started else _ETA_WINDOW
        elapsed = min(_ETA_WINDOW, max(60.0, elapsed))
        return int(remaining / (n / elapsed))

    # ------------------------------------------------------------ 规划线程
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._step()
            except Exception:  # noqa: BLE001 规划出错不能让线程退出
                log.exception("补全规划出错")
            self._stop.wait(self.poll_interval)

    def _step(self) -> None:
        self._poll_active()
        self._maybe_register()
        if not self._paused and not self._stop.is_set():
            self._submit_more()

    def _poll_active(self) -> None:
        for (dataset, key), task_id in list(self._active.items()):
            if self._stop.is_set():
                return
            info = self._sync.get(task_id)
            if info is None or info.state == "cancelled":
                self._db.unit_update(dataset, key, "pending")
                del self._active[(dataset, key)]
            elif info.state == "done":
                self._complete(dataset, key)
                del self._active[(dataset, key)]
            elif info.state == "failed":
                self._fail(dataset, key, info.error or "下载失败", info.retry_after)
                del self._active[(dataset, key)]

    def _complete(self, dataset: str, key: str) -> None:
        self._db.unit_update(dataset, key, "done")
        with self._lock:
            self._completions.append(self._now())

    def _fail(self, dataset: str, key: str, error: str, retry_after: datetime | None) -> None:
        if retry_after is not None:  # 数据源冷却或预算用完:不是这个单元的错,不计次数
            self._db.unit_update(dataset, key, "failed", error=error, next_try_at=retry_after)
            return
        unit = self._db.unit_get(dataset, key)
        attempts = (unit.attempts if unit else 0) + 1
        s = self._settings
        if attempts > s.backfill_max_attempts:
            self._db.unit_update(dataset, key, "gave_up", error=error, count_attempt=True)
            return
        hours = s.backfill_retry_hours[min(attempts - 1, len(s.backfill_retry_hours) - 1)]
        self._db.unit_update(
            dataset, key, "failed", error=error,
            next_try_at=self._now() + timedelta(hours=hours), count_attempt=True,
        )

    def _maybe_register(self) -> None:
        unit = self._db.unit_get("stock_list", "")
        if unit is None or unit.state != "done":
            return
        now = self._now()
        if self._last_register is not None and now - self._last_register < _REGISTER_EVERY:
            return
        stocks = self._db.list_stocks()
        ordered = [s for s in stocks if s.status == "L"] + [s for s in stocks if s.status != "L"]
        self._db.units_ensure([(ds, s.symbol) for ds in STOCK_DATASETS for s in ordered])
        self._last_register = now

    def _submit_more(self) -> None:
        room = self._settings.backfill_batch - len(self._active)
        if room <= 0:
            return
        for dataset, key in self._db.units_next(DATASET_ORDER, self._now(), room):
            if self._stop.is_set() or self._paused:
                return
            self._submit_unit(dataset, key)

    def _submit_unit(self, dataset: str, key: str) -> None:
        try:
            if dataset in ("stock_list", "trade_calendar"):
                info = self._sync.submit_snapshot(dataset, "", priority="backfill")
            elif dataset == "adj_factors":
                info = self._sync.submit_snapshot(dataset, key, priority="backfill")
            else:
                lo, hi = self._stock_range(self._db.get_stock(key), self._latest_closed_day())
                info = None if lo > hi else self._sync.submit(key, dataset, lo, hi, priority="backfill")
        except RuntimeError as e:  # sync 已关闭
            log.warning("sync 不可用,补全停止提交: %s", e)
            self._stop.set()
            return
        except Exception as e:  # noqa: BLE001
            self._fail(dataset, key, f"{type(e).__name__}: {e}", None)
            return
        if info is None:  # 没有缺口
            self._complete(dataset, key)
            return
        self._db.unit_update(dataset, key, "running")
        self._active[(dataset, key)] = info.id
