import 'dart:async';

import 'package:flutter/foundation.dart';

import '../api/api.dart';
import '../models.dart';

/// 补全页的标签页。
enum BackfillTab { stocks, failures }

/// 当前所有可显示的内容。status 为 null 表示还没取到过。
class BackfillState {
  BackfillState({
    this.status,
    this.datasets = const [],
    this.stocks,
    this.failures,
    this.sources = const {},
    this.tab = BackfillTab.stocks,
    this.loading = false,
    this.error,
    this.disconnected = false,
  });

  final BackfillStatus? status;
  final List<DatasetProgress> datasets;
  final StockPage? stocks;
  final FailurePage? failures;
  final Map<String, SourceStatus> sources;
  final BackfillTab tab;

  /// 页面内容正在加载(初始或翻页/过滤时)。
  final bool loading;
  final String? error;

  /// 连不上后端。
  final bool disconnected;
}

/// 补全状态的唯一入口:定时刷新整体与各数据集进度、股票列表、失败项与数据源状态,
/// 提供暂停、继续、重试,并向界面发出状态变化通知。
class BackfillStore extends ChangeNotifier {
  BackfillStore(
    this.api, {
    this.badgeInterval = const Duration(seconds: 10),
    this.pageInterval = const Duration(seconds: 3),
  });

  final KlineApi api;
  final Duration badgeInterval;
  final Duration pageInterval;

  BackfillState _state = BackfillState();
  BackfillState get state => _state;

  // ---- 页面状态 ----
  bool _pageOpen = false;
  String? _keyword;
  String? _status;
  String? _board;
  int _page = 0;

  /// 当前页(从 0 开始),界面分页显示用。
  int get page => _page;

  /// 当前状态过滤;null 表示全部。
  String? get status => _status;

  /// 当前板块过滤;null 表示全部。
  String? get board => _board;

  // ---- 轮询 ----
  Timer? _badgeTimer;
  Timer? _pageTimer;
  Timer? _keywordTimer;
  bool _polling = false;
  bool _notEnabled = false;
  int _requestId = 0;

  // ---- stockDetail 缓存 ----
  String? _detailSymbol;
  DateTime? _detailAt;
  Future<StockDetail>? _detailFuture;

  bool _disposed = false;

  void _set(BackfillState next) {
    _state = next;
    notifyListeners();
  }

  // ---- 生命周期 ----

  /// 开始定时查询整体状态(工具栏徽标);立即查一次。重复调用无副作用。
  void start() {
    if (_badgeTimer != null) return;
    _badgeTimer = Timer.periodic(badgeInterval, (_) => _pollBadge());
    unawaited(_pollBadge());
  }

  /// 停止所有定时查询(应用退出时)。
  void stop() {
    _badgeTimer?.cancel();
    _badgeTimer = null;
    _pageTimer?.cancel();
    _pageTimer = null;
    _keywordTimer?.cancel();
    _keywordTimer = null;
  }

  /// 补全页打开:按 pageInterval 刷新整体、各数据集、当前标签页与数据源,立即刷新一次。
  void openPage() {
    if (_pageOpen) return;
    _pageOpen = true;
    _pageTimer = Timer.periodic(pageInterval, (_) => _pollPage());
    unawaited(_pollPage());
  }

  /// 补全页关闭:回到只查整体状态。
  void closePage() {
    _pageOpen = false;
    _pageTimer?.cancel();
    _pageTimer = null;
    _requestId++; // 丢弃在途的页面刷新结果
  }

  // ---- 轮询 ----

  Future<void> _pollBadge() async {
    if (_polling || _notEnabled || _disposed) return;
    _polling = true;
    final id = _requestId;
    try {
      final s = await api.fetchBackfillStatus();
      if (id != _requestId || _disposed) return;
      _set(BackfillState(
        status: s,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: _state.loading,
        error: null,
        disconnected: false,
      ));
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      if (e.statusCode == 404) {
        _notEnabled = true;
        _set(BackfillState(error: e.message));
      } else {
        _set(BackfillState(
          status: _state.status,
          datasets: _state.datasets,
          stocks: _state.stocks,
          failures: _state.failures,
          sources: _state.sources,
          tab: _state.tab,
          loading: _state.loading,
          error: e.message,
          disconnected: e.isConnection,
        ));
      }
    } finally {
      _polling = false;
    }
  }

