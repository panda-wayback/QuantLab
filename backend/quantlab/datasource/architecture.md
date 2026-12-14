# datasource 架构图

```mermaid
flowchart TD
    Caller["调用方<br/>backend/quantlab/sync"]
    HUB["backend/quantlab/datasource<br/>数据源框架:能力声明、按优先级选源与换源、串行请求、限速、频率预算、落盘冷却(已实现)"]
    BSP["datasource/baostock<br/>股票列表、日 K、分钟 K、复权因子(已实现)"]
    AKP["datasource/akshare<br/>日 K、复权因子;分钟 K 能力已声明未启用(已实现)"]
    TXP["datasource/tencent<br/>日 K(已实现)"]
    BS(["BaoStock 网络服务"])
    AK(["新浪行情(经 AKShare)"])
    TX(["腾讯行情(经 AKShare)"])

    Caller --> HUB
    HUB -.->|"按 settings.sources 加载"| BSP
    HUB -.->|"按 settings.sources 加载"| AKP
    HUB -.->|"按 settings.sources 加载"| TXP
    BSP --> BS
    AKP --> AK
    TXP --> TX
```

插件依赖 `datasource` 的约定(能力声明、错误类型),`datasource` 不依赖插件,靠配置加载。冷却状态与每日请求数经调用方传入的状态存储落盘(`datasource` 只依赖状态存储的约定,不依赖 `db`)。股票列表由 `adapter` 直接经 `datasource` 取得,图中调用方仅画下载这条主链路。

选源与换源规则见[数据源框架](../../../docs/server/datasource/README.md)。
