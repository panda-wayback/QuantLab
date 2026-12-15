from __future__ import annotations

import pandas as pd

from quantlab.models.errors import InvalidFreqError, MissingColumnError

MINUTE_FREQS = (5, 15, 30, 60)

DAILY_BAR_COLUMNS = [
    "symbol",
    "trade_date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "turnover",
]
MINUTE_BAR_COLUMNS = [
    "symbol",
    "freq",
    "bar_time",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
]
ADJ_FACTOR_COLUMNS = ["symbol", "ex_date", "factor"]
TRADE_CALENDAR_COLUMNS = ["trade_date", "is_trading"]
DAILY_STATUS_COLUMNS = [
    "symbol",
    "trade_date",
    "is_st",
    "trade_status",
    "pe_ttm",
    "pb_mrq",
    "ps_ttm",
    "pcf_ttm",
]
_STATUS_BOOL = ["is_st", "trade_status"]
_STATUS_NUMERIC = ["pe_ttm", "pb_mrq", "ps_ttm", "pcf_ttm"]

_DAILY_NUMERIC = ["open", "high", "low", "close", "volume", "amount", "turnover"]
_MINUTE_NUMERIC = ["open", "high", "low", "close", "volume", "amount"]


def _require(df: pd.DataFrame, required: list[str], what: str) -> None:
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise MissingColumnError(f"{what} 缺少列: {missing}")


def validate_daily_bars(df: pd.DataFrame) -> pd.DataFrame:
    _require(df, [c for c in DAILY_BAR_COLUMNS if c != "turnover"], "日K")
    out = df.copy()
    if "turnover" not in out.columns:
        out["turnover"] = float("nan")
    out = out[DAILY_BAR_COLUMNS].copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.normalize()
    for col in _DAILY_NUMERIC:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out = out.drop_duplicates(["symbol", "trade_date"], keep="last")
    return out.sort_values(["symbol", "trade_date"]).reset_index(drop=True)


def validate_minute_bars(df: pd.DataFrame) -> pd.DataFrame:
    _require(df, MINUTE_BAR_COLUMNS, "分钟K")
    out = df[MINUTE_BAR_COLUMNS].copy()
    freq = pd.to_numeric(out["freq"], errors="coerce")
    bad = out.loc[~freq.isin(MINUTE_FREQS), "freq"].unique().tolist()
    if bad:
        raise InvalidFreqError(f"不支持的分钟周期: {bad},仅支持 {list(MINUTE_FREQS)}")
    out["freq"] = freq.astype("int64")
    out["bar_time"] = pd.to_datetime(out["bar_time"])
    for col in _MINUTE_NUMERIC:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out = out.drop_duplicates(["symbol", "freq", "bar_time"], keep="last")
    return out.sort_values(["symbol", "freq", "bar_time"]).reset_index(drop=True)


def validate_adj_factors(df: pd.DataFrame) -> pd.DataFrame:
    _require(df, ADJ_FACTOR_COLUMNS, "复权因子")
    out = df[ADJ_FACTOR_COLUMNS].copy()
    out["ex_date"] = pd.to_datetime(out["ex_date"]).dt.normalize()
    out["factor"] = pd.to_numeric(out["factor"], errors="coerce").astype("float64")
    out = out.dropna(subset=["factor"])
    out = out.drop_duplicates(["symbol", "ex_date"], keep="last")
    return out.sort_values(["symbol", "ex_date"]).reset_index(drop=True)


def empty_daily_bars() -> pd.DataFrame:
    return validate_daily_bars(pd.DataFrame({c: [] for c in DAILY_BAR_COLUMNS}))


def empty_minute_bars() -> pd.DataFrame:
    return validate_minute_bars(pd.DataFrame({c: [] for c in MINUTE_BAR_COLUMNS}))


def empty_adj_factors() -> pd.DataFrame:
    return validate_adj_factors(pd.DataFrame({c: [] for c in ADJ_FACTOR_COLUMNS}))


def _to_nullable_bool(series: pd.Series) -> pd.Series:
    """把 True/False、0/1、"0"/"1"、"true"/"false" 转成可空布尔,无法识别的为 <NA>。"""

    def conv(v):
        if v is None or v is pd.NA:
            return pd.NA
        if isinstance(v, (bool, int, float)) and not isinstance(v, str):
            if isinstance(v, float) and v != v:
                return pd.NA
            return bool(v)
        t = str(v).strip().lower()
        if t in ("1", "true", "1.0"):
            return True
        if t in ("0", "false", "0.0"):
            return False
        return pd.NA

    return pd.array([conv(v) for v in series.tolist()], dtype="boolean")


def validate_trade_calendar(df: pd.DataFrame) -> pd.DataFrame:
    _require(df, TRADE_CALENDAR_COLUMNS, "交易日历")
    out = df[TRADE_CALENDAR_COLUMNS].copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.normalize()
    out["is_trading"] = [bool(v) if v is not pd.NA else False for v in _to_nullable_bool(out["is_trading"])]
    out["is_trading"] = out["is_trading"].astype(bool)
    out = out.drop_duplicates(["trade_date"], keep="last")
    return out.sort_values("trade_date").reset_index(drop=True)


def validate_daily_status(df: pd.DataFrame) -> pd.DataFrame:
    _require(df, ["symbol", "trade_date"], "每日状态")
    out = df.copy()
    for col in DAILY_STATUS_COLUMNS:
        if col not in out.columns:
            if col in _STATUS_BOOL:
                out[col] = pd.array([pd.NA] * len(out), dtype="boolean")
            else:
                out[col] = float("nan")
    out = out[DAILY_STATUS_COLUMNS].copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.normalize()
    for col in _STATUS_BOOL:
        out[col] = _to_nullable_bool(out[col])
    for col in _STATUS_NUMERIC:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out = out.drop_duplicates(["symbol", "trade_date"], keep="last")
    return out.sort_values(["symbol", "trade_date"]).reset_index(drop=True)


def empty_trade_calendar() -> pd.DataFrame:
    return validate_trade_calendar(pd.DataFrame({c: [] for c in TRADE_CALENDAR_COLUMNS}))


def empty_daily_status() -> pd.DataFrame:
    return validate_daily_status(pd.DataFrame({c: [] for c in DAILY_STATUS_COLUMNS}))
