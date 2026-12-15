import 'dart:async';

import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../api/api.dart';
import '../backfill/backfill_store.dart';
import '../chart/chart_math.dart';
import '../chart/kline_chart.dart';
import '../models.dart';
import '../store/bar_store.dart';
import '../theme.dart';
import 'backfill_page.dart';
import 'search_box.dart';
import 'storage.dart';
import 'widgets.dart';

const defaultSymbol = '600000';

class KlineApp extends StatelessWidget {
  const KlineApp({
    super.key,
    required this.prefs,
    this.client,
    this.now,
    this.extendGap = const Duration(seconds: 2),
    this.extendFast = const Duration(milliseconds: 500),
    this.pollInterval = const Duration(milliseconds: 500),
  });

  /// 补充数据两次请求之间至少间隔多久(仅当上一次补充耗时不小于 [extendFast] 时);测试可设为零。
  final Duration extendGap;

  /// 补充耗时小于它视为命中本地数据,不需要间隔。
  final Duration extendFast;

  /// 查询后台下载进度的间隔。
  final Duration pollInterval;

  /// 本机保存:API 地址、最近查看。
  final SharedPreferences prefs;

  /// 测试注入;为空时使用真实网络。
  final http.Client? client;

  /// 测试注入;为空时使用系统当前时间。
  final DateTime Function()? now;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'QuantLab K 线',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(),
      home: KlinePage(
        prefs: AppPrefs(prefs),
        client: client,
        now: now,
        extendGap: extendGap,
        extendFast: extendFast,
        pollInterval: pollInterval,
      ),
    );
  }
}

class KlinePage extends StatefulWidget {
  const KlinePage({
    super.key,
    required this.prefs,
    this.client,
    this.now,
    this.extendGap = const Duration(seconds: 2),
    this.extendFast = const Duration(milliseconds: 500),
    this.pollInterval = const Duration(milliseconds: 500),
  });

  final Duration extendGap;
  final Duration extendFast;
  final Duration pollInterval;
  final AppPrefs prefs;
  final http.Client? client;
  final DateTime Function()? now;

  @override
  State<KlinePage> createState() => _KlinePageState();
}

class _KlinePageState extends State<KlinePage> {
  late final http.Client _client = widget.client ?? http.Client();
  late String _baseUrl = widget.prefs.apiBaseUrl;
  late List<Stock> _recent = widget.prefs.recent;
  late final BarStore _store = BarStore(
    api: KlineApi(_baseUrl, _client),
    now: widget.now,
    extendGap: widget.extendGap,
    extendFast: widget.extendFast,
    pollInterval: widget.pollInterval,
    onStockLoaded: _onStockLoaded,
  );
  late final BackfillStore _backfill = BackfillStore(
    KlineApi(_baseUrl, _client),
  );

  bool _sidebarOpen = true;
  bool _keepRecentOrder = false; // 从右侧栏点击切换时,不调整列表顺序
  int? _hover;
  int _seenGeneration = -1;
  ViewJump? _jump; // 转给图表的跳转请求(由 store 的请求转换而来)
  JumpRequest? _seenJump;
  ({DateTime time, int count})? _viewCenter; // 图当前窗口正中的时间与根数(只记录)
  DateTime? _selected; // 点选的时间,切换周期时作为中心

  @override
  void initState() {
    super.initState();
    _store.addListener(_onStore);
    _backfill.addListener(_onBackfill);
    _backfill.start();
    _store.load();
  }

  @override
  void dispose() {
    _store.removeListener(_onStore);
    _backfill.removeListener(_onBackfill);
    _backfill.stop();
    _store.dispose();
    if (widget.client == null) _client.close();
    super.dispose();
  }

  void _onBackfill() {
    if (mounted) setState(() {});
  }

