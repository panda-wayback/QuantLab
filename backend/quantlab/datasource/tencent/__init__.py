from quantlab.datasource.tencent.client import TencentSource


def create() -> TencentSource:
    """返回腾讯数据源插件;不访问网络,首次取数时才导入 AKShare。"""
    return TencentSource()


__all__ = ["TencentSource", "create"]
