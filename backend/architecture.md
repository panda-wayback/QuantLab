# backend 架构图

```mermaid
flowchart TD
    User["调用方<br/>Flutter 前端 / 浏览器 / Python 代码"]
    API["backend/quantlab/api<br/>HTTP 接口:读取 K 线、查询与取消下载任务(已实现)"]
    ADAPTER["backend/quantlab/adapter<br/>统一取数入口:只读本地并报告缺口,缺的部分按 fetch 模式不取 / 后台下载 / 等待(已实现)"]
    DB["backend/quantlab/db<br/>DuckDB 读写与查询,含复权(已实现)"]
    SYNC["backend/quantlab/sync<br/>后台下载:缺口任务排队、去重、串行取数、逐段写入、进度与取消(已实现)"]
    DS["backend/quantlab/datasource<br/>数据源框架:选源换源、限速、冷却、数据源插件(已实现)"]
    FILE[("quantlab.duckdb<br/>本地数据库文件")]
    NET(["数据源网络服务<br/>BaoStock / 新浪 / 腾讯"])

    User --> API
    API --> ADAPTER
    ADAPTER -->|"只读查询"| DB
    ADAPTER -->|"缺口提交下载 / 查进度"| SYNC
    SYNC -->|"取数"| DS
    DB --> FILE
    DS --> NET
```

`sync` 写库的方式:由 `adapter` 在创建时把 `db` 作为写入器传给 `sync`(与 `datasource` 的状态存储同一约定),`sync` 不直接依赖 `db`,所以没有 `adapter→db`、`sync→db` 构成的三角依赖。读取走 `adapter→db`,写入走注入的写入器;写入每次只持有数据库锁很短的时间,不阻塞读取。数据源的冷却状态与每日请求数同样经 `adapter` 传入的 `db` 落盘。

公共 Module(不画线):`backend/quantlab/models`(已实现)、`backend/quantlab/config`(已实现)。

数据源框架与三个插件(BaoStock、AKShare、腾讯)见[datasource 架构图](quantlab/datasource/architecture.md)。

启动入口 `python -m quantlab`(在 `backend/` 下运行)由 `backend` Module 负责,把 `db`、`adapter`、`api` 组装起来。

读写分离的需求见[读写分离](../docs/server/kline/read-sync/README.md),取数的先后顺序见[本地优先取数](../docs/server/kline/local-first/README.md),数据源的选择与换源规则见[数据源框架](../docs/server/datasource/README.md)。
