from __future__ import annotations

import re

from quantlab.models.errors import InvalidSymbolError

_FULL = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$")
_PREFIXED = re.compile(r"^(SH|SZ|BJ)[.\-_]?(\d{6})$")
_BARE = re.compile(r"^\d{6}$")


def _infer_exchange(code: str) -> str:
    if code.startswith("92") or code[0] in "48":
        return "BJ"
    if code[0] in "69":
        return "SH"
    if code[0] in "023":
        return "SZ"
    raise InvalidSymbolError(f"无法推断交易所: {code}")


def normalize_symbol(raw: str) -> str:
    if not isinstance(raw, str):
        raise InvalidSymbolError(f"股票代码必须是字符串: {raw!r}")
    s = raw.strip().upper()
    m = _FULL.match(s)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    m = _PREFIXED.match(s)
    if m:
        return f"{m.group(2)}.{m.group(1)}"
    if _BARE.match(s):
        return f"{s}.{_infer_exchange(s)}"
    raise InvalidSymbolError(f"无法识别的股票代码: {raw!r}")


def split_symbol(symbol: str) -> tuple[str, str]:
    code, exchange = normalize_symbol(symbol).split(".")
    return code, exchange


def board_of(symbol: str) -> str:
    """判断股票所属板块:主板、创业板、科创板、北交所。"""
    code, exchange = split_symbol(symbol)
    if exchange == "BJ":
        return "北交所"
    if code.startswith(("688", "689")):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    return "主板"
