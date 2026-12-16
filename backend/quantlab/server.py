"""启动入口:按配置组装 db、adapter、api 并运行 HTTP 服务。"""

from __future__ import annotations

import argparse
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI

from quantlab.adapter import Adapter
from quantlab.api import create_app
from quantlab.backfill import BackfillService
from quantlab.config import ConfigError, Settings, load_settings
from quantlab.datasource import DataSources
from quantlab.db import Database, DbError, UNKNOWN_SOURCE
from quantlab.sync import SyncService


def build_app(settings: Settings, sources=None) -> FastAPI:
    db = Database(settings.db_path)
    if isinstance(sources, DataSources):
        datasources = sources
    elif sources is None:
        datasources = DataSources(settings, state=db)
    else:
        plugins = list(sources) if isinstance(sources, (list, tuple)) else [sources]
        datasources = DataSources(settings, plugins=plugins, state=db)
    sources = datasources
    try:
        sync = SyncService(db, sources, settings, unknown_source=UNKNOWN_SOURCE)
        adapter = Adapter(db, settings, sources=sources, sync=sync)
        backfill = BackfillService(db, sync, settings)
        app = create_app(adapter, backfill=backfill, sync=sync)
    except Exception:
        sources.close()
        db.close()
        raise

    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):
        try:
            async with inner(a):
                backfill.start()
                yield
        finally:
            backfill.stop()
            adapter.close()
            sync.close()
            sources.close()
            db.close()

    app.router.lifespan_context = lifespan
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m quantlab", description="QuantLab HTTP 服务")
    parser.add_argument("--config", help="YAML 配置文件")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    try:
        settings = load_settings(args.config)
        app = build_app(settings)
    except (ConfigError, DbError) as e:
        print(f"启动失败: {e}", file=sys.stderr)
        return 1

    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port)
    return 0
