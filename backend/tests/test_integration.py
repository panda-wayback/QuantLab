"""根 Module 的集成测试:接口格式、依赖关系、SDK 使用范围,以及 Adapter 与 db 串联。"""

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
import yaml

from quantlab.adapter import Adapter
from quantlab.adapter.tests.fake_source import FakeSource
from quantlab.config import Settings
from quantlab.datasource import Capability
from quantlab.db import Database
from quantlab.models import (
    DAILY_BAR_COLUMNS,
    MINUTE_BAR_COLUMNS,
    StockInfo,
)

ROOT = Path(__file__).resolve().parent.parent.parent  # 仓库根
BACKEND = ROOT / "backend"
REQUIRED = ["name", "function", "modules", "input", "output", "contract", "depends", "tests"]


def load_all() -> dict[str, dict]:
    """从根 interface.yaml 逐级收集已登记的 Module,键为仓库根相对路径。"""
    found: dict[str, dict] = {}

    def visit(rel: str) -> None:
        path = ROOT / rel / "interface.yaml" if rel else ROOT / "interface.yaml"
        assert path.is_file(), f"登记的 Module 缺少 interface.yaml: {rel or '.'}"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        found[rel or "."] = data
        for m in data["modules"]:
            visit(str(Path(rel) / m["path"]) if rel else m["path"])

    visit("")
    return found


MODULES = load_all()


@pytest.mark.parametrize("path", sorted(MODULES))
def test_interface_has_required_fields(path):
    data = MODULES[path]
    missing = [k for k in REQUIRED if k not in data]
    assert not missing, f"{path} 缺少字段 {missing}"
    assert data["contract"], f"{path} 的 contract 不能为空"
    assert data["tests"], f"{path} 的 tests 不能为空"
    for section in ("input", "output"):
        for item in data[section]:
            assert set(item) == {"name", "type", "desc"}, f"{path}.{section}: {item.get('name')}"
    for err in data.get("errors", []):
        assert set(err) == {"code", "desc"}
    if data["modules"]:
        assert any("Integration Test" in str(t) for t in data["tests"]), f"{path} 有子 Module,tests 需含 Integration Test"


def test_parent_modules_match_child_function():
    for path, data in MODULES.items():
        for m in data["modules"]:
            child = str(Path(path) / m["path"]) if path != "." else m["path"]
            assert (ROOT / child / "interface.yaml").is_file()
            assert m["function"] == MODULES[child]["function"], f"{child} 的 function 与上级登记不一致"


def test_depends_point_to_registered_modules_and_have_no_cycles():
    graph: dict[str, list[str]] = {}
    for path, data in MODULES.items():
        deps = []
        for dep in data["depends"]:
            if dep.startswith("ext:"):
                continue
            assert dep in MODULES, f"{path} 依赖了未登记的 Module: {dep}"
            deps.append(dep)
        graph[path] = deps

    state: dict[str, int] = {}

    def dfs(node: str, stack: list[str]) -> None:
        state[node] = 1
        for nxt in graph[node]:
            assert state.get(nxt) != 1, f"循环依赖: {' -> '.join([*stack, node, nxt])}"
            if nxt not in state:
                dfs(nxt, [*stack, node])
        state[node] = 2

    for n in graph:
        if n not in state:
            dfs(n, [])


def _import_pattern(*modules: str):
    import re

    return re.compile(rf"^\s*(import|from)\s+({'|'.join(modules)})\b", re.M)


def _impl_files(*exclude_prefixes: str):
    for py in (BACKEND / "quantlab").rglob("*.py"):
        rel = py.relative_to(BACKEND).as_posix()
        if "/tests/" in rel or rel.startswith(exclude_prefixes):
            continue
        yield rel, py.read_text(encoding="utf-8")


def test_only_plugins_import_sdks_and_only_db_imports_duckdb():
    sdk = _import_pattern("baostock", "akshare")
    duck = _import_pattern("duckdb")
    plugin_dirs = (
        "quantlab/datasource/baostock/",
        "quantlab/datasource/akshare/",
        "quantlab/datasource/tencent/",
    )
    for rel, text in _impl_files(*plugin_dirs):
        assert not sdk.search(text), f"{rel} 直接依赖了数据源 SDK"
    plugin = _import_pattern(r"quantlab\.datasource\.(baostock|akshare|tencent)")
    for rel, text in _impl_files(*plugin_dirs):
        assert not plugin.search(text), f"{rel} 直接依赖了具体数据源插件(应只靠配置加载)"
    for rel, text in _impl_files("quantlab/db/"):
        assert not duck.search(text), f"{rel} 直接访问了 duckdb"


