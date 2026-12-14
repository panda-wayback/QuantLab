# frontend 架构图

```mermaid
flowchart TD
    User["使用者<br/>鼠标、触控板、键盘"]
    UI["frontend/lib/ui<br/>单页面:工具栏、搜索、最近查看、设置、状态与下载提示(已实现)"]
    CHART["frontend/lib/chart<br/>K 线图与成交量的绘制、时间窗口、拖动缩放、十字线(已实现)"]
    STORE["frontend/lib/store<br/>一段连续的已加载数据、预加载、后台下载进度(已实现)"]
    API["frontend/lib/api<br/>后端 HTTP 客户端,统一错误(已实现)"]
    BE(["backend HTTP 服务"])

    User --> UI
    UI -->|"显示"| CHART
    UI -->|"取数据 / 订阅状态"| STORE
    STORE -->|"读取 / 提交下载 / 查进度"| API
    API --> BE
```

公共文件(不画线):`frontend/lib/models.dart`(股票、K 线、周期、复权、下载任务等数据类型)、`frontend/lib/theme.dart`(颜色与样式)。

分工:
- `chart` 只管「给定一串 K 线和窗口,怎么画、怎么拖」,不知道网络;窗口接近端点时只通过回调告诉上层「需要更早/更新的数据」。
- `store` 是数据的唯一入口:缓存、预加载(只读本地)、缺失区间、下载进度都在这里;`ui` 不直接发请求,搜索股票也经 `store`。
- `ui` 只做组合与交互,不含取数策略。

数据如何分层读取与下载见[读写分离](../docs/server/kline/read-sync/README.md);界面行为见[K 线图展示](../docs/client/kline-chart/README.md)。
