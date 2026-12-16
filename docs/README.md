# 文档索引

- [项目进度](progress.md):现在做到哪一步、已知问题、下一步候选;新对话先读这一页。
- [项目架构图](architecture.md):前端、后端的划分与调用关系。
- [界面设计索引](../design/README.md):线框与交互(不在 docs 正文画 UI)。

## server

- [K 线数据](server/kline/README.md):查询 A 股日 K 与 5/15/30/60 分钟 K,本地没有的自动从数据源获取并存入本地,按除权/前复权/后复权返回。

- [读写分离](server/kline/read-sync/README.md)(后端已实现):读本地永不等网络,缺的部分后台下载、逐段可读。

- [后台数据补全](server/backfill/README.md)(需求分析,待确认):后台慢慢补全全市场数据并保持最新,为选股与回测提供数据。

- [本地数据库](server/database/README.md):所有数据只从本地 DuckDB 读取,按数据集登记,多数据集、多来源可扩展,缺数据由数据模块补进库。

## client

- [数据补全进度](client/backfill-progress/README.md):补全规划进度与控制;[线框](../design/backfill-progress.md)已确认,待改实现。
- [任务消费](client/task-consumption/README.md):观察队列与数据源消费者;[线框](../design/task-consumption.md)已确认,待实现。
- [K 线图展示](client/kline-chart/README.md):输入股票代码查看 K 线;[线框](../design/kline-chart.md)已确认并已实现。