def test_adapter_and_db_chain_with_fake_source():
    sym = "600000.SH"
    days = pd.bdate_range("2024-01-02", "2024-01-12")
    daily = pd.DataFrame(
        {
            "symbol": sym, "trade_date": days,
            "open": [10.0 if d < pd.Timestamp("2024-01-08") else 5.0 for d in days],
            "high": 12.0, "low": 4.0,
            "close": [10.0 if d < pd.Timestamp("2024-01-08") else 5.0 for d in days],
            "volume": 100.0, "amount": 1000.0,
        }
    )
    daily["high"] = daily["close"] + 1
    daily["low"] = daily["close"] - 1
    minute = pd.DataFrame(
        {
            "symbol": sym, "freq": 5,
            "bar_time": pd.to_datetime(["2024-01-02 09:35:00", "2024-01-08 09:35:00"]),
            "open": [10.0, 5.0], "high": [11.0, 6.0], "low": [9.0, 4.0], "close": [10.0, 5.0],
            "volume": 100.0, "amount": 1000.0,
        }
    )
    factors = pd.DataFrame({"symbol": sym, "ex_date": pd.to_datetime(["2024-01-08"]), "factor": [2.0]})
    src = FakeSource(
        stocks=[StockInfo(sym, "浦发银行", "SH", date(1999, 11, 10))],
        daily={sym: daily},
        minute={(sym, 5): minute},
        factors={sym: factors},
    )
    db = Database(":memory:")
    adapter = Adapter(db, Settings(retries=0, request_interval=0), sources=src, now=lambda: datetime(2024, 3, 1, 19, 0))
    try:
        start, end = date(2024, 1, 1), date(2024, 1, 31)
        none = adapter.get_daily_bars(sym, start, end)
        hfq = adapter.get_daily_bars(sym, start, end, "hfq")
        qfq = adapter.get_daily_bars(sym, start, end, "qfq")
        assert list(none.columns) == DAILY_BAR_COLUMNS
        assert hfq["close"].tolist() == [10.0] * len(days)  # 除权前后连续
        assert qfq["close"].tolist() == [5.0] * len(days)
        assert qfq["close"].iloc[-1] == none["close"].iloc[-1]

        m_none = adapter.get_minute_bars(sym, 5, start, end)
        m_hfq = adapter.get_minute_bars(sym, 5, start, end, "hfq")
        assert list(m_none.columns) == MINUTE_BAR_COLUMNS
        assert m_none["close"].tolist() == [10.0, 5.0] and m_hfq["close"].tolist() == [10.0, 10.0]

        # 再次查询全部来自数据库:数据源没有新增请求
        n = len(src.calls)
        adapter.get_daily_bars(sym, start, end, "qfq")
        adapter.get_minute_bars(sym, 5, start, end, "qfq")
        assert len(src.calls) == n
    finally:
        adapter.close()
        db.close()


# ---- 数据源框架:默认配置下的真实插件 ----


def test_default_config_loads_real_plugins_without_sdks(monkeypatch):
    import sys

    from quantlab.datasource import Capability, DataSources

    monkeypatch.setitem(sys.modules, "baostock", None)
    monkeypatch.setitem(sys.modules, "akshare", None)
    hub = DataSources(Settings())
    assert hub.primary("daily_bars") == "baostock"
    assert hub.primary("minute_bars") == "baostock"
    hub.close()  # 没取过数,关闭安全


def test_baostock_refused_falls_back_to_akshare_for_daily_and_factors(monkeypatch):
    import sys
    import types

    from quantlab.datasource import Capability, SourceError

    bs = types.ModuleType("baostock")
    bs.login = lambda: types.SimpleNamespace(error_code="10001011", error_msg="黑名单用户")
    bs.logout = lambda: None
    monkeypatch.setitem(sys.modules, "baostock", bs)

    ak = types.ModuleType("akshare")

    def daily(symbol, start_date="", end_date="", adjust=""):
        if adjust == "hfq-factor":
            return pd.DataFrame(
                {"date": pd.to_datetime(["2024-01-08", "1900-01-01"]), "hfq_factor": ["2.0", "1.0"]}
            )
        days = pd.bdate_range(pd.Timestamp(start_date), pd.Timestamp(end_date))
        return pd.DataFrame(
            {"date": days.strftime("%Y-%m-%d"), "open": 10.0, "high": 11.0, "low": 9.0,
             "close": 10.0, "volume": 100.0, "amount": 1000.0, "outstanding_share": 1e9,
             "turnover": 0.01}
        )

    ak.stock_zh_a_daily = daily
    monkeypatch.setitem(sys.modules, "akshare", ak)

    db = Database(":memory:")
    db.save_stocks([StockInfo("600000.SH", "浦发银行", "SH", date(1999, 11, 10))])
    adapter = Adapter(
        db, Settings(retries=0, request_interval=0), now=lambda: datetime(2024, 3, 1, 19, 0)
    )
    try:
        out = adapter.get_daily_bars("600000", date(2024, 1, 2), date(2024, 1, 12), "hfq")
        assert len(out) == 9 and out["close"].tolist() == [10.0] * 4 + [20.0] * 5
        assert db.covered_ranges("600000.SH", "daily") == [(date(2024, 1, 2), date(2024, 1, 12), "akshare")]
        assert db.adj_factor_source("600000.SH") == "akshare"
        # 分钟 K 只配了 BaoStock,主源被拒绝时没有备用源,报错且提示暂停
        with pytest.raises(SourceError, match="已暂停请求"):
            adapter.get_minute_bars("600000", 5, date(2024, 1, 2), date(2024, 1, 3))
    finally:
        adapter.close()
        db.close()


