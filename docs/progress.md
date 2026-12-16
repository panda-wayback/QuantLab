# 项目进度

记录现在做到哪一步、有什么已知问题、下一步候选是什么,给新对话一个起点。只记结论和待办,不记讨论过程;详细设计写在各自的功能页或 `interface.yaml` 里,这里只链接。

**怎么用**:新对话开始时先读这一页;一轮做完影响到下面内容时,同一轮更新这一页(新完成的功能、新发现的问题、决定要做或不做的事)。

## 现状

- 后端(`backend/`):[架构图](../backend/architecture.md)列的 7 个 Module(`models`、`config`、`db`、`datasource`、`adapter`、`sync`、`backfill`、`api`)均已实现并通过测试;`python -m quantlab` 可独立运行,默认主源 BaoStock,备用 AKShare(日 K)、腾讯(经 AKShare)。
- 前端(`frontend/`):[功能页](client/kline-chart/README.md)描述的交互均已实现(`frontend/lib`,约 3700 行),可在 macOS 上连接后端实际运行。
- 整个项目还没有 git 提交记录(`backend/`、`frontend/`、`docs/` 均为未跟踪文件)。

## 已知问题

- ~~BaoStock 对某些股票(如 `600036.SH`)请求日 K 时偶发 `login failed!` → 返回 `502`~~:**已查明并验证**(2026-12-13)——`bs.login()` 返回 `error_code=10001011`「黑名单用户」,本机 IP 被 BaoStock 封禁,是数据源侧的环境限制,不是代码缺陷;`600000.SH` 等请求正常是因为该股票数据已在本地库里,命中本地不必访问网络。`client.py` 已正确把 `10001011` 识别为 `SourceRefusedError`。
  - **换源已验证生效**:daily_bars 的 priority 配了 `[baostock, akshare, tencent]`,BaoStock 冷却期间实测换到备用源成功返回 `200`(如 `GET /bars/daily?symbol=600036.SH&start=2025-12-01` )。
  - **minute_bars 没有换源是预期行为**:默认配置 `priority.minute_bars` 只有 `["baostock"]`,没配备用源(AKShare 的分钟 K 能力默认不启用),BaoStock 冷却期间分钟 K 必然失败,不是 bug。
  - **之前反复 502 的 `start=2005-01-01` 全量日 K 请求**,现在实测是 `400 请求范围过大`(该区间需 18 次请求,上限 16 次,`max_fetch_requests` 保护生效),跟换源无关;早先显示 502 可能是当时 DB 覆盖范围不同导致未命中这个上限、真正走到取数失败。
  - **冷却时间不是真实解封时间**:日志里的冷却截止时间是按 `Limits.cooldown_minutes`(默认 30 分钟,翻倍)算出的保守等待值,BaoStock SDK 没有查询真实解封时间的接口,查询网站是第三方工具,代码调不到。

## 已知问题(前端)

- ~~`frontend/lib/search_box.dart` 的 `_select()` 把输入框文字设成「名称 代码」...再次提交时把展示文字当代码发给后端~~:**已修复**(2026-12-13)。加了 `_userEdited` 标记区分"用户输入"与"程序设置的展示文字",`_submit()` 在文字未被用户编辑过时不再当新代码提交。测试见 `frontend/test/app_test.dart`「点击候选切换股票后再次回车,不会把「名称 代码」当成代码提交」。

## 已知问题(性能)

- 拖动时到端点才补数据导致停顿:**已处理**(2026-12-14)。实测本地数据请求总共约 40ms(后端查询约 10ms、网络约 20ms),慢不在后端和网络;原因是预加载太晚(离端点半个窗口才补)加固定 2 秒冷却。现改为离端点不足两个窗口就预加载,补充耗时小于 500ms(命中本地)不冷却。**待用户在真实使用中确认体感**。
- 诊断用的 `[timing]` 输出还在(`backend/quantlab/api/app.py`、`backend/quantlab/adapter/adapter.py`、`frontend/lib/api/api.dart`),确认无问题后删除。

## 读写分离架构(2026-12-14 已实现)

