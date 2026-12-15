from __future__ import annotations

import threading
import time
from datetime import date

import pandas as pd

from quantlab.datasource import Capability, Limits, SourceRefusedError, SourceUnavailableError
from quantlab.models import (
    StockInfo,
    normalize_symbol,
    split_symbol,
    validate_adj_factors,
    validate_daily_bars,
    validate_daily_status,
    validate_minute_bars,
    validate_trade_calendar,
)

_DAILY_FIELDS = "date,code,open,high,low,close,volume,amount,turn,tradestatus"
_STATUS_FIELDS = "date,code,tradestatus,isST,peTTM,pbMRQ,psTTM,pcfNcfTTM"
_MINUTE_FIELDS = "date,time,code,open,high,low,close,volume,amount"
_NO_ADJUST = "3"  # BaoStock: 3 = 不复权


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _raise_failure(prefix: str, code: str, msg: str) -> None:
    """BaoStock 返回错误:被拉黑(10001011)抛 SourceRefusedError,其余抛 RuntimeError。"""
    text = f"{prefix}: {code} {msg}"
    if code == "10001011" or "黑名单" in msg:
        raise SourceRefusedError(text)
    raise RuntimeError(text)


def _bs_code(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    if exchange == "BJ":
        raise ValueError(f"BaoStock 不支持北交所代码: {symbol}")
    return f"{exchange.lower()}.{code}"


class BaostockClient:
    """BaoStock 数据源插件:返回不复权数据;失败时抛普通异常,限速与重试由数据源框架负责。"""

    name = "baostock"
    capabilities = [
        Capability("stock_list"),
        Capability("trade_calendar"),
        Capability("daily_bars", since=date(1990, 12, 19), max_bars=250, bulk_bars=10000),
        Capability("daily_status", since=date(1990, 12, 19), max_bars=250, bulk_bars=10000),
        Capability("minute_bars", freqs=(5, 15, 30, 60), since=date(2020, 1, 2), max_bars=250),
        Capability("adj_factors"),
    ]
    # 间隔 2 秒(+0~1 秒随机)、每分钟 30 次、每天 2000 次,约为已知上限(每天约 5 万次)的 4%;
    # 首次被拒绝冷却 12 小时(本机实测封禁约 12 小时),反复被拒绝加倍,最长 72 小时。
    limits = Limits(
        request_interval=2.0,
        request_jitter=1.0,
        retries=2,
        retry_wait=5.0,
        cooldown_minutes=720,
        max_cooldown_minutes=4320,
        per_minute=30,
        per_day=2000,
    )

    def __init__(self) -> None:
        self._bs = None
        self._logged_in = False
        self._lock = threading.RLock()  # 会话只有一个,取数与空闲登出互斥
        self.min_login_interval = 300.0  # 两次登录至少间隔(秒):封禁期间反复登录会延长封禁
        self.idle_logout = 900.0  # 空闲多久后自动登出(秒)
        self._clock = time.monotonic
        self._last_login: float | None = None
        self._last_used = 0.0
        self._idle_timer: threading.Timer | None = None

    # ------------------------------------------------------------ 会话管理
    def _sdk(self):
        if not self._logged_in:
            import baostock as bs  # 延迟导入:创建对象不要求 SDK 已安装

            if (
                self._last_login is not None
                and self._clock() - self._last_login < self.min_login_interval
            ):
                raise SourceUnavailableError(
                    f"BaoStock 距上次登录不足 {self.min_login_interval:.0f} 秒,暂不重新登录"
                )
            self._bs = bs
            self._last_login = self._clock()
            result = bs.login()
            if result.error_code != "0":
                _raise_failure("BaoStock 登录失败", result.error_code, result.error_msg)
            self._logged_in = True
        return self._bs

    def _reset_session(self) -> None:
        if self._logged_in and self._bs is not None:
            try:
                self._bs.logout()
            except Exception:  # noqa: BLE001 - 会话已失效时登出失败无需处理
                pass
        self._logged_in = False

    def close(self) -> None:
        with self._lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            self._reset_session()

    def _touch(self) -> None:
        """记录最近使用时间,并重新计时:空闲超过 idle_logout 秒自动登出。"""
        self._last_used = self._clock()
        if self._idle_timer is not None:
            self._idle_timer.cancel()
        if self._logged_in:
            self._idle_timer = threading.Timer(self.idle_logout, self._idle_logout_check)
            self._idle_timer.daemon = True
            self._idle_timer.start()

    def _idle_logout_check(self) -> None:
        with self._lock:
            if self._logged_in and self._clock() - self._last_used >= self.idle_logout - 0.5:
                self._reset_session()

    def _query(self, func_name: str, **kwargs) -> pd.DataFrame:
        """调用 SDK 查询并逐行取回全部结果(不使用其 get_data,避免大结果集出错)。"""
        bs = self._sdk()
        rs = getattr(bs, func_name)(**kwargs)
        if rs.error_code != "0":
            self._reset_session()
            _raise_failure(f"BaoStock {func_name} 失败", rs.error_code, rs.error_msg)
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        if rs.error_code != "0":
            self._reset_session()
            _raise_failure(f"BaoStock {func_name} 取数中断", rs.error_code, rs.error_msg)
        return pd.DataFrame(rows, columns=rs.fields)

    # ------------------------------------------------------------ 数据方法
    def fetch(self, dataset: str, **params):
        with self._lock:
            try:
                return self._fetch(dataset, **params)
            finally:
                self._touch()

    def _fetch(self, dataset: str, **params):
        if dataset == "stock_list":
            return self.list_stocks()
        if dataset == "trade_calendar":
            return self.fetch_trade_calendar()
        if dataset == "daily_bars":
            return self.fetch_daily_bars(params["symbol"], params["start"], params["end"])
        if dataset == "daily_status":
            return self.fetch_daily_status(params["symbol"], params["start"], params["end"])
        if dataset == "minute_bars":
            return self.fetch_minute_bars(
                params["symbol"], params["freq"], params["start"], params["end"]
            )
        if dataset == "adj_factors":
            return self.fetch_adj_factors(params["symbol"])
        raise ValueError(f"BaoStock 不支持数据集: {dataset!r}")

    def list_stocks(self) -> list[StockInfo]:
        df = self._query("query_stock_basic")
        stocks: list[StockInfo] = []
        for row in df[df["type"] == "1"].itertuples(index=False):
            symbol = normalize_symbol(row.code)
            code, exchange = split_symbol(symbol)
            if exchange == "BJ":
                continue
            if (exchange == "SH" and code.startswith("9")) or (
                exchange == "SZ" and code.startswith("2")
            ):
                continue  # B 股
            stocks.append(
                StockInfo(
                    symbol=symbol,
                    name=row.code_name,
                    exchange=exchange,
                    list_date=_parse_date(row.ipoDate),
                    delist_date=_parse_date(row.outDate),
                    status="L" if row.status == "1" else "D",
                )
            )
        return stocks

    def fetch_daily_bars(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._query(
            "query_history_k_data_plus",
            code=_bs_code(symbol),
            fields=_DAILY_FIELDS,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency="d",
            adjustflag=_NO_ADJUST,
        )
        df = df[df["tradestatus"] != "0"]  # 丢弃停牌日
        return validate_daily_bars(pd.DataFrame(
            {
                "symbol": symbol,
                "trade_date": df["date"],
                "open": df["open"],
                "high": df["high"],
                "low": df["low"],
                "close": df["close"],
                "volume": df["volume"],
                "amount": df["amount"],
                "turnover": df["turn"],
            }
        ))

    def fetch_trade_calendar(self) -> pd.DataFrame:
        df = self._query(
            "query_trade_dates",
            start_date="1990-12-19",
            end_date=date.today().replace(month=12, day=31).isoformat(),
        )
        return validate_trade_calendar(
            pd.DataFrame({"trade_date": df["calendar_date"], "is_trading": df["is_trading_day"]})
        )

    def fetch_daily_status(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._query(
            "query_history_k_data_plus",
            code=_bs_code(symbol),
            fields=_STATUS_FIELDS,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency="d",
            adjustflag=_NO_ADJUST,
        )
        return validate_daily_status(
            pd.DataFrame(
                {
                    "symbol": symbol,
                    "trade_date": df["date"],
                    "is_st": df["isST"],
                    "trade_status": df["tradestatus"],
                    "pe_ttm": df["peTTM"],
                    "pb_mrq": df["pbMRQ"],
                    "ps_ttm": df["psTTM"],
                    "pcf_ttm": df["pcfNcfTTM"],
                }
            )
        )

    def fetch_minute_bars(self, symbol: str, freq: int, start: date, end: date) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._query(
            "query_history_k_data_plus",
            code=_bs_code(symbol),
            fields=_MINUTE_FIELDS,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            frequency=str(freq),
            adjustflag=_NO_ADJUST,
        )
        bar_time = pd.to_datetime(df["time"].str[:14], format="%Y%m%d%H%M%S")
        return validate_minute_bars(pd.DataFrame(
            {
                "symbol": symbol,
                "freq": freq,
                "bar_time": bar_time,
                "open": df["open"],
                "high": df["high"],
                "low": df["low"],
                "close": df["close"],
                "volume": df["volume"],
                "amount": df["amount"],
            }
        ))

    def fetch_adj_factors(self, symbol: str) -> pd.DataFrame:
        symbol = normalize_symbol(symbol)
        df = self._query(
            "query_adjust_factor",
            code=_bs_code(symbol),
            start_date="1990-01-01",
            end_date=date.today().isoformat(),
        )
        return validate_adj_factors(pd.DataFrame(
            {
                "symbol": symbol,
                "ex_date": df["dividOperateDate"],
                "factor": df["backAdjustFactor"],
            }
        ))
