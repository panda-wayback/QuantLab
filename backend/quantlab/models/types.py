from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class StockInfo:
    symbol: str
    name: str
    exchange: str  # SH / SZ / BJ
    list_date: date | None = None
    delist_date: date | None = None
    status: str = "L"  # L 上市 / D 退市
