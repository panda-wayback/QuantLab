from quantlab.datasource.baostock.client import BaostockClient


def create() -> BaostockClient:
    """返回 BaoStock 插件对象;不访问网络,首次取数时才导入 SDK 并登录。"""
    return BaostockClient()


__all__ = ["BaostockClient", "create"]
