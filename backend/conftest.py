import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--network",
        action="store_true",
        default=False,
        help="运行需要访问真实数据源的测试(默认跳过)",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--network"):
        return
    skip = pytest.mark.skip(reason="需要联网,使用 --network 开启")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)
