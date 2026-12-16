# backend 架构图

> **待确认**:新增 `backfill` Module(2026-12-14,见[后台数据补全](../docs/server/backfill/README.md)),以及 `sync`、`datasource`、`db`、`api` 因它产生的变更。确认前不改各 `interface.yaml`。

```mermaid
flowchart TD
    API["backend/quantlab/api<br/>HTTP 接口:读取 K 线、下载任务、消费观察、补全进度与控制(已实现)"]
    ADAPTER["backend/quantlab/adapter<br/>统一取数入口:只读本地并报告缺口,缺的部分按 fetch 模式不取 / 后台下载 / 等待(已实现)"]
    BACKFILL["backend/quantlab/backfill<br/>后台补全:规划缺口、产生低优先级任务、失败重试、暂停继续、进度统计(设计中)"]
    DB["backend/quantlab/db<br/>DuckDB 读写与查询,含复权;新增补全记录与新数据集(已实现;扩展设计中)"]
    SYNC["backend/quantlab/sync<br/>后台下载:每数据源一个消费者空闲领任务、两级优先级排队、去重、并行取数、逐段写入、进度与取消(已实现)"]
    DS["backend/quantlab/datasource<br/>数据源框架:选源换源、限速、冷却、数据源插件;新增数据集(已实现)"]
    NET(["数据源网络服务<br/>BaoStock / 新浪 / 腾讯 / 巨潮 / 中证"])

    API --> ADAPTER
    API -->|"进度 / 控制"| BACKFILL
    API -->|"消费观察"| SYNC
    ADAPTER -->|"只读查询"| DB
    ADAPTER -->|"用户任务(高优先级)"| SYNC
    BACKFILL -->|"应有 / 已有数据、进度统计、失败记录"| DB
    BACKFILL -->|"补全任务(低优先级)"| SYNC
    SYNC -->|"取数"| DS
    DS --> NET
```

调用方(Flutter 前端、浏览器、Python 代码)从 `api` 进入;`db` 对应本地文件 `quantlab.duckdb`;数据源与各插件的细节见[datasource 架构图](quantlab/datasource/architecture.md)。两者不再画进本图以保持一层不超过 7 个节点。

主链路:`api` → `adapter` / `backfill` → `sync` → `datasource` → 网络。两个入口并行进入同一个 `sync`:`adapter`(用户查看)与 `backfill`(后台补全),任务在总队列里分两级排队;`sync` 为每个启用的数据源各启动一个消费者,空闲时领自己能做的任务,不同源并行、同一源串行。`api` 另可直接读 `sync` 做消费观察(`/sync/queue` 等),不经过 `backfill`。

- 依赖:`api→backfill`、`api→sync`(消费可见性)、`backfill→sync`、`backfill→db`。`backfill` 不直接访问数据源,也不自己下载:它只决定「缺什么、按什么顺序」,取数一律经 `sync`。
- `sync` 写库的方式沿用现有约定:由启动入口创建时把 `db` 作为写入器传给 `sync`,`sync` 不直接依赖 `db`;所以图上没有 `sync→db`。`backfill→db` 只读已获取记录并写补全自己的记录(失败记录、暂停开关、单元完成状态),不写行情数据。
- **`sync` 与 `datasource` 的实例由启动入口创建并同时交给 `adapter` 与 `backfill`**(原先由 `adapter` 内部创建,这是实现上的变更)。
- 冷却状态与每日请求数仍经注入的 `db` 落盘。

## 本次变更的 Module

| Module | 变更 |
|---|---|
| `backfill`(新) | 补全规划(滚动、先最近后更早)、失败与重试、暂停/继续、进度统计、每日增量与快照任务的触发 |
| `sync` | 任务带优先级(用户 / 补全);每取完一小段让用户任务先做;任务不再只限日 K 与分钟 K,能承载新数据集的取数 |
| `datasource` | 新数据集的取数能力(交易日历、分红送配、股本变动、财务、快照等),各数据集声明来源与限制;日 K 增加每日 ST、停牌、估值字段 |
| `db` | 新数据集的存储;补全记录(失败、开关、单元完成状态);进度统计查询 |
| `api` | 新增补全的进度、各数据集进度、股票列表、失败项、暂停/继续/重试 |
| `adapter` | 提交任务时标为用户优先级;其余不变 |
| `backend`(启动入口) | 创建 `sync`、`datasource`、`backfill` 并随服务启动补全;关闭时先停补全 |

公共 Module(不画线):`backend/quantlab/models`(已实现,新数据集的数据格式也定义在此)、`backend/quantlab/config`(已实现)。

启动入口 `python -m quantlab`(在 `backend/` 下运行)由 `backend` Module 负责,把 `db`、`datasource`、`sync`、`adapter`、`backfill`、`api` 组装起来。

读写分离的需求见[读写分离](../docs/server/kline/read-sync/README.md),取数的先后顺序见[本地优先取数](../docs/server/kline/local-first/README.md),数据源的选择与换源规则见[数据源框架](../docs/server/datasource/README.md),后台补全见[后台数据补全](../docs/server/backfill/README.md)。
