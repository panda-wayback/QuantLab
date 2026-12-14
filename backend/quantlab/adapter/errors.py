from __future__ import annotations

from quantlab.datasource import SourceError, SourceRefusedError
from quantlab.sync import RangeTooLargeError, TaskCancelledError, TaskInfo

__all__ = [
    "RangeTooLargeError",
    "SourceError",
    "SourceRefusedError",
    "StockNotFoundError",
    "TaskCancelledError",
    "TaskInfo",
]


class StockNotFoundError(LookupError):
    """股票不在股票列表中。"""


