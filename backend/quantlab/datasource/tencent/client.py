from __future__ import annotations

from datetime import date

import pandas as pd

from quantlab.datasource import Capability, Limits
from quantlab.models import normalize_symbol, split_symbol, validate_daily_bars

_DAILY_FUNCS = ("stock_zh_a_hist_tx",)


def _tx_code(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    if exchange == "BJ":
        raise ValueError(f"腾讯数据源不支持北交所代码: {symbol}")
    return f"{exchange.lower()}{code}"


class TencentSource:
    """腾讯日 K 数据源插件(经 AKShare):只提供不复权日 K;限速与重试由数据源框架负责。"""

    name = "tencent"
    # 实测一次可返回全历史(浦发银行 6449 行、平安银行 8496 行),单次上限按 10000 条声明
    capabilities = [Capability("daily_bars", max_bars=250, bulk_bars=10000)]
    # 经 AKShare 打腾讯,与新浪同样无公开日额度;节制与 akshare 对齐。
    limits = Limits(
        request_interval=3.0,
        request_jitter=1.0,
        retries=2,
        retry_wait=5.0,
        cooldown_minutes=60,
        max_cooldown_minutes=720,
        per_minute=20,
        per_day=15000,
    )

    def __init__(self) -> None:
        self._ak = None

    def _sdk(self):
        if self._ak is None:
            import akshare as ak  # 延迟导入:创建对象不要求 SDK 已安装

            self._ak = ak
        return self._ak

    def close(self) -> None:
        return None

    def fetch(self, dataset: str, **params):
        if dataset == "daily_bars":
            return self.fetch_daily_bars(params["symbol"], params["start"], params["end"])
        raise ValueError(f"腾讯数据源不支持数据集: {dataset!r}")

    def fetch_daily_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        ak = self._sdk()
        func = next((getattr(ak, n) for n in _DAILY_FUNCS if hasattr(ak, n)), None)
        if func is None:
            raise RuntimeError(f"当前 AKShare 版本没有接口 {' / '.join(_DAILY_FUNCS)}")
        df = func(
            symbol=_tx_code(symbol),
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust="",
        )
        df = df[pd.to_numeric(df["volume"], errors="coerce").fillna(0) > 0]  # 丢弃停牌日
        return validate_daily_bars(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "trade_date": df["date"],
                    "open": df["open"],
                    "high": df["high"],
                    "low": df["low"],
                    "close": df["close"],
                    "volume": df["volume"],
                    "amount": df["amount"],
                    # 腾讯换手率只有 4 位小数(如 0.0008,实际约 0.0752%),精度不够,不提供
                    "turnover": float("nan"),
                }
            )
        )
