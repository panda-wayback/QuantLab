from __future__ import annotations

from quantlab.datasource import SourceError


class RangeTooLargeError(ValueError):
    """一次下载任务中数据库缺的部分需要向数据源发出的请求超过上限。"""


class TaskCancelledError(RuntimeError):
    """等待的下载任务已被取消。"""


__all__ = ["RangeTooLargeError", "SourceError", "TaskCancelledError"]
