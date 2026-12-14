from __future__ import annotations

from dataclasses import dataclass, field

RANGE = "range"  # 区间型:记录哪些时间段已获取
SNAPSHOT = "snapshot"  # 快照型:记录最近一次获取时间,超过有效天数视为过期


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    desc: str
    key: str  # "symbol":按股票分别记录;"":全市场只有一份
    coverage: str  # RANGE | SNAPSHOT
    time_field: str | None = None  # 区间型数据的时间字段
    single_source: bool = False  # True:整体来自同一个来源,不拼接
    ttl_days: int | None = None  # 快照型的有效天数;None 表示不会过期
    fields: dict[str, str] = field(default_factory=dict)


_BAR_COMMON = {
    "symbol": "股票代码,标准格式如 600000.SH",
    "open": "开盘价(元,不复权)",
    "high": "最高价(元,不复权)",
    "low": "最低价(元,不复权)",
    "close": "收盘价(元,不复权)",
    "volume": "成交量(股)",
    "amount": "成交额(元)",
}


def _minute(freq: int) -> DatasetSpec:
    return DatasetSpec(
        name=f"minute_{freq}",
        desc=f"{freq} 分钟 K 线(不复权)",
        key="symbol",
        coverage=RANGE,
        time_field="bar_time",
        fields={**_BAR_COMMON, "freq": "分钟周期", "bar_time": "K 线结束时间(北京时间)"},
    )


DATASET_SPECS: tuple[DatasetSpec, ...] = (
    DatasetSpec(
        name="stock_list",
        desc="A 股股票基础信息",
        key="",
        coverage=SNAPSHOT,
        ttl_days=1,
        fields={
            "symbol": "股票代码,标准格式如 600000.SH",
            "name": "股票名称",
            "exchange": "交易所 SH/SZ/BJ",
            "list_date": "上市日期",
            "delist_date": "退市日期",
            "status": "L 上市 / D 退市",
        },
    ),
    DatasetSpec(
        name="daily",
        desc="日 K 线(不复权)",
        key="symbol",
        coverage=RANGE,
        time_field="trade_date",
        fields={**_BAR_COMMON, "trade_date": "交易日", "turnover": "换手率(%)"},
    ),
    *(_minute(f) for f in (5, 15, 30, 60)),
    DatasetSpec(
        name="adj_factors",
        desc="后复权因子(按股票整体替换,不同来源口径不同,不拼接)",
        key="symbol",
        coverage=SNAPSHOT,
        single_source=True,
        fields={"symbol": "股票代码", "ex_date": "除权日", "factor": "该日起生效的后复权因子"},
    ),
)

_BY_NAME = {s.name: s for s in DATASET_SPECS}


def get_spec(name: str) -> DatasetSpec | None:
    return _BY_NAME.get(name)


def range_names() -> tuple[str, ...]:
    return tuple(s.name for s in DATASET_SPECS if s.coverage == RANGE)
