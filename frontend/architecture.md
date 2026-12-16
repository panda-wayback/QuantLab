# frontend 架构图

```mermaid
flowchart TD
    User["使用者<br/>鼠标、触控板、键盘"]
    UI["frontend/lib/ui<br/>应用壳;行情列表工作台+K线;数据区;回测占位;设置(已实现/进行中)"]
    CHART["frontend/lib/chart<br/>K线、成交量、均线、叠加折线、附图(进行中)"]
    STORE["frontend/lib/store<br/>主图 K 线数据与预加载(已实现)"]
    POOL["frontend/lib/pool<br/>收藏组/分类/组合/最近:本机列表与成员(进行中)"]
    BACKFILL["frontend/lib/backfill<br/>补全与任务消费观察(已实现)"]
    API["frontend/lib/api<br/>后端 HTTP 客户端(已实现)"]
    BE(["backend HTTP 服务"])
    PREFS[(本机 SharedPreferences)]

    User --> UI
    UI -->|"显示"| CHART
    UI -->|"主图取数"| STORE
    UI -->|"列表增删改"| POOL
    UI -->|"补全/消费"| BACKFILL
    STORE --> API
    BACKFILL --> API
    API --> BE
    POOL --> PREFS
```

公共文件(不画线):`models.dart`、`theme.dart`。线框见 [`design/stock-pool.md`](../design/stock-pool.md)、[`design/kline-chart.md`](../design/kline-chart.md)。

分工:
- `pool` 只管本地股票列表(多收藏组/分类/组合/最近),不发网络;`ui` 点行开图时再调 `store`。
- `chart` 只画传入的主图 K 线、均线周期、叠加序列与附图类型,不取数。
- `store` / `backfill` 职责不变。
