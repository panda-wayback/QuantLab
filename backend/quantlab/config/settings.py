from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator


class ConfigError(ValueError):
    """配置文件缺失或格式错误、环境变量值非法、取值越界。"""


DATASETS = (
    "stock_list",
    "daily_bars",
    "minute_bars",
    "adj_factors",
    "trade_calendar",
    "daily_status",
)

DEFAULT_SOURCES = {
    "baostock": "quantlab.datasource.baostock",
    "akshare": "quantlab.datasource.akshare",
    "tencent": "quantlab.datasource.tencent",
}
DEFAULT_PRIORITY = {
    "stock_list": ["baostock"],
    "daily_bars": ["baostock", "akshare", "tencent"],
    "adj_factors": ["baostock", "akshare"],
    "minute_bars": ["baostock"],
    "trade_calendar": ["baostock", "akshare"],
    "daily_status": ["baostock"],
}


class Settings(BaseModel):
    db_path: Path = Path("data/quantlab.duckdb")
    history_start: date = date(2005, 1, 1)
    minute_history_start: date = date(2020, 1, 1)
    close_hour: int = Field(default=18, ge=0, le=23)
    # None 表示使用各数据源自己声明的默认值;显式配置则对所有源生效
    request_interval: float | None = Field(default=None, ge=0)
    retries: int | None = Field(default=None, ge=0)
    retry_wait: float | None = Field(default=None, ge=0)
    max_fetch_requests: int = Field(default=16, ge=1)
    backfill_enabled: bool = True
    backfill_extra_interval: float = Field(default=1.0, ge=0)
    backfill_batch: int = Field(default=20, ge=1)
    backfill_max_attempts: int = Field(default=3, ge=1)
    backfill_retry_hours: list[float] = Field(default_factory=lambda: [1, 6, 24])
    sources: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_SOURCES))
    priority: dict[str, list[str]] = Field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_PRIORITY.items()}
    )

    @model_validator(mode="after")
    def _check_backfill(self) -> Settings:
        if not self.backfill_retry_hours or any(h <= 0 for h in self.backfill_retry_hours):
            raise ValueError("backfill_retry_hours 必须非空且各项大于 0")
        return self

    @model_validator(mode="after")
    def _check_priority(self) -> Settings:
        for dataset, names in self.priority.items():
            if dataset not in DATASETS:
                raise ValueError(f"priority 里有未知的数据集: {dataset!r},可用 {list(DATASETS)}")
            for name in names:
                if name not in self.sources:
                    raise ValueError(f"priority.{dataset} 里的数据源 {name!r} 没有在 sources 中登记")
        return self


_ENV_FIELDS = {
    "QUANTLAB_DB_PATH": ("db_path", str),
    "QUANTLAB_HISTORY_START": ("history_start", str),
    "QUANTLAB_MINUTE_HISTORY_START": ("minute_history_start", str),
    "QUANTLAB_CLOSE_HOUR": ("close_hour", int),
    "QUANTLAB_REQUEST_INTERVAL": ("request_interval", float),
    "QUANTLAB_RETRIES": ("retries", int),
    "QUANTLAB_RETRY_WAIT": ("retry_wait", float),
    "QUANTLAB_MAX_FETCH_REQUESTS": ("max_fetch_requests", int),
    "QUANTLAB_BACKFILL": ("backfill_enabled", "_bool"),
}


def _parse_bool(value: str) -> bool:
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    raise ValueError(value)


def load_settings(
    config_file: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Settings:
    env = os.environ if env is None else env
    path = config_file if config_file is not None else env.get("QUANTLAB_CONFIG")

    data: dict[str, Any] = Settings().model_dump(mode="python")

    if path:
        p = Path(path)
        if not p.is_file():
            raise ConfigError(f"配置文件不存在: {p}")
        try:
            loaded = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise ConfigError(f"配置文件格式错误: {e}") from e
        if not isinstance(loaded, dict):
            raise ConfigError("配置文件顶层必须是映射")
        priority = loaded.get("priority")
        if isinstance(priority, dict):
            loaded = {**loaded, "priority": {**data["priority"], **priority}}
        data.update(loaded)

    for key, (field, conv) in _ENV_FIELDS.items():
        value = env.get(key)
        if value is not None and value != "":
            try:
                data[field] = _parse_bool(value) if conv == "_bool" else conv(value)
            except (TypeError, ValueError) as e:
                raise ConfigError(f"环境变量 {key} 格式错误: {value!r}") from e

    try:
        return Settings.model_validate(data)
    except ValidationError as e:
        raise ConfigError(str(e)) from e