def test_default_chunking_keeps_frontend_ranges_within_request_cap():
    """前端一次最多请求:日 K 约 1 年、分钟 K 约 2 个月;按各源每次 250 条分段后,不超过默认请求上限。"""
    import math

    from quantlab.datasource import Capability, DataSources

    s = Settings()
    hub = DataSources(s)
    try:
        assert hub.max_span_days("daily_bars") == 350
        assert [hub.max_span_days("minute_bars", f) for f in (5, 15, 30, 60)] == [5, 15, 31, 62]
        assert math.ceil(366 / hub.max_span_days("daily_bars")) <= s.max_fetch_requests
        for freq in (5, 15, 30, 60):
            assert math.ceil(61 / hub.max_span_days("minute_bars", freq)) <= s.max_fetch_requests
    finally:
        hub.close()


def test_refusal_cooldown_survives_backend_restart(monkeypatch):
    """被 BaoStock 拒绝后,冷却状态存进数据库;重启后端(新的 Adapter)后冷却期内不再登录。"""
    import sys
    import types

    logins = []
    bs = types.ModuleType("baostock")

    def login():
        logins.append(1)
        return types.SimpleNamespace(error_code="10001011", error_msg="黑名单用户")

    bs.login, bs.logout = login, lambda: None
    monkeypatch.setitem(sys.modules, "baostock", bs)
    ak = types.ModuleType("akshare")
    ak.stock_zh_a_daily = lambda symbol, start_date="", end_date="", adjust="": pd.DataFrame(
        {"date": pd.bdate_range(pd.Timestamp(start_date), pd.Timestamp(end_date)).strftime("%Y-%m-%d"),
         "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.0, "volume": 100.0,
         "amount": 1000.0, "turnover": 0.01}
    ) if adjust != "hfq-factor" else pd.DataFrame(
        {"date": pd.to_datetime(["1900-01-01"]), "hfq_factor": ["1.0"]}
    )
    monkeypatch.setitem(sys.modules, "akshare", ak)

    db = Database(":memory:")
    db.save_stocks([StockInfo("600000.SH", "浦发银行", "SH", date(1999, 11, 10))])
    now = {"t": datetime(2024, 3, 1, 19, 0)}
    settings = Settings(retries=0, request_interval=0)
    first = Adapter(db, settings, now=lambda: now["t"])
    try:
        first.get_daily_bars("600000", date(2024, 1, 2), date(2024, 1, 5))
    finally:
        first.close()
    assert len(logins) == 1
    assert db.load_source_state("baostock")["cooldown_until"] == datetime(2024, 3, 2, 7, 0)  # 12 小时

    now["t"] = datetime(2024, 3, 1, 20, 0)  # 重启后端:新 Adapter,同一个数据库
    second = Adapter(db, settings, now=lambda: now["t"])
    try:
        out = second.get_daily_bars("600000", date(2024, 1, 8), date(2024, 1, 12))
        assert len(out) == 5
        assert len(logins) == 1  # 冷却期内没有再向 BaoStock 登录
        assert second._sources.status()["baostock"]["refusal_count"] == 1
    finally:
        second.close()
        db.close()


# ---- 启动入口:build_app / python -m quantlab ----


def _fake_source():
    sym = "600000.SH"
    days = pd.bdate_range("2024-01-02", "2024-01-12")
    close = [10.0 if d < pd.Timestamp("2024-01-08") else 5.0 for d in days]
    daily = pd.DataFrame(
        {"symbol": sym, "trade_date": days, "open": close, "high": [c + 1 for c in close],
         "low": [c - 1 for c in close], "close": close, "volume": 100.0, "amount": 1000.0}
    )
    minute = pd.DataFrame(
        {"symbol": sym, "freq": 5,
         "bar_time": pd.to_datetime(["2024-01-02 09:35:00", "2024-01-08 09:35:00"]),
         "open": [10.0, 5.0], "high": [11.0, 6.0], "low": [9.0, 4.0], "close": [10.0, 5.0],
         "volume": 100.0, "amount": 1000.0}
    )
    factors = pd.DataFrame({"symbol": sym, "ex_date": pd.to_datetime(["2024-01-08"]), "factor": [2.0]})
    return FakeSource(
        stocks=[StockInfo(sym, "浦发银行", "SH", date(1999, 11, 10))],
        daily={sym: daily}, minute={(sym, 5): minute}, factors={sym: factors},
    )


