import 'package:material_ui/material_ui.dart';

import '../backfill/consumption_store.dart';
import '../models.dart';
import '../theme.dart';

/// 下载监视:总览 / 总任务列表 / 最近完成 / 单源最近执行。
///
/// 四屏共用同一份快照;进页立刻画缓存,不转圈。
class ConsumptionPanel extends StatefulWidget {
  const ConsumptionPanel({
    super.key,
    required this.store,
    this.onOpenSettings,
  });

  final ConsumptionStore store;
  final VoidCallback? onOpenSettings;

  @override
  State<ConsumptionPanel> createState() => _ConsumptionPanelState();
}

class _ConsumptionPanelState extends State<ConsumptionPanel> {
  @override
  void initState() {
    super.initState();
    widget.store.open();
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.store.state;
    if (s.error != null && !s.ready && s.disconnected) {
      return _disconnected(s);
    }
    return switch (s.screen) {
      MonitorScreen.overview => _overview(s),
      MonitorScreen.taskList => _taskListScreen(s),
      MonitorScreen.recent => _recentScreen(s),
      MonitorScreen.source => _sourceScreen(s),
    };
  }

  Widget _disconnected(ConsumptionState s) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            s.disconnected ? '连不上后端' : (s.error ?? '出错'),
            key: const Key('consumptionDisconnected'),
          ),
          const SizedBox(height: 10),
          FilledButton(
            onPressed: () => widget.store.open(),
            child: const Text('重试'),
          ),
          if (s.disconnected && widget.onOpenSettings != null) ...[
            const SizedBox(height: 8),
            TextButton(onPressed: widget.onOpenSettings, child: const Text('去设置')),
          ],
        ],
      ),
    );
  }

  // ---- 线框 1:总览 ----

  Widget _overview(ConsumptionState s) {
    final q = s.queue;
    final queued = q.queuedUser + q.queuedBackfill;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: Align(
            alignment: Alignment.centerRight,
            child: Text(
              _updatedLabel(s.updatedAt),
              style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 6, 12, 0),
          child: Row(
            key: const Key('consumptionQueue'),
            children: [
              Expanded(
                child: _metricTile(
                  label: '排队',
                  value: '$queued',
                  hint: '高${q.queuedUser}·低${q.queuedBackfill}',
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: _metricTile(label: '进行中', value: '${q.running}', hint: '正在跑'),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: _metricTile(label: '今日完成', value: '${q.doneToday}', hint: ''),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: _metricTile(label: '失败', value: '${q.failedToday}', hint: ''),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
            children: [
              _navTile(
                key: const Key('monitorLinkTaskList'),
                title: '总任务列表',
                subtitle: '$queued 排队 · ${q.running} 正在执行',
                onTap: widget.store.goTaskList,
              ),
              const SizedBox(height: 8),
              _navTile(
                key: const Key('monitorLinkRecent'),
                title: '最近完成',
                subtitle: '今日已完成 ${q.doneToday} · 失败 ${q.failedToday}',
                onTap: widget.store.goRecent,
              ),
              const SizedBox(height: 16),
              const Text('工作源', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              const SizedBox(height: 8),
              if (s.workers.isEmpty)
                const Padding(
                  padding: EdgeInsets.all(12),
                  child: Text('暂无工作源', style: TextStyle(color: AppColors.textSecondary)),
                )
              else
                for (final e in s.workers.entries) ...[
                  _workerCard(e.key, e.value),
                  const SizedBox(height: 8),
                ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _metricTile({
    required String label,
    required String value,
    required String hint,
  }) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
      decoration: BoxDecoration(
        color: AppColors.panel,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label,
            style: const TextStyle(fontSize: 11, color: AppColors.textSecondary),
          ),
          const SizedBox(height: 4),
          Text(
            value,
            style: numberStyle(size: 20, weight: FontWeight.w700),
          ),
          if (hint.isNotEmpty) ...[
            const SizedBox(height: 2),
            Text(
              hint,
              style: const TextStyle(fontSize: 11, color: AppColors.textSecondary),
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ],
      ),
    );
  }

  Widget _navTile({
    required Key key,
    required String title,
    required String subtitle,
    required VoidCallback onTap,
  }) {
    return Material(
      color: AppColors.panel,
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        key: key,
        onTap: onTap,
        borderRadius: BorderRadius.circular(8),
        hoverColor: AppColors.panelRaised,
        child: Container(
          padding: const EdgeInsets.fromLTRB(14, 14, 10, 14),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: AppColors.border),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
                    ),
                  ],
                ),
              ),
              const Icon(Icons.chevron_right, color: AppColors.textSecondary, size: 22),
            ],
          ),
        ),
      ),
    );
  }

  Widget _workerCard(String name, SyncConsumer c) {
    final cur = c.current;
    final statusLabel = switch (c.state) {
      'cooling' => c.cooldownUntil == null
          ? '冷却中'
          : '冷却中 · 约 ${_hm(c.cooldownUntil!)} 后恢复',
      'unavailable' => '不可用',
      _ => '正常',
    };
    final currentLine = cur == null
        ? '当前 —'
        : '当前 ${_datasetLabel(cur.dataset)}  ${cur.symbol}'
            '${cur.elapsedSeconds != null ? ' · ${_sec(cur.elapsedSeconds!)}' : ''}';
    final meta = [
      '今日 ${c.requestsToday} 次',
      if (c.budgetRemaining != null) '预算约 ${c.budgetRemaining}/天',
    ].join(' · ');
    return Material(
      color: AppColors.panel,
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        key: Key('consumer-$name'),
        onTap: () => widget.store.goSource(name),
        borderRadius: BorderRadius.circular(8),
        hoverColor: AppColors.panelRaised,
        child: Container(
          padding: const EdgeInsets.fromLTRB(14, 12, 10, 12),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: AppColors.border),
          ),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text.rich(
                      TextSpan(
                        children: [
                          TextSpan(
                            text: name,
                            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14),
                          ),
                          TextSpan(
                            text: ' · $statusLabel',
                            style: TextStyle(
                              fontWeight: FontWeight.w500,
                              fontSize: 13,
                              color: c.state == 'normal'
                                  ? AppColors.textSecondary
                                  : AppColors.accent,
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      currentLine,
                      style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      meta,
                      style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      '查看该源执行',
                      style: TextStyle(fontSize: 12, color: AppColors.accent),
                    ),
                  ],
                ),
              ),
              const Padding(
                padding: EdgeInsets.only(top: 2),
                child: Icon(Icons.chevron_right, color: AppColors.textSecondary, size: 22),
              ),
            ],
          ),
        ),
      ),
    );
  }

  // ---- 线框 2:总任务列表 ----

  Widget _taskListScreen(ConsumptionState s) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _subHeader('总任务列表', onBack: widget.store.goOverview),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            children: [
              Text(
                '正在执行 · ${s.running.length}',
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 6),
              _table(
                key: const Key('consumptionTaskList'),
                headers: const ['工作源', '优先级', '数据集', '对象', '区间', '耗时'],
                empty: '没有正在执行的',
                rows: [
                  for (final it in s.running)
                    [
                      it.source ?? '—',
                      _pri(it.priority),
                      _datasetLabel(it.dataset),
                      it.symbol,
                      _range(it),
                      it.elapsedSeconds == null ? '—' : _sec(it.elapsedSeconds!),
                    ],
                ],
              ),
              const SizedBox(height: 16),
              Text(
                '排队中 · ${s.queuedTotal}',
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 6),
              _table(
                key: const Key('consumptionQueuedList'),
                headers: const ['优先级', '数据集', '对象', '区间', '等待'],
                empty: '队列为空',
                rows: [
                  for (final it in s.queued)
                    [
                      _pri(it.priority),
                      _datasetLabel(it.dataset),
                      it.symbol,
                      _range(it),
                      '排队',
                    ],
                ],
              ),
              if (s.queuedHidden > 0)
                Padding(
                  padding: const EdgeInsets.only(top: 8, bottom: 8),
                  child: Text(
                    '还有 ${s.queuedHidden} 条在队里',
                    style: const TextStyle(color: AppColors.textSecondary, fontSize: 12),
                  ),
                ),
            ],
          ),
        ),
      ],
    );
  }

  // ---- 线框 3:最近完成 ----

  Widget _recentScreen(ConsumptionState s) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _subHeader('最近完成', onBack: widget.store.goOverview),
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
          child: Row(
            children: [
              _filterChip('全部', !s.onlyFailed, () => widget.store.setOnlyFailed(false)),
              const SizedBox(width: 8),
              _filterChip('仅失败', s.onlyFailed, () => widget.store.setOnlyFailed(true)),
            ],
          ),
        ),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            children: [
              _table(
                key: const Key('consumptionRecentList'),
                headers: const ['工作源', '优先级', '数据集', '对象', '区间', '耗时', '完成于'],
                empty: '暂无刚完成的任务',
                rows: [
                  for (final it in s.recentItems)
                    [
                      it.source ?? '—',
                      _pri(it.priority),
                      _datasetLabel(it.dataset),
                      it.symbol,
                      _range(it),
                      it.elapsedSeconds == null ? '—' : _sec(it.elapsedSeconds!),
                      it.at == null ? '—' : _hm(it.at!),
                    ],
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }

  // ---- 线框 4:单源 ----

  Widget _sourceScreen(ConsumptionState s) {
    final name = s.sourceName ?? '';
    final c = s.workers[name];
    final status = c == null
        ? ''
        : switch (c.state) {
            'cooling' => '冷却中',
            'unavailable' => '不可用',
            _ => '正常 · 今日 ${c.requestsToday} 次'
                '${c.budgetRemaining == null ? '' : ' · 预算约 ${c.budgetRemaining}/天'}',
          };
    final cur = s.sourceCurrent;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _subHeader('工作源 · $name', onBack: widget.store.goOverview, subtitle: status),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 12),
            children: [
              if (cur != null) ...[
                const Text('当前', style: TextStyle(fontWeight: FontWeight.w600)),
                const SizedBox(height: 6),
                _table(
                  key: const Key('consumptionSourceCurrent'),
                  headers: const ['优先级', '数据集', '对象', '区间', '状态', '耗时'],
                  empty: '',
                  rows: [
                    [
                      _pri(cur.priority),
                      _datasetLabel(cur.dataset),
                      cur.symbol,
                      _range(cur),
                      '进行中',
                      cur.elapsedSeconds == null ? '—' : _sec(cur.elapsedSeconds!),
                    ],
                  ],
                ),
                const SizedBox(height: 16),
              ],
              const Text('最近执行', style: TextStyle(fontWeight: FontWeight.w600)),
              const SizedBox(height: 6),
              _table(
                key: const Key('consumptionSourceRecent'),
                headers: const ['优先级', '数据集', '对象', '区间', '结果', '耗时', '完成于'],
                empty: '该源暂无近期执行记录',
                rows: [
                  for (final it in s.sourceRecent)
                    [
                      _pri(it.priority),
                      _datasetLabel(it.dataset),
                      it.symbol,
                      _range(it),
                      it.state == 'failed' || it.error != null ? '失败' : '完成',
                      it.elapsedSeconds == null ? '—' : _sec(it.elapsedSeconds!),
                      it.at == null ? '—' : _hm(it.at!),
                    ],
                ],
              ),
            ],
          ),
        ),
      ],
    );
  }

  // ---- 共用控件 ----

  Widget _subHeader(String title, {required VoidCallback onBack, String? subtitle}) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 2, 12, 8),
      child: Row(
        children: [
          TextButton(
            key: const Key('monitorBack'),
            onPressed: onBack,
            child: const Text('‹ 下载监视'),
          ),
          const SizedBox(width: 4),
          Text(title, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15)),
          if (subtitle != null && subtitle.isNotEmpty) ...[
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                subtitle,
                style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _filterChip(String label, bool on, VoidCallback onTap) {
    return TextButton(
      onPressed: onTap,
      style: TextButton.styleFrom(
        foregroundColor: on ? AppColors.accent : AppColors.textSecondary,
        textStyle: TextStyle(fontWeight: on ? FontWeight.w700 : FontWeight.w400),
      ),
      child: Text(label),
    );
  }

  Widget _table({
    required Key key,
    required List<String> headers,
    required String empty,
    required List<List<String>> rows,
  }) {
    const headStyle = TextStyle(
      fontSize: 11,
      color: AppColors.textSecondary,
      fontWeight: FontWeight.w600,
    );
    const cellStyle = TextStyle(fontSize: 12);
    return Container(
      key: key,
      decoration: BoxDecoration(
        color: AppColors.panel,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Row(
              children: [
                for (var i = 0; i < headers.length; i++)
                  Expanded(
                    flex: i >= 3 ? 2 : 1,
                    child: Text(headers[i], style: headStyle),
                  ),
              ],
            ),
          ),
          const Divider(height: 1),
          if (rows.isEmpty)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Text(
                empty,
                key: const Key('consumptionActivityEmpty'),
                style: const TextStyle(color: AppColors.textSecondary, fontSize: 13),
              ),
            )
          else
            for (final row in rows) ...[
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                child: Row(
                  children: [
                    for (var i = 0; i < row.length; i++)
                      Expanded(
                        flex: i >= 3 ? 2 : 1,
                        child: Text(row[i], style: cellStyle, overflow: TextOverflow.ellipsis),
                      ),
                  ],
                ),
              ),
              const Divider(height: 1),
            ],
        ],
      ),
    );
  }

  String _updatedLabel(DateTime? at) {
    if (at == null) return '';
    final sec = DateTime.now().difference(at).inSeconds;
    if (sec < 1) return '刚刚更新';
    return '约 ${sec}s 前更新';
  }

  String _pri(String p) => p == 'user' ? '高优' : '低优';

  String _range(SyncActivityItem it) {
    if (it.start == null && it.end == null) return '—';
    return '${it.start ?? '?'}～${it.end ?? '?'}';
  }

  String _sec(double s) {
    if (s < 60) return '${s.toStringAsFixed(0)}s';
    return '${(s / 60).toStringAsFixed(1)}m';
  }

  String _hm(DateTime t) {
    final h = t.hour.toString().padLeft(2, '0');
    final m = t.minute.toString().padLeft(2, '0');
    return '$h:$m';
  }

  String _datasetLabel(String d) {
    return switch (d) {
      'daily' => '日K',
      'daily_status' => '日况',
      'minute_5' => '5分',
      'stock_list' => '证券',
      'trade_calendar' => '日历',
      'adj_factors' => '复权',
      _ => d,
    };
  }
}
