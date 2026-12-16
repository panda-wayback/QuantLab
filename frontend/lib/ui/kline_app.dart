import 'dart:async';

import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../api/api.dart';
import '../backfill/backfill_store.dart';
import '../backfill/consumption_store.dart';
import '../chart/chart_math.dart';
import '../chart/chart_prefs.dart';
import '../chart/indicators.dart';
import '../chart/kline_chart.dart';
import '../models.dart';
import '../pool/pool_store.dart';
import '../store/bar_store.dart';
import '../theme.dart';
import 'backfill_page.dart';
import 'chart_settings.dart';
import 'pool_panel.dart';
import 'search_box.dart';
import 'storage.dart';
import 'widgets.dart';

const defaultSymbol = '600000';

enum AppSection { data, market, backtest, settings }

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
      title: 'QuantLab',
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
  late final ConsumptionStore _consumption = ConsumptionStore(
    KlineApi(_baseUrl, _client),
  );
  late final PoolStore _pool = PoolStore(widget.prefs.raw);
  late final ChartPrefs _chartPrefs = ChartPrefs(widget.prefs.raw);

  AppSection _section = AppSection.market;
  bool _keepRecentOrder = false; // 从列表点「最近」切换时不调整最近顺序
  int? _hover;
  int _seenGeneration = -1;
  ViewJump? _jump; // 转给图表的跳转请求(由 store 的请求转换而来)
  JumpRequest? _seenJump;
  ({DateTime time, int count})? _viewCenter; // 图当前窗口正中的时间与根数(只记录)
  DateTime? _selected; // 点选的时间,切换周期时作为中心
  late final TextEditingController _apiController =
      TextEditingController(text: _baseUrl);
  String? _settingsError;
  final List<Stock> _overlayStocks = [];
  final Map<String, List<Bar>> _overlayBars = {};

  List<Bar> get _chartBars =>
      mergeBars(_store.bars, _chartPrefs.selectedPeriod.mergeCount);

  @override
  void initState() {
    super.initState();
    _store.addListener(_onStore);
    _backfill.addListener(_onBackfill);
    _pool.addListener(_onPool);
    _store.period = _chartPrefs.selectedPeriod.fetchPeriod;
    _backfill.start();
    _store.load();
  }

  @override
  void dispose() {
    _store.removeListener(_onStore);
    _backfill.removeListener(_onBackfill);
    _pool.removeListener(_onPool);
    _backfill.stop();
    _consumption.dispose();
    _store.dispose();
    _apiController.dispose();
    if (widget.client == null) _client.close();
    super.dispose();
  }

  void _onPool() {
    if (mounted) setState(() {});
  }

  void _onBackfill() {
    if (mounted) setState(() {});
  }

  void _go(AppSection s) {
    if (_section == s) return;
    final leavingData = _section == AppSection.data && s != AppSection.data;
    setState(() => _section = s);
    if (s == AppSection.data) {
      _consumption.open();
    } else if (leavingData) {
      _consumption.close();
    }
    if (s == AppSection.settings) {
      _apiController.text = _baseUrl;
      _settingsError = null;
    }
  }

  void _onStockLoaded(Stock s) {
    _pool.recordRecent(s, keepOrder: _keepRecentOrder);
    _keepRecentOrder = false;
    _refreshOverlays();
  }

  Future<void> _setOverlays(List<Stock> stocks) async {
    final next = <Stock>[];
    for (final s in stocks) {
      if (s.symbol == _store.stock?.symbol) continue;
      if (next.any((x) => x.symbol == s.symbol)) continue;
      next.add(s);
      if (next.length >= 4) break;
    }
    setState(() {
      _overlayStocks
        ..clear()
        ..addAll(next);
    });
    await _refreshOverlays();
  }

  Future<void> _refreshOverlays() async {
    if (_overlayStocks.isEmpty) {
      if (_overlayBars.isNotEmpty) {
        setState(() => _overlayBars.clear());
      }
      return;
    }
    final bars = _store.bars;
    if (bars.isEmpty) return;
    final start = bars.first.time;
    final end = bars.last.time;
    final api = _store.api;
    final merge = _chartPrefs.selectedPeriod.mergeCount;
    final loaded = <String, List<Bar>>{};
    for (final s in _overlayStocks) {
      try {
        final page = await api.fetchBars(
          symbol: s.symbol,
          period: _store.period,
          adjust: _store.adjust,
          start: start,
          end: end,
          fetch: 'none',
        );
        loaded[s.symbol] = mergeBars(page.bars, merge);
      } catch (_) {
        loaded[s.symbol] = const [];
      }
    }
    if (!mounted) return;
    setState(() {
      _overlayBars
        ..clear()
        ..addAll(loaded);
    });
  }

  void _applyPeriodSpec(PeriodSpec spec, {bool reload = true}) {
    final prevFetch = _store.period;
    _chartPrefs.selectPeriod(spec.id);
    _store.period = spec.fetchPeriod;
    if (!reload) {
      setState(() {});
      return;
    }
    if (spec.fetchPeriod == prevFetch && mounted) {
      setState(() {});
      _refreshOverlays();
      return;
    }
    final view = _selected != null && _viewCenter != null
        ? (time: _selected!, count: _viewCenter!.count)
        : _viewCenter;
    final keep = _hasChart;
    final p = spec.fetchPeriod;
    _store.load(
      center: keep && view != null
          ? (
              time: p.isMinute
                  ? view.time
                  : DateTime(view.time.year, view.time.month, view.time.day),
              count: view.count,
            )
          : null,
    );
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

  void _openSettings() => _go(AppSection.settings);

  Future<void> _saveSettings() async {
    final url = normalizeBaseUrl(_apiController.text);
    if (url.isEmpty) {
      setState(() => _settingsError = 'API 地址不能为空');
      return;
    }
    await widget.prefs.setApiBaseUrl(url);
    final api = KlineApi(url, _client);
    setState(() {
      _baseUrl = url;
      _settingsError = null;
      _store.api = api;
      _backfill.api = api;
      _consumption.api = api;
    });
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
          ...[
            for (final p in _chartPrefs.visiblePeriods)
              ChoiceChip(
                key: Key('period-${p.id}'),
                label: Text(p.label),
                selected: p.id == _chartPrefs.selectedPeriodId,
                onSelected: (_) {
                  if (p.id == _chartPrefs.selectedPeriodId) return;
                  _applyPeriodSpec(p);
                },
              ),
            IconButton(
              key: const Key('periodSettings'),
              tooltip: '周期管理',
              onPressed: () => openPeriodManager(
                context,
                _chartPrefs,
                onChanged: () {
                  final selected = _chartPrefs.selectedPeriod;
                  _applyPeriodSpec(selected);
                },
              ),
              icon: const Icon(Icons.settings_outlined, size: 18),
            ),
          ],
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
          TextButton.icon(
            key: const Key('overlayButton'),
            onPressed: _hasChart ? _openOverlayPicker : null,
            icon: const Icon(Icons.stacked_line_chart, size: 18),
            label: Text(
              _overlayStocks.isEmpty ? '叠加' : '叠加(${_overlayStocks.length})',
            ),
          ),
          TextButton.icon(
            key: const Key('indicatorButton'),
            onPressed: () => openIndicatorManager(
              context,
              _chartPrefs,
              onChanged: () {
                if (mounted) setState(() {});
              },
            ),
            icon: const Icon(Icons.show_chart, size: 18),
            label: const Text('指标'),
          ),
        ],
      ),
    );
  }

  Future<void> _openOverlayPicker() async {
    final ctrl = TextEditingController();
    final picked = await showDialog<Stock>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('叠加品种'),
        content: SizedBox(
          width: 360,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_overlayStocks.isNotEmpty) ...[
                for (var i = 0; i < _overlayStocks.length; i++)
                  ListTile(
                    dense: true,
                    title: Text(
                      '${_overlayStocks[i].name} ${_overlayStocks[i].symbol}',
                    ),
                    trailing: IconButton(
                      icon: const Icon(Icons.close, size: 16),
                      onPressed: () {
                        setState(() {
                          _overlayStocks.removeAt(i);
                          _overlayBars.removeWhere(
                            (k, _) => !_overlayStocks.any((s) => s.symbol == k),
                          );
                        });
                        Navigator.pop(ctx);
                        _refreshOverlays();
                      },
                    ),
                  ),
                TextButton(
                  onPressed: () {
                    setState(() {
                      _overlayStocks.clear();
                      _overlayBars.clear();
                    });
                    Navigator.pop(ctx);
                  },
                  child: const Text('全部清除'),
                ),
                const Divider(),
              ],
              TextField(
                controller: ctrl,
                decoration: const InputDecoration(hintText: '代码或名称,回车搜索添加'),
                onSubmitted: (q) async {
                  final list = await _store.searchStocks(q);
                  if (!ctx.mounted) return;
                  if (list.isEmpty) return;
                  Navigator.pop(ctx, list.first);
                },
              ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('关闭'),
          ),
        ],
      ),
    );
    if (picked != null) {
      await _setOverlays([..._overlayStocks, picked]);
    }
  }

  /// 左侧「数据」旁徽标。
  (String badge, bool show) _backfillBadge() {
    final st = _backfill.state.status;
    if (_backfill.state.disconnected) return ('✕', true);
    if (st == null) return ('', false);
    if (st.failed > 0) return ('⚠', true);
    if (st.state == 'paused') return ('⏸', true);
    if (st.state == 'done') return ('✓', true);
    if (st.total > 0) {
      return ('${(st.done / st.total * 100).round()}%', true);
    }
    return ('', false);
  }

  Widget _infoRow() {
    final stock = _store.stock;
    final bars = _chartBars;
    final shown = _hasChart && bars.isNotEmpty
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
      final minute = _chartPrefs.selectedPeriod.isMinute;
      spans.addAll([
        item('', formatBarTime(b.time, minute: minute)),
        item('开', p(b.open)),
        item('高', p(b.high)),
        item('低', p(b.low)),
        item('收', p(b.close)),
        item('涨跌幅', formatChange(pct), color),
        item('量', formatVolume(b.volume)),
      ]);
      for (final n in _chartPrefs.maPeriods) {
        final series = sma(bars, n);
        final v = series[shown];
        if (v != null) spans.add(item('MA$n', p(v)));
      }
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
            key: ValueKey(_chartPrefs.selectedPeriodId),
            bars: _chartBars,
            minute: _chartPrefs.selectedPeriod.isMinute,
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
            maPeriods: _chartPrefs.maPeriods,
            subCharts: [
              for (final s in _chartPrefs.subCharts) s.type,
            ],
            overlays: [
              for (var i = 0; i < _overlayStocks.length; i++)
                OverlaySeries(
                  label: _overlayStocks[i].name,
                  bars: _overlayBars[_overlayStocks[i].symbol] ?? const [],
                  color: overlayColors[i % overlayColors.length],
                ),
            ],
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

  Widget _navRail() {
    final (badge, showBadge) = _backfillBadge();
    Widget item({
      required AppSection section,
      required Key key,
      required IconData icon,
      required String label,
      String? badgeText,
      Key? badgeKey,
    }) {
      final on = _section == section;
      return MouseRegion(
        cursor: SystemMouseCursors.click,
        child: GestureDetector(
          key: key,
          onTap: () => _go(section),
          child: Container(
            width: double.infinity,
            margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
            padding: const EdgeInsets.symmetric(vertical: 10),
            decoration: BoxDecoration(
              color: on ? AppColors.accent.withValues(alpha: 0.16) : null,
              borderRadius: BorderRadius.circular(8),
            ),
            child: Column(
              children: [
                Icon(
                  icon,
                  size: 20,
                  color: on ? AppColors.accent : AppColors.textSecondary,
                ),
                const SizedBox(height: 4),
                Text(
                  label,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: on ? FontWeight.w600 : FontWeight.w400,
                    color: on ? AppColors.accent : AppColors.textSecondary,
                  ),
                ),
                if (badgeText != null && badgeText.isNotEmpty) ...[
                  const SizedBox(height: 2),
                  Text(
                    badgeText,
                    key: badgeKey,
                    style: numberStyle(
                      size: 11,
                      weight: FontWeight.w600,
                      color: on ? AppColors.accent : AppColors.textSecondary,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      );
    }

    return Panel(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: SizedBox(
        width: 80,
        child: Column(
          children: [
            const Padding(
              padding: EdgeInsets.only(bottom: 10),
              child: Text(
                'QuantLab',
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textSecondary,
                  letterSpacing: 0.2,
                ),
              ),
            ),
            item(
              section: AppSection.data,
              key: const Key('navData'),
              icon: Icons.inventory_2_outlined,
              label: '数据',
              badgeText: showBadge ? badge : null,
              badgeKey: const Key('backfillBadge'),
            ),
            item(
              section: AppSection.market,
              key: const Key('navMarket'),
              icon: Icons.show_chart,
              label: '行情',
            ),
            item(
              section: AppSection.backtest,
              key: const Key('navBacktest'),
              icon: Icons.science_outlined,
              label: '回测',
            ),
            const Spacer(),
            item(
              section: AppSection.settings,
              key: const Key('navSettings'),
              icon: Icons.settings_outlined,
              label: '设置',
            ),
          ],
        ),
      ),
    );
  }

  Widget _marketBody() {
    return Column(
      children: [
        _toolbar(),
        if (_overlayStocks.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Wrap(
              spacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const Text(
                  '叠加',
                  style: TextStyle(fontSize: 12, color: AppColors.textSecondary),
                ),
                for (var i = 0; i < _overlayStocks.length; i++)
                  Text(
                    _overlayStocks[i].name,
                    style: TextStyle(
                      fontSize: 12,
                      color: overlayColors[i % overlayColors.length],
                    ),
                  ),
                TextButton(
                  key: const Key('clearOverlays'),
                  onPressed: () => setState(() {
                    _overlayStocks.clear();
                    _overlayBars.clear();
                  }),
                  child: const Text('清除'),
                ),
              ],
            ),
          ),
        const SizedBox(height: 10),
        Expanded(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              PoolPanel(
                store: _pool,
                currentSymbol: _store.stock?.symbol,
                onOpenStock: (s) =>
                    _open(s.symbol, keepRecentOrder: true),
                onOverlay: _setOverlays,
              ),
              const SizedBox(width: 10),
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
            ],
          ),
        ),
      ],
    );
  }

  Widget _backtestBody() {
    return Panel(
      child: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.science_outlined,
              size: 40,
              color: AppColors.textSecondary,
            ),
            const SizedBox(height: 12),
            const Text(
              '策略回测即将接入',
              key: Key('backtestPlaceholder'),
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            const Text(
              '用于验证量化模型;数据补全完成后使用',
              style: TextStyle(fontSize: 13, color: AppColors.textSecondary),
            ),
          ],
        ),
      ),
    );
  }

  Widget _settingsBody() {
    return Panel(
      child: Align(
        alignment: Alignment.topLeft,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Padding(
            padding: const EdgeInsets.all(20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  '设置',
                  style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 16),
                TextField(
                  key: const Key('settingsApiField'),
                  controller: _apiController,
                  decoration: InputDecoration(
                    labelText: 'API 地址',
                    hintText: defaultBaseUrl,
                    errorText: _settingsError,
                  ),
                  onSubmitted: (_) => _saveSettings(),
                ),
                const SizedBox(height: 16),
                FilledButton(
                  key: const Key('settingsSave'),
                  onPressed: _saveSettings,
                  child: const Text('保存'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _sectionBody() {
    switch (_section) {
      case AppSection.data:
        return BackfillPage(
          store: _backfill,
          consumption: _consumption,
          onOpenStock: (s) {
            _open(s.symbol);
            _go(AppSection.market);
          },
          onOpenSettings: _openSettings,
        );
      case AppSection.market:
        return _marketBody();
      case AppSection.backtest:
        return _backtestBody();
      case AppSection.settings:
        return _settingsBody();
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(10),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _navRail(),
              const SizedBox(width: 10),
              Expanded(child: _sectionBody()),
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