  Future<void> _pollPage() async {
    if (_polling || _notEnabled || _disposed) return;
    _polling = true;
    final id = _requestId;
    var error = _state.error;
    var disconnected = _state.disconnected;
    try {
      final results = await Future.wait([
        api.fetchBackfillStatus(),
        api.fetchBackfillDatasets(),
        if (_state.tab == BackfillTab.stocks)
          api.fetchBackfillStocks(
            keyword: _keyword,
            status: _status,
            board: _board,
            offset: _page * 50,
          )
        else
          api.fetchBackfillFailures(offset: _page * 50),
        api.fetchBackfillSources(),
      ]);
      if (id != _requestId || _disposed) return;
      final status = results[0] as BackfillStatus;
      final datasets = results[1] as List<DatasetProgress>;
      final sources = results[3] as Map<String, SourceStatus>;
      final StockPage? stocks =
          _state.tab == BackfillTab.stocks ? results[2] as StockPage : null;
      final FailurePage? failures =
          _state.tab == BackfillTab.failures ? results[2] as FailurePage : null;
      _set(BackfillState(
        status: status,
        datasets: datasets,
        stocks: stocks,
        failures: failures,
        sources: sources,
        tab: _state.tab,
        loading: false,
        error: null,
        disconnected: false,
      ));
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      if (e.statusCode == 404) {
        _notEnabled = true;
        _set(BackfillState(error: e.message));
        return;
      }
      error = e.message;
      disconnected = e.isConnection;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: false,
        error: error,
        disconnected: disconnected,
      ));
    } finally {
      _polling = false;
    }
  }

  // ---- 界面操作 ----

  /// 切换标签页并立即加载该标签页内容。
  void setTab(BackfillTab tab) {
    if (_state.tab == tab) return;
    _set(BackfillState(
      status: _state.status,
      datasets: _state.datasets,
      stocks: _state.stocks,
      failures: _state.failures,
      sources: _state.sources,
      tab: tab,
      loading: true,
      error: _state.error,
      disconnected: _state.disconnected,
    ));
    unawaited(_loadTab());
  }

  Future<void> _loadTab() async {
    if (!_pageOpen || _notEnabled) return;
    final id = _requestId;
    try {
      final Future<Object> list = _state.tab == BackfillTab.stocks
          ? api.fetchBackfillStocks(
              keyword: _keyword,
              status: _status,
              board: _board,
              offset: _page * 50,
            )
          : api.fetchBackfillFailures(offset: _page * 50);
      final result = await list;
      if (id != _requestId || _disposed) return;
      final stocks = _state.tab == BackfillTab.stocks
          ? result as StockPage
          : _state.stocks;
      final failures = _state.tab == BackfillTab.failures
          ? result as FailurePage
          : _state.failures;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: stocks,
        failures: failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: false,
        error: null,
        disconnected: false,
      ));
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      if (e.statusCode == 404) {
        _notEnabled = true;
        _set(BackfillState(error: e.message));
        return;
      }
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: false,
        error: e.message,
        disconnected: e.isConnection,
      ));
    }
  }

  /// 设置股票列表的过滤条件,回到第一页并重新加载;keyword 变化后停顿 250 毫秒再请求。
  void setStockFilter({String? keyword, String? status, String? board}) {
    _keywordTimer?.cancel();
    final kw = keyword?.trim();
    final changed =
        kw != _keyword || status != _status || board != _board;
    _keyword = kw;
    _status = status;
    _board = board;
    if (!changed) return;
    if (keyword != null) {
      _keywordTimer = Timer(const Duration(milliseconds: 250), () {
        if (_disposed) return;
        _page = 0;
        _set(BackfillState(
          status: _state.status,
          datasets: _state.datasets,
          stocks: _state.stocks,
          failures: _state.failures,
          sources: _state.sources,
          tab: _state.tab,
          loading: true,
          error: _state.error,
          disconnected: _state.disconnected,
        ));
        unawaited(_loadTab());
      });
    } else {
      _page = 0;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: true,
        error: _state.error,
        disconnected: _state.disconnected,
      ));
      unawaited(_loadTab());
    }
  }

  /// 翻页,每页 50 条(第 0 页起)。
  void setPage(int page) {
    if (page == _page) return;
    _page = page;
    _set(BackfillState(
      status: _state.status,
      datasets: _state.datasets,
      stocks: _state.stocks,
      failures: _state.failures,
      sources: _state.sources,
      tab: _state.tab,
      loading: true,
      error: _state.error,
      disconnected: _state.disconnected,
    ));
    unawaited(_loadTab());
  }

  /// 请求后端暂停补全,成功后立即刷新整体状态。
  Future<void> pause() => _control(api.pauseBackfill());

  /// 请求后端继续补全,成功后立即刷新整体状态。
  Future<void> resume() => _control(api.resumeBackfill());

  Future<void> _control(Future<BackfillStatus> req) async {
    final id = _requestId;
    try {
      final s = await req;
      if (id != _requestId || _disposed) return;
      _set(BackfillState(
        status: s,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: _state.loading,
        error: null,
        disconnected: false,
      ));
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: _state.loading,
        error: e.message,
        disconnected: e.isConnection,
      ));
    }
  }

  /// 把全部失败与已放弃的单元重新排入补全,成功后立即刷新。
  Future<void> retryAll() async {
    final id = _requestId;
    try {
      await api.retryBackfill();
      if (id != _requestId || _disposed) return;
      unawaited(_refreshAfterRetry());
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: _state.loading,
        error: e.message,
        disconnected: e.isConnection,
      ));
    }
  }

  /// 把单个失败单元重新排入补全,成功后立即刷新。
  Future<void> retryOne(String dataset, String key) async {
    final id = _requestId;
    try {
      await api.retryBackfill(dataset: dataset, key: key);
      if (id != _requestId || _disposed) return;
      unawaited(_refreshAfterRetry());
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      _set(BackfillState(
        status: _state.status,
        datasets: _state.datasets,
        stocks: _state.stocks,
        failures: _state.failures,
        sources: _state.sources,
        tab: _state.tab,
        loading: _state.loading,
        error: e.message,
        disconnected: e.isConnection,
      ));
    }
  }

  Future<void> _refreshAfterRetry() async {
    if (!_pageOpen || _notEnabled) return;
    try {
      await _pollPage();
    } catch (_) {
      // _pollPage 已处理错误
    }
  }

  /// 查询一只股票各数据集的补全情况;同一只股票短时间内复用上一次的结果。
  Future<StockDetail> stockDetail(String symbol) async {
    final cached = _detailFuture;
    if (cached != null &&
        _detailSymbol == symbol &&
        DateTime.now().difference(_detailAt!).inSeconds < 2) {
      return cached;
    }
    final future = api.fetchBackfillStock(symbol);
    _detailSymbol = symbol;
    _detailAt = DateTime.now();
    _detailFuture = future;
    return future;
  }

  @override
  void dispose() {
    _disposed = true;
    stop();
    super.dispose();
  }
}
