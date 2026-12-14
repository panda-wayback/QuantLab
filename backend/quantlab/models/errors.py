from __future__ import annotations


class InvalidSymbolError(ValueError):
    """无法识别的股票代码,或不是字符串。"""


class MissingColumnError(ValueError):
    """validate_* 的输入缺少必需列。"""


class InvalidFreqError(ValueError):
    """分钟 K 周期不在 MINUTE_FREQS 中。"""