def _can_open_in_other_process(path) -> bool:
    import subprocess
    import sys

    code = "import duckdb,sys; duckdb.connect(sys.argv[1])"
    return subprocess.run([sys.executable, "-c", code, str(path)], capture_output=True).returncode == 0


def test_build_app_http_chain_and_shutdown_closes_database(tmp_path):
    from fastapi.testclient import TestClient

    from quantlab.server import build_app

    db_path = tmp_path / "q.duckdb"
    src = _fake_source()
    app = build_app(Settings(db_path=db_path, retries=0, request_interval=0), sources=src)
    q = {"symbol": "600000", "start": "2024-01-01", "end": "2024-01-31", "fetch": "wait"}
    with TestClient(app) as client:
        closes = {a: [r["close"] for r in client.get("/bars/daily", params={**q, "adjust": a}).json()["bars"]]
                  for a in ("none", "hfq", "qfq")}
        assert closes["none"] == [10.0] * 4 + [5.0] * 5
        assert closes["hfq"] == [10.0] * 9 and closes["qfq"] == [5.0] * 9
        m = client.get("/bars/minute", params={**q, "freq": 5, "adjust": "hfq"}).json()["bars"]
        assert [r["close"] for r in m] == [10.0, 10.0]
        n = len(src.calls)
        client.get("/bars/daily", params=q)
        client.get("/bars/minute", params={**q, "freq": 5})
        assert len(src.calls) == n  # 再次查询全部来自数据库
        assert not _can_open_in_other_process(db_path)  # 运行中数据库被服务占用
    assert src.closed
    assert _can_open_in_other_process(db_path)  # 应用关闭后数据库已关闭


def test_build_app_fails_when_database_is_locked(tmp_path):
    import subprocess
    import sys

    from quantlab.db import DbError
    from quantlab.server import build_app

    path = str(tmp_path / "q.duckdb")
    code = "import duckdb,sys,time\nc = duckdb.connect(sys.argv[1])\nprint('ready',flush=True)\ntime.sleep(30)\n"
    proc = subprocess.Popen([sys.executable, "-c", code, path], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        with pytest.raises(DbError):
            build_app(Settings(db_path=path))
    finally:
        proc.kill()
        proc.wait()


def test_main_fails_with_reason_on_bad_config(capsys):
    from quantlab.server import main

    assert main(["--config", "/no/such/file.yaml"]) == 1
    assert "启动失败" in capsys.readouterr().err


def test_build_app_backfill_runs_and_control_works(tmp_path):
    from fastapi.testclient import TestClient

    from quantlab.server import build_app

    db_path = tmp_path / "q.duckdb"
    src = _fake_source()
    src.capabilities = [
        Capability("stock_list"),
        Capability("trade_calendar"),
        Capability("daily_bars", max_bars=261, bulk_bars=2610),
        Capability("daily_status", max_bars=261, bulk_bars=2610),
        Capability("minute_bars", freqs=(5,), max_bars=960),
        Capability("adj_factors"),
    ]
    src.calendar = pd.DataFrame({"trade_date": ["2024-01-01", "2024-01-02"], "is_trading": [False, True]})
    app = build_app(
        Settings(db_path=db_path, retries=0, request_interval=0, backfill_extra_interval=0),
        sources=src,
    )
    with TestClient(app) as client:
        # 补全已随服务启动:状态接口可用
        st = client.get("/backfill/status").json()
        assert st["state"] in ("running", "done") and st["total"] >= 2
        # 等补全把股票列表与单元登记完,再手动把快照任务完成太慢;只验证控制接口与股票页可用
        ds = client.get("/backfill/datasets").json()
        assert [d["dataset"] for d in ds] == ["stock_list", "trade_calendar", "adj_factors", "daily", "daily_status"]
        r = client.post("/backfill/pause")
        assert r.status_code == 200 and r.json()["state"] in ("running", "paused")
        assert client.post("/backfill/resume").status_code == 200
        assert client.post("/backfill/retry").status_code == 200
        assert client.get("/backfill/stocks").status_code == 200
        assert client.get("/backfill/failures").status_code == 200
        assert client.get("/backfill/sources").status_code == 200
    assert src.closed
