# 项目进度

记录现在做到哪一步、有什么已知问题、下一步候选是什么,给新对话一个起点。只记结论和待办,不记讨论过程;详细设计写在各自的功能页或 `interface.yaml` 里,这里只链接。

**怎么用**:新对话开始时先读这一页;一轮做完影响到下面内容时,同一轮更新这一页(新完成的功能、新发现的问题、决定要做或不做的事)。

## 现状

- 后端(`backend/`):[架构图](../backend/architecture.md)列的 6 个 Module(`models`、`config`、`db`、`datasource`、`adapter`、`api`)均已实现并通过测试;`python -m quantlab` 可独立运行,默认主源 BaoStock,备用 AKShare(日 K)、腾讯(经 AKShare)。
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
- 「周期按需派生」(15/30/60 分钟由 5 分钟合成)用户决定以后再做。
- **待用户在真实使用中确认**拖动和切周期是否不再停顿;确认后删除 `[timing]`。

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
