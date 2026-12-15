from __future__ import annotations

from datetime import date

import pandas as pd

from quantlab.datasource import Capability, Limits
from quantlab.models import (
    MINUTE_FREQS,
    normalize_symbol,
    split_symbol,
    validate_adj_factors,
    validate_daily_bars,
    validate_minute_bars,
    validate_trade_calendar,
)

# 新浪分钟 K 只给最近 1970 根;按每天 4/8/16/48 根估算能覆盖的自然日数(取保守值)
_MINUTE_RECENT_DAYS = {5: 50, 15: 160, 30: 330, 60: 650}


_CALENDAR_FUNCS = ("calendar_trade_date_hist_sina", "tool_trade_date_hist_sina")
_DAILY_FUNCS = ("stock_zh_a_hist_sina", "stock_zh_a_daily")
_MINUTE_FUNCS = ("stock_zh_a_hist_min_sina", "stock_zh_a_minute")


def _sina_code(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    if exchange == "BJ":
        raise ValueError(f"AKShare(新浪)不支持北交所代码: {symbol}")
    return f"{exchange.lower()}{code}"


def _compact(d: date) -> str:
    return d.strftime("%Y%m%d")


class AkshareSource:
    """AKShare(新浪)数据源插件:返回不复权数据;失败时抛普通异常,限速与重试由数据源框架负责。"""

    name = "akshare"
    capabilities = [
        Capability("trade_calendar"),
        Capability("daily_bars", max_bars=250, bulk_bars=10000),
        Capability("adj_factors"),
        *[
            Capability(
                "minute_bars", freqs=(f,), recent_days=_MINUTE_RECENT_DAYS[f], max_bars=250
            )
            for f in MINUTE_FREQS
        ],
    ]
    limits = Limits(
        request_interval=2.0,
        request_jitter=1.0,
        retries=2,
        retry_wait=5.0,
        cooldown_minutes=60,
        max_cooldown_minutes=720,
        per_minute=30,
        per_day=1000,
    )

    def __init__(self) -> None:
        self._ak = None

    def _sdk(self):
        if self._ak is None:
            import akshare as ak  # 延迟导入:创建对象不要求 SDK 已安装

            self._ak = ak
        return self._ak

    def _call(self, names: tuple[str, ...], **kwargs):
        """AKShare 的接口名随版本改过(如 stock_zh_a_daily → stock_zh_a_hist_sina),按新旧名依次找。"""
        ak = self._sdk()
        for name in names:
            func = getattr(ak, name, None)
            if func is not None:
                return func(**kwargs)
        raise RuntimeError(f"当前 AKShare 版本没有接口 {' / '.join(names)}")

    def close(self) -> None:
        return None

    def fetch(self, dataset: str, **params):
        if dataset == "trade_calendar":
            return self.fetch_trade_calendar()
        if dataset == "daily_bars":
            return self.fetch_daily_bars(params["symbol"], params["start"], params["end"])
        if dataset == "adj_factors":
            return self.fetch_adj_factors(params["symbol"])
        if dataset == "minute_bars":
            return self.fetch_minute_bars(
                params["symbol"], params["freq"], params["start"], params["end"]
            )
        raise ValueError(f"AKShare 插件不支持数据集: {dataset!r}")

    # ------------------------------------------------------------ 数据方法
    def fetch_trade_calendar(self) -> pd.DataFrame:
        df = self._call(_CALENDAR_FUNCS)
        days = pd.to_datetime(df["trade_date"]).dt.normalize()
        trading = set(days)
        full = pd.date_range(days.min(), days.max(), freq="D") if len(days) else []
        return validate_trade_calendar(
            pd.DataFrame({"trade_date": full, "is_trading": [d in trading for d in full]})
        )

    def fetch_daily_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._call(
            _DAILY_FUNCS,
            symbol=_sina_code(symbol),
            start_date=_compact(start),
            end_date=_compact(end),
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
                    "turnover": pd.to_numeric(df["turnover"], errors="coerce") * 100,
                }
            )
        )

    def fetch_minute_bars(self, symbol: str, freq: int, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._call(_MINUTE_FUNCS, symbol=_sina_code(symbol), period=str(freq), adjust="")
        bar_time = pd.to_datetime(df["day"])
        days = bar_time.dt.normalize()
        mask = (days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))
        df, bar_time = df[mask], bar_time[mask]
        return validate_minute_bars(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "freq": freq,
                    "bar_time": bar_time,
                    "open": df["open"],
                    "high": df["high"],
                    "low": df["low"],
                    "close": df["close"],
                    "volume": df["volume"],
                    "amount": float("nan"),  # 新浪分钟线没有成交额
                }
            )
        )

    def fetch_adj_factors(self, symbol: str) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._call(_DAILY_FUNCS, symbol=_sina_code(symbol), adjust="hfq-factor")
        df = df[pd.to_datetime(df["date"]).dt.year > 1900]  # 去掉新浪的 1900-01-01 占位行
        return validate_adj_factors(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "ex_date": df["date"],
                    "factor": df["hfq_factor"],
                }
            )
        )
