from __future__ import annotations


class DbError(RuntimeError):
    """数据库无法打开(如文件被其它进程占用、路径不可写)或文件已损坏。"""


class InvalidAdjustError(ValueError):
    """adjust 不是 none、qfq、hfq 之一。"""


class InvalidDatasetError(ValueError):
    """dataset 不在支持的取值中。"""