  /// 打开数据补全页;返回时保持原来的股票与窗口。
  void _openBackfill() {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => BackfillPage(
          store: _backfill,
          onBack: () => Navigator.of(context).pop(),
          onOpenStock: (s) {
            Navigator.of(context).pop();
            _open(s.symbol);
          },
          onOpenSettings: _openSettings,
        ),
      ),
    );
  }

  void _onStockLoaded(Stock s) {
    if (_keepRecentOrder && _recent.any((r) => r.symbol == s.symbol)) {
      _keepRecentOrder = false;
      return;
    }
    _keepRecentOrder = false;
    _recent = pushRecent(_recent, s);
    widget.prefs.setRecent(_recent);
  }

  /// store 变化时同步界面自己持有的状态:换了数据则清掉悬停与选中,有新的跳转请求则转给图表。
  void _onStore() {
    if (!mounted) return;
    setState(() {
      if (_store.generation != _seenGeneration ||
          _store.status == LoadStatus.loading) {
        _hover = null;
      }
      if (_store.status == LoadStatus.loading) _selected = null;
      _seenGeneration = _store.generation;
      final j = _store.jump;
      if (!identical(j, _seenJump)) {
        _seenJump = j;
        _jump = j == null ? null : ViewJump(j.time, centerCount: j.centerCount);
        _hover = null;
      }
    });
  }

  void _open(String code, {bool keepRecentOrder = false}) {
    _store.query = code;
    _keepRecentOrder = keepRecentOrder;
    _store.load();
  }

  Future<void> _openJump() async {
    final year = await showDialog<int>(
      context: context,
      builder: (_) => _YearDialog(years: _store.years()),
    );
    if (year == null || !mounted) return;
    _store.jumpToYear(year);
  }

  Future<void> _openSettings() async {
    final saved = await showDialog<String>(
      context: context,
      builder: (_) => _SettingsDialog(initial: _baseUrl),
    );
    if (saved == null || !mounted) return;
    await widget.prefs.setApiBaseUrl(saved);
    setState(() => _baseUrl = normalizeBaseUrl(saved));
    _store.api = KlineApi(_baseUrl, _client);
    _store.load();
  }

  // ---- 界面 ----

  bool get _hasChart =>
      _store.status == LoadStatus.ok && _store.bars.isNotEmpty;

  Widget _toolbar() {
    return SizedBox(width: double.infinity, child: _toolbarPanel());
  }

  Widget _toolbarPanel() {
    return Panel(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      child: Wrap(
        spacing: 16,
        runSpacing: 10,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          SizedBox(
            width: 340,
            child: SearchBox(
              search: _store.searchStocks,
              label: _store.stock == null
                  ? ''
                  : '${_store.stock!.name} ${_store.stock!.symbol}',
              onSelected: (s) => _open(s.symbol),
              onSubmitCode: _open,
            ),
          ),
          Segmented<Period>(
            values: Period.values,
            selected: _store.period,
            labelOf: (p) => p.label,
            onChanged: (p) {
              if (p == _store.period) return;
              // 有点选的时间以它为中心,没有就用当前窗口正中的时间
              final view = _selected != null && _viewCenter != null
                  ? (time: _selected!, count: _viewCenter!.count)
                  : _viewCenter;
              final keep = _hasChart;
              _store.period = p;
              // 换周期时以当前窗口正中的时间为中心,不回到最右端
              _store.load(
                center: keep && view != null
                    ? (
                        time: p.isMinute
                            ? view.time
                            : DateTime(
                                view.time.year,
                                view.time.month,
                                view.time.day,
                              ),
                        count: view.count,
                      )
                    : null,
              );
            },
          ),
          Segmented<Adjust>(
            values: Adjust.values,
            selected: _store.adjust,
            labelOf: (a) => a.label,
            onChanged: (a) {
              if (a == _store.adjust) return;
              _store.adjust = a;
              _store.load(keepView: _hasChart);
            },
          ),
          TextButton.icon(
            key: const Key('jumpButton'),
            onPressed: _hasChart ? _openJump : null,
            icon: const Icon(Icons.event_outlined, size: 18),
            label: const Text('跳转'),
          ),
          _backfillButton(),
          IconButton(
            key: const Key('settingsButton'),
            tooltip: '设置',
            onPressed: _openSettings,
            icon: const Icon(
              Icons.settings_outlined,
              color: AppColors.textSecondary,
            ),
          ),
        ],
      ),
    );
  }

  /// 工具栏「数据」入口,右侧带补全状态徽标。
  Widget _backfillButton() {
    final st = _backfill.state.status;
    final String badge;
    final bool active;
    if (_backfill.state.disconnected) {
      badge = '✕';
      active = false;
    } else if (st == null) {
      badge = '';
      active = false;
    } else if (st.failed > 0) {
      badge = '⚠';
      active = true;
    } else if (st.state == 'paused') {
      badge = '⏸';
      active = true;
    } else if (st.state == 'done') {
      badge = '✓';
      active = true;
    } else {
      badge = st.total > 0 ? '${(st.done / st.total * 100).round()}%' : '';
      active = st.total > 0;
    }
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: GestureDetector(
        key: const Key('backfillButton'),
        onTap: _openBackfill,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
          decoration: BoxDecoration(
            color: AppColors.panelRaised,
            borderRadius: BorderRadius.circular(8),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.inventory_2_outlined, size: 17),
              const SizedBox(width: 6),
              const Text('数据', style: TextStyle(fontSize: 13)),
              if (active) ...[
                const SizedBox(width: 6),
                Text(
                  badge,
                  key: const Key('backfillBadge'),
                  style: numberStyle(size: 12, weight: FontWeight.w600),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  Widget _infoRow() {
    final stock = _store.stock;
    final bars = _store.bars;
    final shown = _hasChart
        ? (_hover != null && _hover! < bars.length ? _hover! : bars.length - 1)
        : null;
    final spans = <InlineSpan>[];
    if (shown != null) {
      final b = bars[shown];
      final pct = changePct(bars, shown);
      final color = pct == null || pct == 0
          ? AppColors.text
          : (pct > 0 ? AppColors.up : AppColors.down);
      TextSpan item(String label, String value, [Color? c]) => TextSpan(
        children: [
          if (label.isNotEmpty)
            TextSpan(
              text: '$label ',
              style: const TextStyle(color: AppColors.textSecondary),
            ),
          TextSpan(
            text: '$value    ',
            style: TextStyle(color: c ?? AppColors.text),
          ),
        ],
      );
      String p(double v) => v.toStringAsFixed(2);
      spans.addAll([
        item('', formatBarTime(b.time, minute: _store.period.isMinute)),
        item('开', p(b.open)),
        item('高', p(b.high)),
        item('低', p(b.low)),
        item('收', p(b.close)),
        item('涨跌幅', formatChange(pct), color),
        item('量', formatVolume(b.volume)),
      ]);
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 20,
        runSpacing: 4,
        children: [
          Text(
            stock == null ? '' : '${stock.name} ${stock.symbol}',
            key: const Key('title'),
            style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
          ),
          if (spans.isNotEmpty)
            Text.rich(
              TextSpan(children: spans, style: numberStyle(size: 13)),
              key: const Key('detail'),
            ),
        ],
      ),
    );
  }

  Widget _stateMessage({
    required IconData icon,
    required Widget text,
    List<Widget> actions = const [],
  }) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 40, color: AppColors.textSecondary),
          const SizedBox(height: 12),
          text,
          if (actions.isNotEmpty) ...[
            const SizedBox(height: 16),
            Row(mainAxisSize: MainAxisSize.min, children: actions),
          ],
        ],
      ),
    );
  }

  Widget _chartArea() {
    switch (_store.status) {
      case LoadStatus.loading:
        return const Center(
          child: SizedBox(
            width: 28,
            height: 28,
            child: CircularProgressIndicator(
              key: Key('loading'),
              strokeWidth: 2.5,
            ),
          ),
        );
      case LoadStatus.empty:
        return _stateMessage(
          icon: Icons.inbox_outlined,
          text: const Text(
            '暂无数据',
            key: Key('empty'),
            style: TextStyle(color: AppColors.textSecondary, fontSize: 15),
          ),
        );
      case LoadStatus.downloading:
        return _downloadingBody();
      case LoadStatus.error:
        return _stateMessage(
          icon: Icons.error_outline,
          text: Text(
            _store.error,
            key: const Key('error'),
            style: const TextStyle(color: AppColors.text, fontSize: 15),
          ),
          actions: [
            FilledButton(onPressed: _store.load, child: const Text('重试')),
            if (_store.errorIsConnection) ...[
              const SizedBox(width: 10),
              TextButton(onPressed: _openSettings, child: const Text('去设置')),
            ],
          ],
        );
      case LoadStatus.ok:
        return _chartBody();
    }
  }

  String _range(Download d) =>
      '${formatDate(d.start)} ~ ${d.end == null ? '最新' : formatDate(d.end!)}';

  String _progress(Download d) => d.task.total > 0
      ? '${_range(d)} (${d.task.done}/${d.task.total})'
      : _range(d);

  /// 本地还没有任何数据、正在下载:居中显示进度,可取消;失败可重试。
  Widget _downloadingBody() {
    final d = _store.downloadOf(DownloadKind.initial);
    final err = _store.initialDownloadError;
    if (d == null) {
      return _stateMessage(
        icon: Icons.cloud_off_outlined,
        text: Text(
          '下载失败:${err ?? '未知原因'}',
          key: const Key('downloadFailed'),
          style: const TextStyle(color: AppColors.text, fontSize: 15),
        ),
        actions: [
          FilledButton(
            onPressed: _store.retryInitialDownload,
            child: const Text('重试'),
          ),
        ],
      );
    }
    return _stateMessage(
      icon: Icons.cloud_download_outlined,
      text: Text(
        '正在下载 ${_progress(d)}',
        key: const Key('downloading'),
        style: const TextStyle(color: AppColors.textSecondary, fontSize: 15),
      ),
      actions: [
        TextButton(
          key: const Key('cancelDownload'),
          onPressed: _store.cancelDownloads,
          child: const Text('取消'),
        ),
      ],
    );
  }

  Widget _chartBody() {
    final older = _store.downloadOf(DownloadKind.older);
    final newer = _store.downloadOf(DownloadKind.newer);
    final initial = _store.downloadOf(DownloadKind.initial);
    return Stack(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(8, 4, 8, 8),
          child: KlineChart(
            bars: _store.bars,
            minute: _store.period.isMinute,
            hoverIndex: _hover,
            generation: _store.generation,
            jump: _jump,
            onWindow: (time, count) => _viewCenter = (time: time, count: count),
            selectedTime: _selected,
            onSelect: (t) => setState(() => _selected = t),
            canLoadOlder: _store.canLoadOlder,
            onNeedOlder: (urgent) => _store.extend(older: true, urgent: urgent),
            olderFailed: _store.olderFailed,
            pendingOlder: older != null,
            canLoadNewer: _store.canLoadNewer,
            onNeedNewer: (urgent) =>
                _store.extend(older: false, urgent: urgent),
            newerFailed: _store.newerFailed,
            pendingNewer: newer != null,
            onHover: (i) {
              if (i != _hover) setState(() => _hover = i);
            },
          ),
        ),
        if (_store.extendingOlder == true ||
            older != null ||
            _store.olderFailed)
          Positioned(
            left: 18,
            top: 10,
            child: _hint(
              const Key('olderHint'),
              loading: _store.extendingOlder == true || older != null,
              text: older != null ? '正在下载更早数据 ${_progress(older)}' : '加载更早数据…',
              failed: _store.olderError == null
                  ? '更早数据加载失败,继续向左拖动可重试'
                  : '更早数据下载失败:${_store.olderError},继续向左拖动可重试',
              onCancel: older == null ? null : _store.cancelDownloads,
            ),
          ),
        if (_store.extendingOlder == false ||
            newer != null ||
            _store.newerFailed)
          Positioned(
            right: 70,
            top: 10,
            child: _hint(
              const Key('newerHint'),
              loading: _store.extendingOlder == false || newer != null,
              text: newer != null ? '正在下载更新数据 ${_progress(newer)}' : '加载更新数据…',
              failed: _store.newerError == null
                  ? '更新数据加载失败,继续向右拖动可重试'
                  : '更新数据下载失败:${_store.newerError},继续向右拖动可重试',
              onCancel: newer == null ? null : _store.cancelDownloads,
            ),
          ),
        if (initial != null || _store.initialDownloadError != null)
          Positioned(
            right: 70,
            top: 44,
            child: _hint(
              const Key('downloadHint'),
              loading: initial != null,
              text: initial == null ? '' : '正在下载 ${_progress(initial)}',
              failed: '下载失败:${_store.initialDownloadError}',
              onCancel: initial == null ? null : _store.cancelDownloads,
              onRetry: initial == null ? _store.retryInitialDownload : null,
            ),
          ),
      ],
    );
  }

  Widget _hint(
    Key key, {
    required bool loading,
    required String text,
    required String failed,
    VoidCallback? onCancel,
    VoidCallback? onRetry,
  }) {
    return Container(
      key: key,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.panelRaised,
        borderRadius: BorderRadius.circular(6),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (loading) ...[
            const SizedBox(
              width: 12,
              height: 12,
              child: CircularProgressIndicator(strokeWidth: 1.8),
            ),
            const SizedBox(width: 8),
          ],
          Text(
            loading ? text : failed,
            style: const TextStyle(
              fontSize: 12,
              color: AppColors.textSecondary,
            ),
          ),
          if (onCancel != null) ...[
            const SizedBox(width: 8),
            GestureDetector(
              key: const Key('cancelDownload'),
              onTap: onCancel,
              child: const Text(
                '取消',
                style: TextStyle(fontSize: 12, color: AppColors.accent),
              ),
            ),
          ],
          if (onRetry != null) ...[
            const SizedBox(width: 8),
            GestureDetector(
              key: const Key('retryDownload'),
              onTap: onRetry,
              child: const Text(
                '重试',
                style: TextStyle(fontSize: 12, color: AppColors.accent),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _recentPanel() {
    if (!_sidebarOpen) {
      return Panel(
        child: SizedBox(
          width: 40,
          child: Align(
            alignment: Alignment.topCenter,
            child: IconButton(
              key: const Key('sidebarToggle'),
              tooltip: '展开最近查看',
              onPressed: () => setState(() => _sidebarOpen = true),
              icon: const Icon(
                Icons.chevron_left,
                color: AppColors.textSecondary,
              ),
            ),
          ),
        ),
      );
    }
    return Panel(
      child: SizedBox(
        width: 200,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 6, 4, 0),
              child: Row(
                children: [
                  const Expanded(
                    child: Text(
                      '最近查看',
                      style: TextStyle(
                        fontSize: 13,
                        color: AppColors.textSecondary,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const Key('sidebarToggle'),
                    tooltip: '收起',
                    onPressed: () => setState(() => _sidebarOpen = false),
                    icon: const Icon(
                      Icons.chevron_right,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ],
              ),
            ),
            Expanded(
              child: ListView(
                children: [for (final s in _recent) _recentItem(s)],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _recentItem(Stock s) {
    final active = _store.stock?.symbol == s.symbol;
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => _open(s.symbol, keepRecentOrder: true),
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 1),
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: active ? AppColors.accent.withValues(alpha: 0.16) : null,
            borderRadius: BorderRadius.circular(8),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.name,
                style: TextStyle(
                  fontSize: 14,
                  color: active ? AppColors.accent : AppColors.text,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                s.symbol,
                style: numberStyle(color: AppColors.textSecondary),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(10),
          child: Column(
            children: [
              _toolbar(),
              const SizedBox(height: 10),
              Expanded(
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Expanded(
                      child: Panel(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            _infoRow(),
                            Expanded(child: _chartArea()),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    _recentPanel(),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _YearDialog extends StatelessWidget {
  const _YearDialog({required this.years});

  final List<int> years;

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('跳转到年份'),
      content: SizedBox(
        width: 340,
        child: Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final y in years)
              ActionChip(
                key: Key('year-$y'),
                label: Text('$y'),
                onPressed: () => Navigator.of(context).pop(y),
              ),
          ],
        ),
      ),
    );
  }
}

class _SettingsDialog extends StatefulWidget {
  const _SettingsDialog({required this.initial});

  final String initial;

  @override
  State<_SettingsDialog> createState() => _SettingsDialogState();
}

class _SettingsDialogState extends State<_SettingsDialog> {
  late final TextEditingController _controller = TextEditingController(
    text: widget.initial,
  );
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _save() {
    final url = normalizeBaseUrl(_controller.text);
    if (url.isEmpty) {
      setState(() => _error = 'API 地址不能为空');
      return;
    }
    Navigator.of(context).pop(url);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('设置'),
      content: SizedBox(
        width: 380,
        child: TextField(
          key: const Key('settingsApiField'),
          controller: _controller,
          autofocus: true,
          decoration: InputDecoration(
            labelText: 'API 地址',
            hintText: defaultBaseUrl,
            errorText: _error,
          ),
          onSubmitted: (_) => _save(),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _save, child: const Text('保存')),
      ],
    );
  }
}
