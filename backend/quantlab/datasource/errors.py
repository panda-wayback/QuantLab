from __future__ import annotations


class SourceError(RuntimeError):
    """所有候选数据源都失败、处于冷却期或没有数据源能覆盖本次请求。

    retry_after:所有候选源都因冷却或请求预算用完而没有真正失败时,最早可再试的时间(北京时间);
    只要有源真的被访问过并失败,或没有源能覆盖,为 None。
    """

    def __init__(self, message: str = "", retry_after=None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class SourceRefusedError(RuntimeError):
    """数据源明确拒绝访问(如被拉黑):不重试,框架让该源冷却一段时间。"""


class SourceUnavailableError(RuntimeError):
    """数据源暂时不能用(如距上次登录不足最小间隔):不重试、不冷却,框架换下一个源。"""
