from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

UNIT_STATES = ("pending", "running", "done", "failed", "gave_up")


@dataclass(frozen=True)
class UnitInfo:
    """一个补全单元(数据集, 对象)的状态。"""

    dataset: str
    key: str
    state: str
    attempts: int
    error: str | None
    next_try_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True)
class StockProgress:
    """一只股票的补全进度(按股票登记的单元的统计)。"""

    symbol: str
    name: str
    exchange: str
    board: str
    list_status: str
    total: int
    done: int
    running: int
    failed: int  # 含 gave_up
    status: str  # failed | done | running | queued