- [读写分离](server/kline/read-sync/README.md)、[前端架构](../frontend/architecture.md)、[后端架构图](../backend/architecture.md):读只读本地(`fetch=none|background|wait`),缺失区间由新增的 `sync` 在后台下载,响应带 `missing` 与 `tasks`;前端拆为 ui / chart / store / api,`store` 负责预加载与下载进度。后端 275 通过、11 跳过;前端 76 通过。
- 偏离线框:预加载缺口的占位是图左右边缘的斜纹带,不是图内的缺口。
- 「周期按需派生」**已实现(2026-12-16)**:15/30/60 分钟由 5 分钟合成,不再单独请求,见[kline-chart 功能页](client/kline-chart/README.md#周期合成已确认2026-12-16)。实现:库里只存 `minute_5`,`db.query_minute_bars` 对 15/30/60 按交易日分组合成(开首根、收末根、高低极值、量额求和、部分组丢弃、先合成后复权再分页);`adapter` 缺口/任务一律按 `minute_5`;`sync` 数据集词汇表只留 `minute_5`。后端 375 通过、11 跳过;前端 112 通过(契约不变,零改动)。
- **待用户在真实使用中确认**拖动和切周期是否不再停顿;确认后删除 `[timing]`。

## 进行中:后台数据补全(2026-12-14)

- 项目目标:拿全 A 股数据 → 选股、回测。现要做后台慢慢补全全市场数据。
- 已写[需求分析页](server/backfill/README.md),**待用户回答其中的待决定问题并确认**,之前不画架构图、不写代码。
- 已完成[数据源实测](server/backfill/data-sources.md):BaoStock 封禁已解除,A 级数据都可取;**缺口**:指数成分历史、行业分类历史、2020 年前分钟 K。东财接口易被限流。下一步:前端线框 → 文档定稿 → 架构图。
- 已确认缺口处理:每天存指数成分快照、回测默认全市场筛选;行业分类先用巨潮补历史;2020 年前分钟 K 不处理。
- [前端线框](client/backfill-progress/README.md)用户已确认(2026-12-14)。
- 用户要求:补全时间方向「先最近、再更早」(已写入补全功能页 2.2),其余无异议。
- 补全功能页用户已确认(2026-12-14);read-sync、local-first、datasource 三页的「不做」条目已同步修订。
- 三层架构图用户已确认(2026-12-14)。
- **后端 `interface.yaml` 已写完待用户过目**:新增 `backend/quantlab/backfill`;修改 `models`(交易日历、每日状态、board_of)、`config`(补全配置)、`datasource` 与 BaoStock/AKShare 插件(新数据集、bulk 大段、low_priority、SourceError.retry_after)、`db`(新数据集、补全单元与进度统计、开关)、`sync`(两级优先级、让路、快照任务、暂停)、`adapter`(可共用 sync)、`api`(`/backfill/*`)、`backend`(组装与启动)。一致性测试通过(29 个)。
- **批次 1 实现完成(2026-12-14 晚)**:按用户确认「先做后端到 backfill」实现并测试通过——`models`(交易日历、每日状态)、`config`(补全配置)、`datasource` 框架(新数据集、bulk 大段、low_priority、retry_after)+ BaoStock/AKShare 插件(交易日历、每日状态)、`db`(交易日历、每日状态、补全单元、股票进度、开关)、`sync`(两级优先级、让路、快照任务、暂停、source_status)、`adapter`(注入共用 sync、只列用户任务)、新 `backfill` 模块(规划、失败重试、暂停、进度统计)。后端全量 359 通过、11 跳过。
- **批次 2 `api` + `backend` 组装完成(2026-12-14 晚)**:`api` 新增 `/backfill/*`(status、datasets、stocks、stocks/{symbol}、failures、sources、POST pause/resume/retry;backfill 为 None 时全 404);`server.build_app` 组装共享 `datasource`+`sync`,随服务启动补全、关闭时先停补全;`BackfillService.pause/resume` 补返回值。后端全量 365 通过、11 跳过。
- **前端补全实现完成(2026-12-14 深夜)**:`api` 增补全接口与数据模型(BackfillStatus、DatasetProgress、StockPage/StockProgress、StockDetail/UnitInfo、FailurePage、SourceStatus);新 `backfill/BackfillStore`(badge 10 秒轮询、补全页 3 秒轮询、轮询不重叠、失败保留旧数据、404 视为未启用、过滤防抖 250ms、翻页、暂停/继续/重试、stockDetail 短时复用);`ui` 新增补全页(整体进度条、各数据集、股票列表/失败项标签页、数据源状态栏、空状态与出错提示)与工具栏「数据」徽标入口(百分比/✓/⚠/⏸/✕),返回保持股票与窗口。前端全量 111 通过(新增 api 9 + backfill 14 + ui 12)、analyze 无警告、macOS 构建成功。
- **真实数据源短时试跑(2026-12-14 晚)**:登录成功,但 BaoStock `query_stock_basic`(股票列表)卡在 socket 等响应 90 秒+ 无返回,已停。判定为数据源连接/服务端问题,非代码缺陷(冷却、重试机制工作正常)。待 BaoStock 恢复后再验;组装进服务后可在正常运行中观察。
- 前端 `interface.yaml` 已写完待用户过目:新增 `frontend/lib/backfill`;修改 `api`(补全接口)、`ui`(补全页、工具栏徽标)、`frontend` 顶层。**前端实现已按 interface 完成**(见上条)。
- 更正耗时:按现有 BaoStock 每天 2000 次预算,全市场日 K+状态+因子约 8.4 天(2026-12-15 按分段修正后重估);预算是否提高待用户决定。
- **分段改为按实际选中的源(2026-12-15 用户确认)**:原先取各候选源的最小值,被备用源的小段声明拖累,补全日 K 每只股票要发 29 次请求(全市场约 80 天)。现改为先定用哪个源、再按该源自己的单次最大区间切分;某源取数失败则排除它、按下一个源的能力重切。同时给 tencent 补上 `bulk_bars=10000`(实测一次可返回全历史)。修后补全一只股票全历史日 K 只发 1 次请求,全市场约 8.4 天。
- (旧)[补全功能页](server/backfill/README.md)已定稿(数据单元、补全规划、两级优先级、持久化、失败重试、耗时量级),**待用户确认**;确认后改 read-sync、画架构图。
- 新增规则 `需求澄清.mdc`(需求不清先理顺、确认再做)。
- 该需求会推翻 read-sync 里「不做批量预下载、不做定时同步」一条,确认后同步修改。
- 分阶段:P1 股票清单+交易日历+全市场日 K → P2 增量更新+完整性检查 → P3 基本面 → P4 分钟 K。

## 下一步候选(未决定,需要时再挑)

- 视情况精简 `backend/quantlab/{db,datasource,adapter}/interface.yaml` 的 `contract` 字段(2026-12-13 已精简过三者的 `tests` 字段,效果有限;`contract` 体量更大但改动要同步搜 `depends` 找调用方,风险更高,建议另开对话评估)。
- 给项目建立最初的 git 提交记录。

## 更新记录

- 2026-12-13:建立本文档;记录后端、前端均已实现的现状与 BaoStock 502 已知问题。
- 2026-12-13:查明 502 的原因是 BaoStock 封禁了本机 IP,不是代码缺陷;遗留问题改为「换源是否生效待确认」。
- 2026-12-13:验证换源对 daily_bars 生效、minute_bars 无备用源是预期配置;`start=2005-01-01` 全量请求实测是 `400` 范围过大保护,非换源问题;发现并记录前端搜索框的真实 bug(提交展示文字当代码)。
- 2026-12-13:修复前端搜索框 bug 并补充测试,65 个前端测试全部通过。
- 2026-12-14:实测查明拖动卡顿不在后端/网络;改为提前预加载(两个窗口)+自适应冷却;右侧「最近查看」点击切换不再改变顺序。
- 2026-12-14:读写分离架构实现完毕:后端新增 `sync`,`fetch` 三种模式与任务接口;前端拆为 ui/chart/store/api 并登记各自 `interface.yaml`,补下载进度的界面测试。
- 2026-12-14(晚):批次 1(后端到 `backfill`)实现完成;批次 2(`api` `/backfill/*` + `backend` 组装)完成,后端全量 365 通过;真实数据源短时试跑被 BaoStock 卡住(见「进行中」),已停。
- 2026-12-14(深夜):前端补全实现完成(api 补全接口、backfill store、ui 补全页与工具栏徽标),前端全量 111 通过、analyze 无警告、macOS 构建成功。
- 2026-12-15:补上补全页「悬停股票行显示各数据集情况」(线框要求,第一版遗漏),前端 112 通过;新增项目规则 `效率.mdc`(省 token、少返工的读写与调试习惯),本次返工教训:测试桩的路径/字段必须照真实接口写(本次因 `/stocks/600000` 与 `/stocks/600000.SH` 不一致连续失败 4 次)、超长单次输出会被截断需分块写。
- 2026-12-15:分段改为按实际选中的源(`datasource` 新增 `plan`/`span_days_for`,`sync` 按源分段并在换源后重切),补全日 K 从每只 29 次请求降到 1 次;tencent 补 `bulk_bars=10000`;后端全量 371 通过、11 跳过。另确认取数**始终串行**(实测同一数据源同时在途请求数恒为 1,所有请求来自同一个 `quantlab-sync` 线程),满足 BaoStock「不支持并发」的限制。
- 2026-12-16:决定并实现「周期按需派生」——15/30/60 分钟由 5 分钟合成,不再单独取数(5 分钟是唯一要请求的分钟周期;日 K 照旧)。kline-chart、read-sync、backfill 功能页已同步;`db.query_minute_bars` 合成、`adapter` 只按 `minute_5` 算缺口、`sync` 词汇表收敛;后端 375 通过、11 跳过,前端 112 通过、契约不变。
- 2026-12-16:**后台下载改为「每个数据源一个消费者」并行消费任务**(取代单个执行者)。总队列不变(用户/补全两级优先级);每个已启用的源一个消费者线程,空闲时领「自己能覆盖、未被排除」的任务(多个源都能做时优先级最高的空闲源领);源取数失败则把该源记入该任务的排除名单、任务放回队列等别的源领,没源可换才 failed。不同源并行、同一源仍串行;`datasource` 新增 `source_names` / `can_cover` / `capable_sources` 三个只读查询,`sync` 改写执行模型,新增 4 个 sync 测试;后端 379 通过、11 跳过。
