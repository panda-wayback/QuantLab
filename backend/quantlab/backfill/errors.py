from __future__ import annotations


class StockNotFoundError(LookupError):
    """股票不在股票列表中。"""
