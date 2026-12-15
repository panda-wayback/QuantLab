from datetime import date
from pathlib import Path

import pytest

from quantlab.config import ConfigError, load_settings


def test_defaults():
    s = load_settings(env={})
    assert s.db_path == Path("data/quantlab.duckdb")
    assert s.history_start == date(2005, 1, 1)
    assert s.minute_history_start == date(2020, 1, 1)
    assert s.close_hour == 18
    assert s.request_interval is None  # 未配置:使用各数据源自己声明的值
    assert s.retries is None
    assert s.retry_wait is None
    assert s.max_fetch_requests == 16
    assert s.sources == {
        "baostock": "quantlab.datasource.baostock",
        "akshare": "quantlab.datasource.akshare",
        "tencent": "quantlab.datasource.tencent",
    }
    assert s.priority == {
        "stock_list": ["baostock"],
        "daily_bars": ["baostock", "akshare", "tencent"],
        "adj_factors": ["baostock", "akshare"],
        "minute_bars": ["baostock"],
        "trade_calendar": ["baostock", "akshare"],
        "daily_status": ["baostock"],
    }
    assert s.backfill_enabled is True
    assert s.backfill_extra_interval == 1.0
    assert s.backfill_batch == 20
    assert s.backfill_max_attempts == 3
    assert s.backfill_retry_hours == [1, 6, 24]


def test_yaml_overrides_and_keeps_other_defaults(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("db_path: /tmp/x.duckdb\nrequest_interval: 0.5\n", encoding="utf-8")
    s = load_settings(f, env={})
    assert s.db_path == Path("/tmp/x.duckdb")
    assert s.request_interval == 0.5
    assert s.retries is None
    assert s.close_hour == 18


def test_yaml_priority_partial_keeps_other_datasets(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("priority:\n  daily_bars: [akshare]\n", encoding="utf-8")
    s = load_settings(f, env={})
    assert s.priority["daily_bars"] == ["akshare"]
    assert s.priority["minute_bars"] == ["baostock"]
    assert s.priority["adj_factors"] == ["baostock", "akshare"]


def test_yaml_sources_replace_defaults(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text(
        "sources:\n  baostock: quantlab.datasource.baostock\n"
        "priority:\n  daily_bars: [baostock]\n  adj_factors: [baostock]\n  trade_calendar: [baostock]\n",
        encoding="utf-8",
    )
    s = load_settings(f, env={})
    assert list(s.sources) == ["baostock"]


@pytest.mark.parametrize(
    "text",
    [
        "priority:\n  daily_bars: [nosuch]\n",  # 名字没在 sources 里登记
        "priority:\n  news: [baostock]\n",  # 未知数据集
        "sources:\n  baostock: quantlab.datasource.baostock\n",  # 默认 priority 里仍有 akshare
    ],
)
def test_bad_priority_or_sources_raise(tmp_path, text):
    f = tmp_path / "c.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f, env={})


def test_env_overrides_yaml(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("db_path: /tmp/a.duckdb\nretries: 1\n", encoding="utf-8")
    s = load_settings(
        env={
            "QUANTLAB_CONFIG": str(f),
            "QUANTLAB_DB_PATH": "/tmp/b.duckdb",
            "QUANTLAB_HISTORY_START": "2010-01-01",
            "QUANTLAB_MINUTE_HISTORY_START": "2021-06-01",
            "QUANTLAB_CLOSE_HOUR": "16",
            "QUANTLAB_REQUEST_INTERVAL": "1.5",
            "QUANTLAB_RETRIES": "4",
            "QUANTLAB_RETRY_WAIT": "2.5",
            "QUANTLAB_MAX_FETCH_REQUESTS": "30",
        }
    )
    assert s.db_path == Path("/tmp/b.duckdb")
    assert s.history_start == date(2010, 1, 1)
    assert s.minute_history_start == date(2021, 6, 1)
    assert s.close_hour == 16
    assert s.request_interval == 1.5
    assert s.retries == 4
    assert s.retry_wait == 2.5
    assert s.max_fetch_requests == 30


def test_explicit_file_takes_precedence_over_env_config(tmp_path):
    a = tmp_path / "a.yaml"
    b = tmp_path / "b.yaml"
    a.write_text("retries: 2\n", encoding="utf-8")
    b.write_text("retries: 5\n", encoding="utf-8")
    assert load_settings(a, env={"QUANTLAB_CONFIG": str(b)}).retries == 2


def test_missing_file():
    with pytest.raises(ConfigError):
        load_settings("/no/such/file.yaml", env={})


def test_file_not_a_mapping(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f, env={})


def test_yaml_invalid_value(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("close_hour: 30\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f, env={})


@pytest.mark.parametrize(
    "env",
    [
        {"QUANTLAB_RETRIES": "abc"},
        {"QUANTLAB_RETRIES": "-1"},
        {"QUANTLAB_REQUEST_INTERVAL": "-0.1"},
        {"QUANTLAB_CLOSE_HOUR": "24"},
        {"QUANTLAB_CLOSE_HOUR": "-1"},
        {"QUANTLAB_HISTORY_START": "not-a-date"},
    ],
)
def test_invalid_values(env):
    with pytest.raises(ConfigError):
        load_settings(env=env)


def test_backfill_env_switch():
    assert load_settings(env={"QUANTLAB_BACKFILL": "0"}).backfill_enabled is False
    assert load_settings(env={"QUANTLAB_BACKFILL": "1"}).backfill_enabled is True
    with pytest.raises(ConfigError):
        load_settings(env={"QUANTLAB_BACKFILL": "maybe"})


def test_backfill_yaml_values(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text(
        "backfill_batch: 5\nbackfill_max_attempts: 2\nbackfill_retry_hours: [2]\n"
        "backfill_extra_interval: 0\n",
        encoding="utf-8",
    )
    s = load_settings(f, env={})
    assert (s.backfill_batch, s.backfill_max_attempts) == (5, 2)
    assert s.backfill_retry_hours == [2]
    assert s.backfill_extra_interval == 0


@pytest.mark.parametrize(
    "text",
    [
        "backfill_batch: 0\n",
        "backfill_max_attempts: 0\n",
        "backfill_extra_interval: -1\n",
        "backfill_retry_hours: []\n",
        "backfill_retry_hours: [1, 0]\n",
    ],
)
def test_backfill_invalid_values(tmp_path, text):
    f = tmp_path / "c.yaml"
    f.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f, env={})


def test_priority_accepts_new_datasets(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("priority:\n  trade_calendar: [akshare]\n", encoding="utf-8")
    s = load_settings(f, env={})
    assert s.priority["trade_calendar"] == ["akshare"]
    assert s.priority["daily_status"] == ["baostock"]
