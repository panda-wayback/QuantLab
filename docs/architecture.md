# 项目架构图

```mermaid
flowchart TD
    FE["frontend<br/>Flutter 前端"]
    BE["backend<br/>A 股数据的本地存储、HTTP 查询服务与后台数据补全(查询已实现;补全设计中)"]
    FILE[("quantlab.duckdb<br/>本地数据库文件")]
    BS(["BaoStock 网络服务(主)"])
    AK(["新浪行情 经 AKShare(日 K 备用)"])
    TX(["腾讯行情 经 AKShare(日 K 备用)"])

    FE -->|"HTTP 查询 / 补全进度与控制"| BE
    BE --> FILE
    BE --> BS
    BE -.->|"主源失败时"| AK
    BE -.->|"仍失败时"| TX
```

模块架构图:[backend](../backend/architecture.md)、[frontend](../frontend/architecture.md)(待确认)

前端、后端分目录存放:后端在 `backend/`,前端在 `frontend/`,文档在 `docs/`。
