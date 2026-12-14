from quantlab.datasource.akshare.client import AkshareSource


def create() -> AkshareSource:
    """返回 AKShare 插件对象;不访问网络,首次取数时才导入 SDK。"""
    return AkshareSource()


__all__ = ["AkshareSource", "create"]
