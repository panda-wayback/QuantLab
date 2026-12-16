import 'package:material_ui/material_ui.dart';

import '../api/api.dart';
import '../backfill/backfill_store.dart';
import '../backfill/consumption_store.dart';
import '../models.dart';
import '../theme.dart';
import 'consumption_page.dart';
import 'widgets.dart';

enum _DataHubTab { backfill, consumption }

/// 数据区:数据补全 + 任务消费两个 Tab。
class BackfillPage extends StatefulWidget {
  const BackfillPage({
    super.key,
    required this.store,
    this.consumption,
    this.api,
    this.onBack,
    this.onOpenStock,
    this.onOpenSettings,
  });

  final BackfillStore store;

  /// 由壳层长驻持有;为空时本页自建(测试用)。
  final ConsumptionStore? consumption;

  /// 任务消费页用;为空时从 [store.api] 取。
  final KlineApi? api;

  /// 兼容旧入口;壳导航下为 null,不显示「返回」。
  final VoidCallback? onBack;

  /// 点击股票列表某行:切到行情并打开该股票。
  final void Function(StockProgress s)? onOpenStock;

  /// 连不上后端时「去设置」。
  final VoidCallback? onOpenSettings;

  @override
  State<BackfillPage> createState() => _BackfillPageState();
}

class _BackfillPageState extends State<BackfillPage> {
  String? _hoverSymbol;
  StockDetail? _hoverDetail;
  _DataHubTab _hub = _DataHubTab.backfill;
  ConsumptionStore? _consumption;

  bool _ownsConsumption = false;

  @override
  void initState() {
    super.initState();
    widget.store.addListener(_onStore);
    widget.store.openPage();
    final injected = widget.consumption;
    if (injected != null) {
      _consumption = injected..addListener(_onStore)..open();
    } else {
      _ownsConsumption = true;
      _consumption = ConsumptionStore(widget.api ?? widget.store.api)
        ..addListener(_onStore)
        ..open();
    }
  }

  @override
  void dispose() {
    widget.store.removeListener(_onStore);
    widget.store.closePage();
    _consumption?.removeListener(_onStore);
    if (_ownsConsumption) {
      _consumption?.dispose();
    } else {
      _consumption?.close();
    }
    super.dispose();
  }

  void _onStore() {
    if (mounted) setState(() {});
  }

  /// 悬停股票行:取该股票各数据集的完成情况(短时间内的结果复用)。
  void _onHoverStock(StockProgress s) {
    if (_hoverSymbol == s.symbol) return;
    _hoverSymbol = s.symbol;
    _hoverDetail = null;
    setState(() {});
    widget.store.stockDetail(s.symbol).then((d) {
      if (!mounted || _hoverSymbol != s.symbol) return;
      setState(() => _hoverDetail = d);
    });
  }

  /// 悬停提示里的文本:各数据集的状态。
  String _detailText(StockProgress s) {
    final d = _hoverDetail;
    if (d == null) return '${s.name} ${s.symbol}\n读取各数据集进度…';
    final lines = <String>['${d.name} ${d.symbol}'];
    for (final u in d.units) {
      lines.add('${u.dataset}: ${_unitState(u.state)}');
    }
    return lines.join('\n');
  }

