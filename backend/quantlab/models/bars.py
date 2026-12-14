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
