from __future__ import annotations

import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import pandas as pd

from quantlab.db.datasets import DATASET_SPECS, RANGE, SNAPSHOT, DatasetSpec, get_spec, range_names
from quantlab.db.errors import DbError, InvalidAdjustError, InvalidDatasetError
from quantlab.db.units import UNIT_STATES, StockProgress, UnitInfo
from quantlab.models import (
    MINUTE_BAR_COLUMNS,
    MINUTE_FREQS,
    InvalidFreqError,
    StockInfo,
    normalize_symbol,
    validate_adj_factors,
    validate_daily_bars,
    validate_daily_status,
    validate_minute_bars,
    validate_trade_calendar,
)

DATASETS = range_names()  # 区间型数据集
ADJUSTS = ("none", "qfq", "hfq")
UNKNOWN_SOURCE = "unknown"  # 库里有复权因子但没有来源记录(旧库)

_PRICE_COLS = ["open", "high", "low", "close"]
_BEIJING = ZoneInfo("Asia/Shanghai")
_NO_LIMIT = 2**62

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS stocks (
        symbol VARCHAR PRIMARY KEY, name VARCHAR, exchange VARCHAR,
        list_date DATE, delist_date DATE, status VARCHAR, updated_at TIMESTAMP)""",
    "CREATE TABLE IF NOT EXISTS meta (key VARCHAR PRIMARY KEY, value TIMESTAMP)",
    """CREATE TABLE IF NOT EXISTS daily_bars (
        symbol VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE, low DOUBLE,
        close DOUBLE, volume DOUBLE, amount DOUBLE, turnover DOUBLE, updated_at TIMESTAMP,
        PRIMARY KEY (symbol, trade_date))""",
    """CREATE TABLE IF NOT EXISTS minute_bars (
        symbol VARCHAR, freq INTEGER, bar_time TIMESTAMP, open DOUBLE, high DOUBLE,
        low DOUBLE, close DOUBLE, volume DOUBLE, amount DOUBLE, updated_at TIMESTAMP,
        PRIMARY KEY (symbol, freq, bar_time))""",
    """CREATE TABLE IF NOT EXISTS adj_factors (
        symbol VARCHAR, ex_date DATE, factor DOUBLE, updated_at TIMESTAMP,
        PRIMARY KEY (symbol, ex_date))""",
    """CREATE TABLE IF NOT EXISTS coverage (
        symbol VARCHAR, dataset VARCHAR, start_date DATE, end_date DATE,
        source VARCHAR, fetched_at TIMESTAMP)""",
    "ALTER TABLE coverage ADD COLUMN IF NOT EXISTS source VARCHAR",  # 旧库升级
    "ALTER TABLE coverage ADD COLUMN IF NOT EXISTS fetched_at TIMESTAMP",
    """CREATE TABLE IF NOT EXISTS adj_factor_sources (
        symbol VARCHAR PRIMARY KEY, source VARCHAR, updated_at TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS snapshots (
        dataset VARCHAR, key VARCHAR, source VARCHAR, fetched_at TIMESTAMP,
        PRIMARY KEY (dataset, key))""",
    """CREATE TABLE IF NOT EXISTS source_state (
        source VARCHAR PRIMARY KEY, cooldown_until TIMESTAMP,
        refusal_count INTEGER, last_refused_at TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS source_requests (
        source VARCHAR, day DATE, count INTEGER, PRIMARY KEY (source, day))""",
    """CREATE TABLE IF NOT EXISTS trade_calendar (
        trade_date DATE PRIMARY KEY, is_trading BOOLEAN, source VARCHAR, updated_at TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS daily_status (
        symbol VARCHAR, trade_date DATE, is_st BOOLEAN, trade_status BOOLEAN,
        pe_ttm DOUBLE, pb_mrq DOUBLE, ps_ttm DOUBLE, pcf_ttm DOUBLE,
        source VARCHAR, updated_at TIMESTAMP, PRIMARY KEY (symbol, trade_date))""",
    """CREATE TABLE IF NOT EXISTS backfill_units (
        dataset VARCHAR, key VARCHAR, seq BIGINT, state VARCHAR, attempts INTEGER,
        error VARCHAR, next_try_at TIMESTAMP, updated_at TIMESTAMP,
        PRIMARY KEY (dataset, key))""",
    "CREATE TABLE IF NOT EXISTS flags (name VARCHAR PRIMARY KEY, value VARCHAR)",
    "ALTER TABLE stocks ADD COLUMN IF NOT EXISTS source VARCHAR",  # 旧库升级
    "ALTER TABLE daily_bars ADD COLUMN IF NOT EXISTS source VARCHAR",
    "ALTER TABLE minute_bars ADD COLUMN IF NOT EXISTS source VARCHAR",
    # 旧库的股票列表更新时间迁入通用快照记录
    """INSERT INTO snapshots (dataset, key, source, fetched_at)
       SELECT 'stock_list', '', NULL, value FROM meta WHERE key = 'stocks_updated_at'
       ON CONFLICT DO NOTHING""",
]


def _now() -> datetime:
    return datetime.now(_BEIJING).replace(tzinfo=None)


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return pd.Timestamp(value).date()


def _check_adjust(adjust: str) -> None:
    if adjust not in ADJUSTS:
        raise InvalidAdjustError(f"adjust 必须是 {list(ADJUSTS)} 之一: {adjust!r}")


def _check_dataset(dataset: str) -> None:
    spec = get_spec(dataset)
    if spec is None or spec.coverage != RANGE:
        raise InvalidDatasetError(f"dataset 必须是 {list(DATASETS)} 之一: {dataset!r}")


def _snapshot_spec(dataset: str) -> DatasetSpec:
    spec = get_spec(dataset)
    if spec is None or spec.coverage != SNAPSHOT:
        names = [x.name for x in DATASET_SPECS if x.coverage == SNAPSHOT]
        raise InvalidDatasetError(f"dataset 必须是 {names} 之一: {dataset!r}")
    return spec


def _snapshot_key(spec: DatasetSpec, key: str) -> str:
    return normalize_symbol(key) if spec.key == "symbol" else ""


# 来源保护:库里该行已有来源且与本次不同时不覆盖;没有来源的旧行可被覆盖并记上来源
_KEEP_OTHER_SOURCE = "{t}.source IS NULL OR {t}.source IS NOT DISTINCT FROM excluded.source"


def _check_freq(freq: int) -> None:
    if freq not in MINUTE_FREQS:
        raise InvalidFreqError(f"不支持的分钟周期: {freq},仅支持 {list(MINUTE_FREQS)}")


def _valid_price_rows(df: pd.DataFrame) -> pd.DataFrame:
    ok = df[_PRICE_COLS].notna().all(axis=1) & (df["close"] > 0) & (df["high"] >= df["low"])
    return df[ok]


def _aggregate_minute(bars: pd.DataFrame, freq: int) -> pd.DataFrame:
    """5 分钟 bar 合成 freq 分钟(15/30/60):按交易日分组、每组 freq//5 根,
    组内不足的丢弃(数据有洞时对应合成根缺失,不凑半个组)。
    bar_time 取组内最后一根,开=首根开、收=末根收、高=最大值、低=最小值、量额=求和。"""
    if bars.empty:
        return pd.DataFrame(columns=MINUTE_BAR_COLUMNS)
    k = freq // 5
    day = bars["bar_time"].dt.normalize()
    pos = bars.groupby(day, sort=False).cumcount() // k
    g = bars.groupby([day, pos])
    out = g.agg(
        bar_time=("bar_time", "max"),
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
        amount=("amount", "sum"),
    )
    out["_n"] = g.size()
    out = out[out["_n"] == k].drop(columns="_n").reset_index(drop=True)
    out.insert(0, "symbol", bars["symbol"].iloc[0])
    out.insert(1, "freq", freq)
    return out.sort_values("bar_time").reset_index(drop=True)


class Database:
    def __init__(self, db_path: str | Path):
        path = str(db_path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._con = duckdb.connect(path)
            for stmt in _SCHEMA:
                self._con.execute(stmt)
        except duckdb.Error as e:
            raise DbError(f"无法打开数据库 {path}: {e}") from e

    def close(self) -> None:
        with self._lock:
            self._con.close()

    # ---- 内部工具 ----

    def _insert_df(self, sql: str, df: pd.DataFrame, params: list | None = None) -> None:
        self._con.register("_incoming", df)
        try:
            self._con.execute(sql, [_now()] if params is None else params)
        finally:
            self._con.unregister("_incoming")

    def _count_other_source(self, table: str, on: str, df: pd.DataFrame, source: str | None) -> int:
        """df 中有多少行对应的库内行来自别的来源(它们不会被覆盖)。"""
        self._con.register("_incoming", df)
        try:
            return self._con.execute(
                f"SELECT count(*) FROM _incoming i JOIN {table} t ON {on} "
                "WHERE t.source IS NOT NULL AND t.source IS DISTINCT FROM ?",
                [source],
            ).fetchall()[0][0]
        finally:
            self._con.unregister("_incoming")

    def _write_snapshot(self, dataset: str, key: str, source: str | None) -> None:
        self._con.execute(
            "INSERT OR REPLACE INTO snapshots (dataset, key, source, fetched_at) VALUES (?, ?, ?, ?)",
            [dataset, key, source, _now()],
        )

    # ---- 股票 ----

    def save_stocks(self, stocks: list[StockInfo], source: str | None = None) -> int:
        unique: dict[str, StockInfo] = {}
        for s in stocks:
            unique[normalize_symbol(s.symbol)] = s
        df = pd.DataFrame(
            {
                "symbol": list(unique),
                "name": [s.name for s in unique.values()],
                "exchange": [s.exchange for s in unique.values()],
                "list_date": pd.to_datetime([s.list_date for s in unique.values()]),
                "delist_date": pd.to_datetime([s.delist_date for s in unique.values()]),
                "status": [s.status for s in unique.values()],
            }
        )
        with self._lock:
            skipped = 0
            if len(df):
                skipped = self._count_other_source("stocks", "t.symbol = i.symbol", df, source)
                self._insert_df(
                    """INSERT INTO stocks
                       (symbol, name, exchange, list_date, delist_date, status, source, updated_at)
                       SELECT symbol, name, exchange, CAST(list_date AS DATE),
                              CAST(delist_date AS DATE), status, ?, ?
                       FROM _incoming
                       ON CONFLICT (symbol) DO UPDATE SET
                         name = excluded.name,
                         exchange = excluded.exchange,
                         list_date = COALESCE(excluded.list_date, stocks.list_date),
                         delist_date = COALESCE(excluded.delist_date, stocks.delist_date),
                         status = excluded.status,
                         source = excluded.source,
                         updated_at = excluded.updated_at
                       WHERE """
                    + _KEEP_OTHER_SOURCE.format(t="stocks"),
                    df,
                    [source, _now()],
                )
            self._write_snapshot("stock_list", "", source)
        return len(df) - skipped

    @staticmethod
    def _row_to_stock(row) -> StockInfo:
        return StockInfo(
            symbol=row[0],
            name=row[1],
            exchange=row[2],
            list_date=row[3],
            delist_date=row[4],
            status=row[5],
        )

    def list_stocks(
        self,
        status: str | None = None,
        exchange: str | None = None,
        keyword: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[StockInfo]:
        where, params = [], []
        if status is not None:
            where.append("status = ?")
            params.append(status)
        if exchange is not None:
            where.append("exchange = ?")
            params.append(exchange)
        if keyword:
            where.append(
                "(strpos(lower(symbol), lower(?)) > 0 OR strpos(lower(name), lower(?)) > 0)"
            )
            params += [keyword, keyword]
        sql = "SELECT symbol, name, exchange, list_date, delist_date, status FROM stocks"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY symbol LIMIT ? OFFSET ?"
        params += [_NO_LIMIT if limit is None else limit, offset]
        with self._lock:
            rows = self._con.execute(sql, params).fetchall()
        return [self._row_to_stock(r) for r in rows]

    def get_stock(self, symbol: str) -> StockInfo | None:
        sym = normalize_symbol(symbol)
        with self._lock:
            rows = self._con.execute(
                "SELECT symbol, name, exchange, list_date, delist_date, status "
                "FROM stocks WHERE symbol = ?",
                [sym],
            ).fetchall()
        return self._row_to_stock(rows[0]) if rows else None

    def stocks_updated_at(self) -> datetime | None:
        info = self.snapshot_info("stock_list")
        return info[0] if info else None

    # ---- 数据源的冷却与请求计数(供 quantlab.datasource 的状态存储约定使用) ----

    def load_source_state(self, source: str) -> dict | None:
        with self._lock:
            rows = self._con.execute(
                "SELECT cooldown_until, refusal_count, last_refused_at FROM source_state "
                "WHERE source = ?",
                [source],
            ).fetchall()
        if not rows:
            return None
        return {
            "cooldown_until": rows[0][0],
            "refusal_count": rows[0][1] or 0,
            "last_refused_at": rows[0][2],
        }

    def save_source_state(
        self,
        source: str,
        cooldown_until: datetime | None,
        refusal_count: int,
        last_refused_at: datetime | None,
    ) -> None:
        with self._lock:
            self._con.execute(
                "INSERT OR REPLACE INTO source_state "
                "(source, cooldown_until, refusal_count, last_refused_at) VALUES (?, ?, ?, ?)",
                [source, cooldown_until, refusal_count, last_refused_at],
            )

    def add_source_requests(self, source: str, day: date, n: int = 1) -> int:
        day = _as_date(day)
        with self._lock:
            self._con.execute(
                "INSERT INTO source_requests (source, day, count) VALUES (?, ?, ?) "
                "ON CONFLICT (source, day) DO UPDATE SET count = source_requests.count + excluded.count",
                [source, day, n],
            )
            self._con.execute(
                "DELETE FROM source_requests WHERE day < ?", [day - timedelta(days=60)]
            )
            return self._con.execute(
                "SELECT count FROM source_requests WHERE source = ? AND day = ?", [source, day]
            ).fetchall()[0][0]

    def source_requests(self, source: str, day: date) -> int:
        with self._lock:
            rows = self._con.execute(
                "SELECT count FROM source_requests WHERE source = ? AND day = ?",
                [source, _as_date(day)],
            ).fetchall()
        return rows[0][0] if rows else 0

    # ---- 快照型数据集的获取记录 ----

    def datasets(self) -> list[DatasetSpec]:
        return list(DATASET_SPECS)

    def mark_snapshot(self, dataset: str, key: str = "", source: str | None = None) -> None:
        spec = _snapshot_spec(dataset)
        with self._lock:
            self._write_snapshot(dataset, _snapshot_key(spec, key), source)

    def snapshot_info(self, dataset: str, key: str = "") -> tuple[datetime, str | None] | None:
        spec = _snapshot_spec(dataset)
        with self._lock:
            rows = self._con.execute(
                "SELECT fetched_at, source FROM snapshots WHERE dataset = ? AND key = ?",
                [dataset, _snapshot_key(spec, key)],
            ).fetchall()
        return (rows[0][0], rows[0][1]) if rows else None

    def snapshot_stale(self, dataset: str, key: str = "", now: datetime | None = None) -> bool:
        spec = _snapshot_spec(dataset)
        info = self.snapshot_info(dataset, key)
        if info is None:
            return True
        if spec.ttl_days is None:
            return False
        return (now or _now()) - info[0] > timedelta(days=spec.ttl_days)

    # ---- 已获取范围 ----

    def _intervals(self, symbol: str, dataset: str) -> list[tuple[date, date, str | None, datetime | None]]:
        rows = self._con.execute(
            "SELECT start_date, end_date, source, fetched_at FROM coverage "
            "WHERE symbol = ? AND dataset = ? ORDER BY start_date",
            [symbol, dataset],
        ).fetchall()
        return [(r[0], r[1], r[2], r[3]) for r in rows]

    def missing_ranges(
        self, symbol: str, dataset: str, start: date, end: date
    ) -> list[tuple[date, date]]:
        _check_dataset(dataset)
        sym = normalize_symbol(symbol)
        start, end = _as_date(start), _as_date(end)
        if start > end:
            return []
        with self._lock:
            intervals = [(a, b) for a, b, _, _ in self._intervals(sym, dataset)]
        gaps: list[tuple[date, date]] = []
        cur = start
        one = timedelta(days=1)
        for iv_start, iv_end in intervals:
            if iv_end < cur:
                continue
            if iv_start > end:
                break
            if iv_start > cur:
                gaps.append((cur, min(iv_start - one, end)))
            cur = max(cur, iv_end + one)
            if cur > end:
                break
        if cur <= end:
            gaps.append((cur, end))
        return gaps

    def covered_ranges(self, symbol: str, dataset: str) -> list[tuple[date, date, str | None]]:
        _check_dataset(dataset)
        sym = normalize_symbol(symbol)
        with self._lock:
            return [(a, b, src) for a, b, src, _ in self._intervals(sym, dataset)]

    def mark_covered(
        self, symbol: str, dataset: str, start: date, end: date, source: str | None = None
    ) -> None:
        _check_dataset(dataset)
        sym = normalize_symbol(symbol)
        start, end = _as_date(start), _as_date(end)
        if start > end:
            return
        one = timedelta(days=1)
        now = _now()
        with self._lock:
            # 已有范围去掉与新范围重叠的部分,再加入新范围,最后合并相邻且来源相同的
            pieces: list[tuple[date, date, str | None, datetime | None]] = []
            for a, b, src, at in self._intervals(sym, dataset):
                if b < start or a > end:
                    pieces.append((a, b, src, at))
                    continue
                if a < start:
                    pieces.append((a, start - one, src, at))
                if b > end:
                    pieces.append((end + one, b, src, at))
            pieces.append((start, end, source, now))
            merged: list[tuple[date, date, str | None, datetime | None]] = []
            for a, b, src, at in sorted(pieces, key=lambda p: p[0]):
                if merged and merged[-1][2] == src and a <= merged[-1][1] + one:
                    prev = merged[-1]
                    latest = max((t for t in (prev[3], at) if t is not None), default=None)
                    merged[-1] = (prev[0], max(prev[1], b), src, latest)
                else:
                    merged.append((a, b, src, at))
            self._con.begin()
            try:
                self._con.execute(
                    "DELETE FROM coverage WHERE symbol = ? AND dataset = ?", [sym, dataset]
                )
                for a, b, src, at in merged:
                    self._con.execute(
                        "INSERT INTO coverage (symbol, dataset, start_date, end_date, source, fetched_at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        [sym, dataset, a, b, src, at],
                    )
                self._con.commit()
            except Exception:
                self._con.rollback()
                raise

    # ---- 保存 K 线与复权因子 ----

    def save_daily_bars(self, df: pd.DataFrame, source: str | None = None) -> int:
        src = df.copy()
        if "symbol" in src:
            src["symbol"] = src["symbol"].map(normalize_symbol)
        out = _valid_price_rows(validate_daily_bars(src)).drop_duplicates(
            ["symbol", "trade_date"], keep="last"
        )
        if out.empty:
            return 0
        with self._lock:
            skipped = self._count_other_source(
                "daily_bars",
                "t.symbol = i.symbol AND t.trade_date = CAST(i.trade_date AS DATE)",
                out,
                source,
            )
            self._insert_df(
                """INSERT INTO daily_bars
                   (symbol, trade_date, open, high, low, close, volume, amount, turnover,
                    source, updated_at)
                   SELECT symbol, CAST(trade_date AS DATE), open, high, low, close,
                          volume, amount, turnover, ?, ?
                   FROM _incoming
                   ON CONFLICT (symbol, trade_date) DO UPDATE SET
                     open = excluded.open, high = excluded.high, low = excluded.low,
                     close = excluded.close, volume = excluded.volume,
                     amount = excluded.amount, turnover = excluded.turnover,
                     source = excluded.source, updated_at = excluded.updated_at
                   WHERE """
                + _KEEP_OTHER_SOURCE.format(t="daily_bars"),
                out,
                [source, _now()],
            )
        return len(out) - skipped

    def save_minute_bars(self, df: pd.DataFrame, source: str | None = None) -> int:
        src = df.copy()
        if "symbol" in src:
            src["symbol"] = src["symbol"].map(normalize_symbol)
        out = _valid_price_rows(validate_minute_bars(src)).drop_duplicates(
            ["symbol", "freq", "bar_time"], keep="last"
        )
        if out.empty:
            return 0
        with self._lock:
            skipped = self._count_other_source(
                "minute_bars",
                "t.symbol = i.symbol AND t.freq = CAST(i.freq AS INTEGER) AND t.bar_time = i.bar_time",
                out,
                source,
            )
            self._insert_df(
                """INSERT INTO minute_bars
                   (symbol, freq, bar_time, open, high, low, close, volume, amount,
                    source, updated_at)
                   SELECT symbol, CAST(freq AS INTEGER), bar_time, open, high, low, close,
                          volume, amount, ?, ?
                   FROM _incoming
                   ON CONFLICT (symbol, freq, bar_time) DO UPDATE SET
                     open = excluded.open, high = excluded.high, low = excluded.low,
                     close = excluded.close, volume = excluded.volume,
                     amount = excluded.amount,
                     source = excluded.source, updated_at = excluded.updated_at
                   WHERE """
                + _KEEP_OTHER_SOURCE.format(t="minute_bars"),
                out,
                [source, _now()],
            )
        return len(out) - skipped

    def adj_factor_source(self, symbol: str) -> str | None:
        sym = normalize_symbol(symbol)
        with self._lock:
            rows = self._con.execute(
                "SELECT source FROM adj_factor_sources WHERE symbol = ?", [sym]
            ).fetchall()
        if rows and rows[0][0] is not None:
            return rows[0][0]
        with self._lock:
            n = self._con.execute(
                "SELECT count(*) FROM adj_factors WHERE symbol = ?", [sym]
            ).fetchall()[0][0]
        return UNKNOWN_SOURCE if n else None

    def save_adj_factors(self, symbol: str, df: pd.DataFrame, source: str | None = None) -> int:
        sym = normalize_symbol(symbol)
        src = df.copy()
        if "symbol" in src:
            src["symbol"] = src["symbol"].map(normalize_symbol)
        out = validate_adj_factors(src)
        out = out[out["symbol"] == sym]
        with self._lock:
            self._con.begin()
            try:
                self._con.execute("DELETE FROM adj_factors WHERE symbol = ?", [sym])
                self._con.execute(
                    "INSERT OR REPLACE INTO adj_factor_sources (symbol, source, updated_at)"
                    " VALUES (?, ?, ?)",
                    [sym, source, _now()],
                )
                self._write_snapshot("adj_factors", sym, source)
                if len(out):
                    self._insert_df(
                        """INSERT INTO adj_factors (symbol, ex_date, factor, updated_at)
                           SELECT symbol, CAST(ex_date AS DATE), factor, ? FROM _incoming""",
                        out,
                    )
                self._con.commit()
            except Exception:
                self._con.rollback()
                raise
        return len(out)

    # ---- 交易日历与每日状态 ----

    def save_trade_calendar(self, df: pd.DataFrame, source: str | None = None) -> int:
        out = validate_trade_calendar(df)
        with self._lock:
            self._con.begin()
            try:
                self._con.execute("DELETE FROM trade_calendar")
                if len(out):
                    self._insert_df(
                        """INSERT INTO trade_calendar (trade_date, is_trading, source, updated_at)
                           SELECT CAST(trade_date AS DATE), is_trading, ?, ? FROM _incoming""",
                        out,
                        [source, _now()],
                    )
                self._write_snapshot("trade_calendar", "", source)
                self._con.commit()
            except Exception:
                self._con.rollback()
                raise
        return len(out)

    def query_trade_calendar(self, start: date | None = None, end: date | None = None) -> pd.DataFrame:
        where, params = [], []
        if start is not None:
            where.append("trade_date >= ?")
            params.append(_as_date(start))
        if end is not None:
            where.append("trade_date <= ?")
            params.append(_as_date(end))
        sql = "SELECT trade_date, is_trading FROM trade_calendar"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self._lock:
            raw = self._con.execute(sql + " ORDER BY trade_date", params).df()
        return validate_trade_calendar(raw)

    def save_daily_status(self, df: pd.DataFrame, source: str | None = None) -> int:
        src = df.copy()
        if "symbol" in src:
            src["symbol"] = src["symbol"].map(normalize_symbol)
        out = validate_daily_status(src).drop_duplicates(["symbol", "trade_date"], keep="last")
        if out.empty:
            return 0
        with self._lock:
            skipped = self._count_other_source(
                "daily_status",
                "t.symbol = i.symbol AND t.trade_date = CAST(i.trade_date AS DATE)",
                out,
                source,
            )
            self._insert_df(
                """INSERT INTO daily_status
                   (symbol, trade_date, is_st, trade_status, pe_ttm, pb_mrq, ps_ttm, pcf_ttm,
                    source, updated_at)
                   SELECT symbol, CAST(trade_date AS DATE), is_st, trade_status, pe_ttm, pb_mrq,
                          ps_ttm, pcf_ttm, ?, ?
                   FROM _incoming
                   ON CONFLICT (symbol, trade_date) DO UPDATE SET
                     is_st = excluded.is_st, trade_status = excluded.trade_status,
                     pe_ttm = excluded.pe_ttm, pb_mrq = excluded.pb_mrq,
                     ps_ttm = excluded.ps_ttm, pcf_ttm = excluded.pcf_ttm,
                     source = excluded.source, updated_at = excluded.updated_at
                   WHERE """
                + _KEEP_OTHER_SOURCE.format(t="daily_status"),
                out,
                [source, _now()],
            )
        return len(out) - skipped

    def query_daily_status(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        sym = normalize_symbol(symbol)
        with self._lock:
            raw = self._con.execute(
                """SELECT symbol, trade_date, is_st, trade_status, pe_ttm, pb_mrq, ps_ttm, pcf_ttm
                   FROM daily_status
                   WHERE symbol = ? AND trade_date BETWEEN ? AND ?
                   ORDER BY trade_date""",
                [sym, _as_date(start), _as_date(end)],
            ).df()
        return validate_daily_status(raw)

    # ---- 补全单元与标记 ----

    @staticmethod
    def _row_to_unit(r) -> UnitInfo:
        return UnitInfo(
            dataset=r[0], key=r[1], state=r[2], attempts=r[3] or 0,
            error=r[4], next_try_at=r[5], updated_at=r[6],
        )

    _UNIT_COLS = "dataset, key, state, attempts, error, next_try_at, updated_at"

    def units_ensure(self, units: list[tuple[str, str]]) -> int:
        added = 0
        with self._lock:
            seq = self._con.execute("SELECT COALESCE(max(seq), 0) FROM backfill_units").fetchall()[0][0]
            self._con.begin()
            try:
                for dataset, key in units:
                    exists = self._con.execute(
                        "SELECT 1 FROM backfill_units WHERE dataset = ? AND key = ?", [dataset, key]
                    ).fetchall()
                    if exists:
                        continue
                    seq += 1
                    self._con.execute(
                        "INSERT INTO backfill_units VALUES (?, ?, ?, 'pending', 0, NULL, NULL, ?)",
                        [dataset, key, seq, _now()],
                    )
                    added += 1
                self._con.commit()
            except Exception:
                self._con.rollback()
                raise
        return added

    def units_next(self, datasets: list[str], now: datetime, limit: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        with self._lock:
            for ds in datasets:
                if len(out) >= limit:
                    break
                rows = self._con.execute(
                    """SELECT dataset, key FROM backfill_units
                       WHERE dataset = ? AND (state = 'pending'
                             OR (state = 'failed' AND (next_try_at IS NULL OR next_try_at <= ?)))
                       ORDER BY seq LIMIT ?""",
                    [ds, now, limit - len(out)],
                ).fetchall()
                out.extend((r[0], r[1]) for r in rows)
        return out

    def unit_update(
        self,
        dataset: str,
        key: str,
        state: str,
        error: str | None = None,
        next_try_at: datetime | None = None,
        count_attempt: bool = False,
    ) -> None:
        if state not in UNIT_STATES:
            raise ValueError(f"未知的单元状态: {state!r}")
        if state == "done":
            error, next_try_at = None, None
        with self._lock:
            self._con.execute(
                """UPDATE backfill_units SET state = ?, error = ?, next_try_at = ?,
                       attempts = attempts + ?, updated_at = ?
                   WHERE dataset = ? AND key = ?""",
                [state, error, next_try_at, 1 if count_attempt else 0, _now(), dataset, key],
            )

    def unit_get(self, dataset: str, key: str) -> UnitInfo | None:
        with self._lock:
            rows = self._con.execute(
                f"SELECT {self._UNIT_COLS} FROM backfill_units WHERE dataset = ? AND key = ?",
                [dataset, key],
            ).fetchall()
        return self._row_to_unit(rows[0]) if rows else None

    def unit_counts(self, dataset: str | None = None) -> dict[str, dict[str, int]]:
        sql = "SELECT dataset, state, count(*) FROM backfill_units"
        params: list = []
        if dataset is not None:
            sql += " WHERE dataset = ?"
            params.append(dataset)
        with self._lock:
            rows = self._con.execute(sql + " GROUP BY dataset, state", params).fetchall()
        out: dict[str, dict[str, int]] = {}
        for ds, st, n in rows:
            out.setdefault(ds, {s: 0 for s in UNIT_STATES})[st] = n
        return out

    def units_list(
        self,
        states: list[str] | None = None,
        dataset: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[UnitInfo], int]:
        where, params = [], []
        if states:
            where.append("state IN (" + ", ".join("?" * len(states)) + ")")
            params += list(states)
        if dataset is not None:
            where.append("dataset = ?")
            params.append(dataset)
        cond = (" WHERE " + " AND ".join(where)) if where else ""
        with self._lock:
            total = self._con.execute(f"SELECT count(*) FROM backfill_units{cond}", params).fetchall()[0][0]
            rows = self._con.execute(
                f"SELECT {self._UNIT_COLS} FROM backfill_units{cond} "
                "ORDER BY updated_at DESC, seq DESC LIMIT ? OFFSET ?",
                params + [_NO_LIMIT if limit is None else limit, offset],
            ).fetchall()
        return [self._row_to_unit(r) for r in rows], total

    def units_retry(self, dataset: str | None = None, key: str | None = None) -> int:
        where, params = ["state IN ('failed', 'gave_up')"], []
        if dataset is not None:
            where.append("dataset = ?")
            params.append(dataset)
        if key is not None:
            where.append("key = ?")
            params.append(key)
        cond = " AND ".join(where)
        with self._lock:
            n = self._con.execute(f"SELECT count(*) FROM backfill_units WHERE {cond}", params).fetchall()[0][0]
            self._con.execute(
                f"UPDATE backfill_units SET state = 'pending', attempts = 0, next_try_at = NULL, "
                f"updated_at = ? WHERE {cond}",
                [_now()] + params,
            )
        return n

    def units_reset_running(self) -> int:
        with self._lock:
            n = self._con.execute(
                "SELECT count(*) FROM backfill_units WHERE state = 'running'"
            ).fetchall()[0][0]
            self._con.execute(
                "UPDATE backfill_units SET state = 'pending', updated_at = ? WHERE state = 'running'",
                [_now()],
            )
        return n

    _BOARD_SQL = (
        "CASE WHEN s.exchange = 'BJ' THEN '北交所' "
        "WHEN left(s.symbol, 3) IN ('688', '689') THEN '科创板' "
        "WHEN left(s.symbol, 3) IN ('300', '301') THEN '创业板' ELSE '主板' END"
    )

    def stock_progress(
        self,
        keyword: str | None = None,
        status: str | None = None,
        board: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StockProgress], int]:
        inner = f"""
            SELECT s.symbol AS symbol, s.name AS name, s.exchange AS exchange,
                   {self._BOARD_SQL} AS board, s.status AS list_status,
                   count(u.key) AS total,
                   count(*) FILTER (WHERE u.state = 'done') AS done,
                   count(*) FILTER (WHERE u.state = 'running') AS running,
                   count(*) FILTER (WHERE u.state IN ('failed', 'gave_up')) AS failed
            FROM stocks s LEFT JOIN backfill_units u ON u.key = s.symbol
            {{where}}
            GROUP BY s.symbol, s.name, s.exchange, s.status"""
        where, params = [], []
        if keyword:
            where.append("(strpos(lower(s.symbol), lower(?)) > 0 OR strpos(lower(s.name), lower(?)) > 0)")
            params += [keyword, keyword]
        inner = inner.replace("{where}", ("WHERE " + " AND ".join(where)) if where else "")
        outer = f"""
            SELECT *, CASE WHEN failed > 0 THEN 'failed'
                           WHEN total > 0 AND done = total THEN 'done'
                           WHEN done > 0 OR running > 0 THEN 'running'
                           ELSE 'queued' END AS status
            FROM ({inner}) t"""
        cond, cparams = [], []
        if board is not None:
            cond.append("board = ?")
            cparams.append(board)
        wrapped = f"SELECT * FROM ({outer}) w"
        if status is not None:
            cond.append("status = ?")
            cparams.append(status)
        if cond:
            wrapped += " WHERE " + " AND ".join(cond)
        with self._lock:
            total = self._con.execute(f"SELECT count(*) FROM ({wrapped}) c", params + cparams).fetchall()[0][0]
            rows = self._con.execute(
                wrapped + " ORDER BY symbol LIMIT ? OFFSET ?", params + cparams + [limit, offset]
            ).fetchall()
        return [StockProgress(*r) for r in rows], total

    def stock_units(self, symbol: str) -> list[UnitInfo]:
        sym = normalize_symbol(symbol)
        with self._lock:
            rows = self._con.execute(
                f"SELECT {self._UNIT_COLS} FROM backfill_units WHERE key = ? ORDER BY seq", [sym]
            ).fetchall()
        return [self._row_to_unit(r) for r in rows]

    def get_flag(self, name: str, default: str | None = None) -> str | None:
        with self._lock:
            rows = self._con.execute("SELECT value FROM flags WHERE name = ?", [name]).fetchall()
        return rows[0][0] if rows else default

    def set_flag(self, name: str, value: str) -> None:
        with self._lock:
            self._con.execute("INSERT OR REPLACE INTO flags (name, value) VALUES (?, ?)", [name, value])

    # ---- 查询 ----

    def _adjust(self, sym: str, df: pd.DataFrame, time_col: str, adjust: str) -> pd.DataFrame:
        if adjust == "none" or df.empty:
            return df
        with self._lock:
            fac = self._con.execute(
                "SELECT ex_date, factor FROM adj_factors WHERE symbol = ? ORDER BY ex_date",
                [sym],
            ).df()
        out = df.copy()
        if fac.empty:
            return out
        fac["ex_date"] = pd.to_datetime(fac["ex_date"]).astype("datetime64[ns]")
        key = pd.DataFrame(
            {"_day": pd.to_datetime(out[time_col]).dt.normalize().astype("datetime64[ns]")}
        )
        key["_ord"] = range(len(key))
        key = key.sort_values("_day")
        merged = pd.merge_asof(key, fac, left_on="_day", right_on="ex_date", direction="backward")
        merged = merged.sort_values("_ord")
        factor = merged["factor"].fillna(1.0).to_numpy()
        if adjust == "qfq":
            factor = factor / float(fac["factor"].iloc[-1])
        for col in _PRICE_COLS:
            out[col] = (out[col].to_numpy() * factor).round(4)
        return out

    def query_daily_bars(
        self, symbol: str, start: date, end: date, adjust: str = "none"
    ) -> pd.DataFrame:
        _check_adjust(adjust)
        sym = normalize_symbol(symbol)
        with self._lock:
            raw = self._con.execute(
                """SELECT symbol, trade_date, open, high, low, close, volume, amount, turnover
                   FROM daily_bars
                   WHERE symbol = ? AND trade_date BETWEEN ? AND ?
                   ORDER BY trade_date""",
                [sym, _as_date(start), _as_date(end)],
            ).df()
        return validate_daily_bars(self._adjust(sym, validate_daily_bars(raw), "trade_date", adjust))

    def query_minute_bars(
        self,
        symbol: str,
        freq: int,
        start: date,
        end: date,
        adjust: str = "none",
        limit: int | None = None,
        offset: int = 0,
    ) -> pd.DataFrame:
        _check_adjust(adjust)
        _check_freq(freq)
        sym = normalize_symbol(symbol)
        if freq == 5:
            with self._lock:
                raw = self._con.execute(
                    """SELECT symbol, freq, bar_time, open, high, low, close, volume, amount
                       FROM minute_bars
                       WHERE symbol = ? AND freq = ? AND CAST(bar_time AS DATE) BETWEEN ? AND ?
                       ORDER BY bar_time LIMIT ? OFFSET ?""",
                    [
                        sym,
                        freq,
                        _as_date(start),
                        _as_date(end),
                        _NO_LIMIT if limit is None else limit,
                        offset,
                    ],
                ).df()
            return validate_minute_bars(
                self._adjust(sym, validate_minute_bars(raw), "bar_time", adjust)
            )
        # 15/30/60:由 5 分钟合成(先合成、后复权、再分页)
        with self._lock:
            raw = self._con.execute(
                """SELECT symbol, freq, bar_time, open, high, low, close, volume, amount
                   FROM minute_bars
                   WHERE symbol = ? AND freq = 5 AND CAST(bar_time AS DATE) BETWEEN ? AND ?
                   ORDER BY bar_time""",
                [sym, _as_date(start), _as_date(end)],
            ).df()
        bars = _aggregate_minute(validate_minute_bars(raw), freq)
        bars = self._adjust(sym, bars, "bar_time", adjust)
        if limit is not None or offset:
            bars = bars.iloc[offset : offset + (_NO_LIMIT if limit is None else limit)]
        return validate_minute_bars(bars.reset_index(drop=True))