  String _unitState(String state) {
    switch (state) {
      case 'done':
        return '✓ 完成';
      case 'running':
        return '⏳ 进行中';
      case 'pending':
        return '排队';
      case 'failed':
        return '✕ 失败';
      case 'gave_up':
        return '已放弃';
      default:
        return state;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Column(
          children: [
            _header(),
            Expanded(child: _body(widget.store.state)),
          ],
        ),
      ),
    );
  }

  Widget _header() {
    Widget hubTab(_DataHubTab t, String label, Key key) {
      final on = _hub == t;
      return TextButton(
        key: key,
        onPressed: () {
          if (_hub == t) return;
          setState(() => _hub = t);
          if (t == _DataHubTab.backfill) {
            widget.store.openPage();
          } else {
            widget.store.closePage();
          }
        },
        child: Text(
          label,
          style: TextStyle(
            fontSize: 17,
            fontWeight: on ? FontWeight.w700 : FontWeight.w400,
            color: on ? AppColors.text : AppColors.textSecondary,
          ),
        ),
      );
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(10, 8, 10, 4),
      child: Row(
        children: [
          if (widget.onBack != null) ...[
            TextButton.icon(
              key: const Key('backToKline'),
              onPressed: widget.onBack,
              icon: const Icon(Icons.arrow_back, size: 18),
              label: const Text('返回 K 线'),
            ),
            const SizedBox(width: 8),
          ],
          hubTab(_DataHubTab.backfill, '数据补全', const Key('hubTabBackfill')),
          hubTab(_DataHubTab.consumption, '下载监视', const Key('hubTabConsumption')),
        ],
      ),
    );
  }

  Widget _body(BackfillState s) {
    if (_hub == _DataHubTab.consumption) {
      final cs = _consumption;
      if (cs == null) return const SizedBox.shrink();
      return ConsumptionPanel(store: cs, onOpenSettings: widget.onOpenSettings);
    }
    // 连不上后端或补全未启用:整页提示
    if (s.status == null && s.datasets.isEmpty && s.error != null) {
      if (_notEnabled(s)) {
        return _stateMessage(
          icon: Icons.info_outline,
          text: Text(s.error!, key: const Key('backfillNotEnabled')),
        );
      }
      return _stateMessage(
        icon: Icons.cloud_off_outlined,
        text: Text('连不上后端', key: const Key('backfillDisconnected')),
        detail: s.error,
        actions: [
          FilledButton(onPressed: _retry, child: const Text('重试')),
          if (s.disconnected) ...[
            const SizedBox(width: 10),
            TextButton(
              onPressed: widget.onOpenSettings,
              child: const Text('去设置'),
            ),
          ],
        ],
      );
    }
    return Column(
      children: [
        _overall(s),
        const SizedBox(height: 10),
        Expanded(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SizedBox(width: 300, child: _datasets(s)),
              const SizedBox(width: 10),
              Expanded(child: _rightPane(s)),
            ],
          ),
        ),
      ],
    );
  }

  bool _notEnabled(BackfillState s) =>
      s.error == '后台补全未启用' ||
      (s.status == null && s.disconnected == false);

  void _retry() => widget.store.openPage();

  // ---- 整体进度 ----

  Widget _overall(BackfillState s) {
    final st = s.status;
    final total = st?.total ?? 0;
    final done = st?.done ?? 0;
    final failed = st?.failed ?? 0;
    final pct = total > 0 ? (done / total).clamp(0.0, 1.0) : 0.0;
    return Panel(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Text(
                '整体进度',
                style: TextStyle(fontSize: 14, color: AppColors.textSecondary),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: LinearProgressIndicator(
                    value: total == 0 ? null : pct,
                    minHeight: 10,
                    backgroundColor: AppColors.panelRaised,
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Text(
                '${(pct * 100).round()}%',
                style: numberStyle(size: 15, weight: FontWeight.w600),
              ),
              const SizedBox(width: 8),
              Text(
                total > 0 ? '($done / $total)' : '',
                key: const Key('overallCounts'),
                style: const TextStyle(
                  fontSize: 12,
                  color: AppColors.textSecondary,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Text(
                '状态:${_statusLabel(st)}',
                key: const Key('overallState'),
                style: const TextStyle(fontSize: 13),
              ),
              if (st != null && st.etaSeconds != null) ...[
                const SizedBox(width: 16),
                Text(
                  '预计还需 ${_eta(st.etaSeconds!)}',
                  style: const TextStyle(
                    fontSize: 13,
                    color: AppColors.textSecondary,
                  ),
                ),
              ],
              if (failed > 0) ...[
                const SizedBox(width: 16),
                Text(
                  '失败 $failed 个',
                  style: const TextStyle(fontSize: 13, color: AppColors.up),
                ),
              ],
              const Spacer(),
              _pauseResumeButton(st),
              const SizedBox(width: 8),
              _retryAllButton(failed > 0),
            ],
          ),
        ],
      ),
    );
  }

  String _statusLabel(BackfillStatus? st) {
    if (st == null) return '尚未开始';
    switch (st.state) {
      case 'running':
        return '补全中';
      case 'paused':
        return '已暂停';
      case 'cooling':
        final t = st.retryAt;
        if (t == null) return '冷却中(数据源被拒,稍后自动继续)';
        final secs = t.difference(DateTime.now()).inSeconds;
        return '冷却中(数据源被拒,约 ${_eta(secs)} 后自动继续)';
      case 'done':
        return '已补完(每日增量更新中)';
      case 'idle':
        return '尚未开始';
      default:
        return st.state;
    }
  }

  String _eta(int seconds) {
    if (seconds <= 0) return '计算中';
    final h = seconds ~/ 3600;
    final m = (seconds % 3600) ~/ 60;
    if (h > 0) return '约 $h 小时${m > 0 ? ' $m 分' : ''}';
    if (m > 0) return '约 $m 分钟';
    return '约 $seconds 秒';
  }

  Widget _pauseResumeButton(BackfillStatus? st) {
    if (st == null) return const SizedBox.shrink();
    final paused = st.state == 'paused';
    return FilledButton.tonalIcon(
      key: const Key('pauseResume'),
      onPressed: paused ? widget.store.resume : widget.store.pause,
      icon: Icon(paused ? Icons.play_arrow : Icons.pause, size: 16),
      label: Text(paused ? '继续' : '暂停'),
    );
  }

  Widget _retryAllButton(bool enabled) {
    return FilledButton.tonalIcon(
      key: const Key('retryAll'),
      onPressed: enabled ? widget.store.retryAll : null,
      icon: const Icon(Icons.refresh, size: 16),
      label: const Text('重试失败项'),
    );
  }

  // ---- 各数据集 ----

  Widget _datasets(BackfillState s) {
    final list = s.datasets;
    return Panel(
      padding: const EdgeInsets.all(12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            '各数据集',
            style: TextStyle(fontSize: 13, color: AppColors.textSecondary),
          ),
          const SizedBox(height: 8),
          if (list.isEmpty)
            const Expanded(
              child: Center(
                child: Text(
                  '暂无数据',
                  style: TextStyle(color: AppColors.textSecondary),
                ),
              ),
            )
          else
            Expanded(
              child: ListView(
                children: [for (final d in list) _datasetItem(d)],
              ),
            ),
        ],
      ),
    );
  }

  Widget _datasetItem(DatasetProgress d) {
    final complete = d.total > 0 && d.done >= d.total;
    final done = complete ? 1.0 : (d.total == 0 ? 0.0 : (d.done / d.total).clamp(0.0, 1.0));
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        children: [
          SizedBox(
            width: 110,
            child: Text(
              d.label,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 13),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: d.total == 0 ? null : done,
                minHeight: 6,
                backgroundColor: AppColors.panelRaised,
              ),
            ),
          ),
          const SizedBox(width: 8),
          Text(
            complete ? '✓' : '${(done * 100).round()}%',
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: complete ? AppColors.down : AppColors.text,
            ),
          ),
          const SizedBox(width: 4),
          Text(
            '${d.done}/${d.total}',
            style: numberStyle(size: 11, color: AppColors.textSecondary),
          ),
        ],
      ),
    );
  }

  // ---- 右侧标签页 ----

  Widget _rightPane(BackfillState s) {
    return Panel(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _tabs(s),
          const SizedBox(height: 8),
          Expanded(
            child: s.tab == BackfillTab.stocks
                ? _stocksPane(s)
                : _failuresPane(s),
          ),
        ],
      ),
    );
  }

  Widget _tabs(BackfillState s) {
    final failCount = s.failures?.total;
    return Row(
      children: [
        _tabButton(
          key: const Key('tabStocks'),
          label: '股票列表',
          selected: s.tab == BackfillTab.stocks,
          onTap: () => widget.store.setTab(BackfillTab.stocks),
        ),
        const SizedBox(width: 4),
        _tabButton(
          key: const Key('tabFailures'),
          label: failCount != null && failCount > 0
              ? '失败项($failCount)'
              : '失败项',
          selected: s.tab == BackfillTab.failures,
          onTap: () => widget.store.setTab(BackfillTab.failures),
        ),
      ],
    );
  }

  Widget _tabButton({
    required Key key,
    required String label,
    required bool selected,
    required VoidCallback onTap,
  }) {
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: GestureDetector(
        key: key,
        onTap: onTap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 120),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
          decoration: BoxDecoration(
            color: selected ? AppColors.accent : Colors.transparent,
            borderRadius: BorderRadius.circular(7),
          ),
          child: Text(
            label,
            style: TextStyle(
              fontSize: 13,
              color: selected ? Colors.white : AppColors.textSecondary,
              fontWeight: selected ? FontWeight.w600 : FontWeight.w400,
            ),
          ),
        ),
      ),
    );
  }

  // ---- 股票列表 ----

  Widget _stocksPane(BackfillState s) {
    final page = s.stocks;
    if (s.loading && page == null) {
      return const Center(
        child: SizedBox(
          width: 24,
          height: 24,
          child: CircularProgressIndicator(strokeWidth: 2),
        ),
      );
    }
    if (page == null) {
      return const Center(
        child: Text(
          '暂无数据',
          style: TextStyle(color: AppColors.textSecondary),
        ),
      );
    }
    final total = page.total;
    final perPage = 50;
    final pages = total == 0 ? 1 : (total + perPage - 1) ~/ perPage;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _stockFilters(),
        const SizedBox(height: 6),
        Expanded(child: _stockTable(page)),
        if (total > perPage) _stockPager(pages),
      ],
    );
  }

  Widget _stockPager(int pages) {
    final page = widget.store.page;
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Row(
        children: [
          Text(
            '共 ${widget.store.state.stocks?.total ?? 0} 只',
            style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
          ),
          const Spacer(),
          Text(
            '第 ${page + 1} / $pages 页',
            style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
          ),
          IconButton(
            key: const Key('prevPage'),
            tooltip: '上一页',
            onPressed: page > 0 ? () => widget.store.setPage(page - 1) : null,
            icon: const Icon(Icons.chevron_left, size: 18),
          ),
          IconButton(
            key: const Key('nextPage'),
            tooltip: '下一页',
            onPressed: page + 1 < pages
                ? () => widget.store.setPage(page + 1)
                : null,
            icon: const Icon(Icons.chevron_right, size: 18),
          ),
        ],
      ),
    );
  }

  Widget _stockFilters() {
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        SizedBox(
          width: 180,
          child: TextField(
            key: const Key('stockKeyword'),
            style: const TextStyle(fontSize: 13),
            decoration: const InputDecoration(
              hintText: '代码或名称',
              prefixIcon: Icon(Icons.search, size: 16),
            ),
            onChanged: (v) => widget.store.setStockFilter(keyword: v),
          ),
        ),
        _filterDropdown<String>(
          key: const Key('stockStatusFilter'),
          value: widget.store.status,
          hint: '状态',
          values: const ['done', 'running', 'queued', 'failed'],
          labels: const {
            'done': '已补完',
            'running': '补全中',
            'queued': '排队',
            'failed': '失败',
          },
          onChanged: (v) => widget.store.setStockFilter(status: v),
        ),
        _filterDropdown<String>(
          key: const Key('stockBoardFilter'),
          value: widget.store.board,
          hint: '板块',
          values: const ['主板', '创业板', '科创板', '北交所'],
          labels: const {
            '主板': '主板',
            '创业板': '创业板',
            '科创板': '科创板',
            '北交所': '北交所',
          },
          onChanged: (v) => widget.store.setStockFilter(board: v),
        ),
      ],
    );
  }

  Widget _filterDropdown<T>({
    required Key key,
    required T? value,
    required String hint,
    required List<T> values,
    required Map<T, String> labels,
    required ValueChanged<T?> onChanged,
  }) {
    return DropdownButtonHideUnderline(
      child: DropdownButton<T?>(
        key: key,
        value: value,
        hint: Text(hint, style: const TextStyle(fontSize: 13)),
        style: const TextStyle(fontSize: 13, color: AppColors.text),
        items: [
          DropdownMenuItem<T?>(value: null, child: Text(hint)),
          for (final v in values)
            DropdownMenuItem<T?>(value: v, child: Text(labels[v]!)),
        ],
        onChanged: (v) => onChanged(v),
      ),
    );
  }

  Widget _stockTable(StockPage page) {
    if (page.items.isEmpty) {
      return const Center(
        child: Text(
          '无匹配股票',
          key: Key('noStocks'),
          style: TextStyle(color: AppColors.textSecondary),
        ),
      );
    }
    return _hoverTable(
      columns: const [
        (label: '代码', width: 100),
        (label: '名称', width: 130),
        (label: '板块', width: 70),
        (label: '状态', width: 90),
        (label: '日K', width: 90),
      ],
      rows: page.items,
      cellOf: (s, i) {
        switch (i) {
          case 0:
            return _cell(s.symbol);
          case 1:
            return _cell(s.name);
          case 2:
            return _cell(s.board);
          case 3:
            return _statusCell(s.status);
          default:
            return _dailyCell(s);
        }
      },
      keyOf: (s) => s.symbol,
      onRowTap: (s) => widget.onOpenStock?.call(s),
      tooltipOf: (s) => _hoverSymbol == s.symbol ? _detailText(s) : null,
      onHover: (s) => _onHoverStock(s),
    );
  }

  Widget _cell(String text, {Color color = AppColors.text}) => Text(
    text,
    overflow: TextOverflow.ellipsis,
    style: TextStyle(fontSize: 13, color: color),
  );

  Widget _statusCell(String status) {
    switch (status) {
      case 'done':
        return _cell('✓ 已补完', color: AppColors.down);
      case 'running':
        return _cell('⏳ 补全中', color: AppColors.accent);
      case 'queued':
        return _cell('⏳ 排队', color: AppColors.textSecondary);
      case 'failed':
        return _cell('✕ 失败', color: AppColors.up);
      default:
        return _cell(status);
    }
  }

  Widget _dailyCell(StockProgress s) {
    final p = s.dailyProgress;
    if (p == null) return _cell('-');
    if (s.status == 'done') return _cell('✓', color: AppColors.down);
    return _cell('${(p * 100).round()}%');
  }

  // ---- 失败项 ----

  Widget _failuresPane(BackfillState s) {
    final page = s.failures;
    if (s.loading && page == null) {
      return const Center(
        child: SizedBox(
          width: 24,
          height: 24,
          child: CircularProgressIndicator(strokeWidth: 2),
        ),
      );
    }
    if (page == null) {
      return const Center(
        child: Text(
          '暂无数据',
          style: TextStyle(color: AppColors.textSecondary),
        ),
      );
    }
    if (page.items.isEmpty) {
      return const Center(
        child: Text(
          '没有失败项',
          key: Key('noFailures'),
          style: TextStyle(color: AppColors.textSecondary),
        ),
      );
    }
    final total = page.total;
    final perPage = 50;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          child: _hoverTable(
            columns: const [
              (label: '数据集', width: 110),
              (label: '股票/范围', width: 130),
              (label: '原因', width: 260),
              (label: '次数', width: 50),
              (label: '', width: 60),
            ],
            rows: page.items,
            cellOf: (u, i) {
              switch (i) {
                case 0:
                  return _cell(u.dataset);
                case 1:
                  return _cell(u.key ?? '-');
                case 2:
                  return _cell(u.error ?? '', color: AppColors.textSecondary);
                case 3:
                  return _cell(u.state == 'gave_up' ? '${u.attempts}(放弃)' : '${u.attempts}');
                default:
                  return TextButton(
                    key: Key('retry_${u.dataset}_${u.key ?? ''}'),
                    onPressed: (u.key == null)
                        ? null
                        : () => widget.store.retryOne(u.dataset, u.key!),
                    child: const Text('重试'),
                  );
              }
            },
            keyOf: (u) => '${u.dataset}:${u.key}',
          ),
        ),
        if (total > perPage)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Row(
              children: [
                Text(
                  '共 $total 条',
                  style: const TextStyle(
                    fontSize: 12,
                    color: AppColors.textSecondary,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }

  // ---- 悬停表格(股票列表/失败项共用) ----

  Widget _hoverTable<T>({
    required List<({String label, double width})> columns,
    required List<T> rows,
    required Widget Function(T, int) cellOf,
    required String Function(T) keyOf,
    void Function(T)? onRowTap,
    String? Function(T)? tooltipOf,
    void Function(T)? onHover,
  }) {
    return Column(
      children: [
        Row(
          children: [
            for (final c in columns)
              SizedBox(
                width: c.width,
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Text(
                    c.label,
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ),
              ),
          ],
        ),
        Expanded(
          child: ListView.builder(
            itemCount: rows.length,
            itemBuilder: (context, i) {
              final item = rows[i];
              return _hoverRow(
                keyOf: keyOf(item),
                onTap: onRowTap == null ? null : () => onRowTap(item),
                tooltip: tooltipOf == null ? null : tooltipOf(item),
                onHover: onHover == null ? null : () => onHover(item),
                child: Row(
                  children: [
                    for (var c = 0; c < columns.length; c++)
                      SizedBox(
                        width: columns[c].width,
                        child: Padding(
                          padding: const EdgeInsets.symmetric(vertical: 3),
                          child: cellOf(item, c),
                        ),
                      ),
                  ],
                ),
              );
            },
          ),
        ),
      ],
    );
  }

  Widget _hoverRow({
    required String keyOf,
    required VoidCallback? onTap,
    required Widget child,
    String? tooltip,
    void Function()? onHover,
  }) {
    final row = MouseRegion(
      cursor: onTap == null ? MouseCursor.defer : SystemMouseCursors.click,
      onEnter: onHover == null ? null : (_) => onHover(),
      child: GestureDetector(
        key: Key('row_$keyOf'),
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: child,
      ),
    );
    if (tooltip == null) return row;
    return Tooltip(message: tooltip, child: row);
  }

  // ---- 整页提示 ----

  Widget _stateMessage({
    required IconData icon,
    required Widget text,
    String? detail,
    List<Widget> actions = const [],
  }) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 40, color: AppColors.textSecondary),
          const SizedBox(height: 12),
          text,
          if (detail != null && detail.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              detail,
              style: const TextStyle(
                fontSize: 13,
                color: AppColors.textSecondary,
              ),
            ),
          ],
          if (actions.isNotEmpty) ...[
            const SizedBox(height: 16),
            Row(mainAxisSize: MainAxisSize.min, children: actions),
          ],
        ],
      ),
    );
  }
}
