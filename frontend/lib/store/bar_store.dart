import 'dart:async';

import 'package:flutter/foundation.dart';

import '../api/api.dart';
import '../models.dart';
import 'policy.dart';

enum LoadStatus { loading, ok, empty, downloading, error }

/// 下载任务属于哪一次读取:打开/换周期/跳转的完整加载,或向前、向后补充。
enum DownloadKind { initial, older, newer }

class Download {
  Download(this.kind, this.task, this.start, this.end);

  final DownloadKind kind;
  DownloadTask task;
  final DateTime start;
  final DateTime? end;
}

/// 请求把图的窗口移到某个时间(由界面转给图表)。每次请求新建一个对象。
/// [centerCount] 为空:放在窗口最左端;不为空:放在窗口正中,窗口宽度为该根数。
class JumpRequest {
  const JumpRequest(this.time, {this.centerCount});

  final DateTime time;
  final int? centerCount;
}

/// K 线数据的唯一入口:一段连续的已加载数据、向两端的预加载、本地没有时的后台下载及其进度。
class BarStore extends ChangeNotifier {
  BarStore({
    required this.api,
    this.now,
    this.onStockLoaded,
    this.extendGap = const Duration(seconds: 2),
    this.extendFast = const Duration(milliseconds: 500),
    this.pollInterval = const Duration(milliseconds: 500),
  });

  KlineApi api;
  final DateTime Function()? now;

  /// 一只股票的数据加载成功(有数据)时通知,用于「最近查看」。
  final void Function(Stock stock)? onStockLoaded;

  /// 补充很慢(访问了数据源)或失败后,两次补充之间至少间隔多久。
  final Duration extendGap;

  /// 补充耗时小于它视为命中本地数据,不需要间隔。
  final Duration extendFast;

  /// 查询下载任务进度的间隔。
  final Duration pollInterval;

  // ---- 当前查看的内容(界面直接设置,再调用 load) ----
  String query = '600000';
  Period period = Period.day;
  Adjust adjust = Adjust.qfq;

  // ---- 状态 ----
  LoadStatus status = LoadStatus.loading;
  String error = '';
  bool errorIsConnection = false;
  Stock? stock;
  List<Bar> bars = const [];
  int generation = 0; // 最近一次完整加载成功的代号
  bool reloading = false; // 切换复权后在后台重新取同一范围(图保持不动)
  JumpRequest? jump;

  /// 已加载的这一段连续数据覆盖的日期范围;loadedTo 为空表示取到了最近已收盘交易日。
  DateTime? loadedFrom;
  DateTime? loadedTo;

  bool? extendingOlder; // 正在向前(true)/向后(false)补充;空闲时为 null
  bool olderFailed = false;
  bool newerFailed = false;
  String? olderError;
  String? newerError;
  String? initialDownloadError; // 完整加载的下载失败原因

  /// 正在进行的后台下载(同一时间最多:完整加载一个、向前一个、向后一个)。
  final List<Download> downloads = [];

  bool _cooling = false;
  Timer? _coolTimer;
  Timer? _pollTimer;
  bool _polling = false;
  bool _olderNeedsDownload = false; // 向前预加载时发现本地没有:等拖近了再下载
  bool _newerNeedsDownload = false;
  JumpRequest? _pendingJump;
  int _requestId = 0;
  bool _disposed = false;

  // ---- 派生 ----

  DateTime get today {
    final n = (now ?? DateTime.now)();
    return DateTime(n.year, n.month, n.day);
  }

  static DateTime _addDays(DateTime d, int n) =>
      DateTime(d.year, d.month, d.day + n);

  bool get olderExhausted {
    final from = loadedFrom;
    return from == null || !from.isAfter(sourceFloor(period, stock));
  }

  bool get newerExhausted => loadedTo == null;

  Download? downloadOf(DownloadKind kind) {
    for (final d in downloads) {
      if (d.kind == kind) return d;
    }
    return null;
  }

  bool get _busy => extendingOlder != null || _cooling || reloading;

  /// 图表是否应该在接近左(右)端时请求补充。
  bool get canLoadOlder =>
      extendingOlder == null &&
      !_cooling &&
      !olderExhausted &&
      !reloading &&
      downloadOf(DownloadKind.older) == null &&
      downloadOf(DownloadKind.initial) == null;

  bool get canLoadNewer =>
      extendingOlder == null &&
      !_cooling &&
      !newerExhausted &&
      !reloading &&
      downloadOf(DownloadKind.newer) == null &&
      downloadOf(DownloadKind.initial) == null;

  Future<List<Stock>> searchStocks(String keyword, {int limit = 8}) =>
      api.searchStocks(keyword, limit: limit);

  // ---- 加载 ----

  /// 用当前的股票、周期、复权重新请求一小段数据;只采用最后一次请求的结果。
  /// 默认取最近一段;[center] 不为空(换周期)时取以该时间为中心的一段,并把它放在窗口正中;
  /// [from] 不为空(跳转年份)时从该日起取一段,并放在窗口最左端。
  /// [keepView] 为 true(只换了复权)时,图不转圈,取回同一范围的数据后窗口位置保持不变。
  /// 本地没有的部分在后台下载,下载好一段就能看到一段。
  Future<void> load({
    bool keepView = false,
    ({DateTime time, int count})? center,
    DateTime? from,
  }) async {
    final q = query.trim();
    if (q.isEmpty) return;

    final id = ++_requestId;
    final p = period;
    final adj = adjust;
    if (!keepView) _dropDownloads(cancelOnServer: true);
    extendingOlder = null;
    olderFailed = false;
    newerFailed = false;
    olderError = newerError = initialDownloadError = null;
    _olderNeedsDownload = _newerNeedsDownload = false;
    if (keepView) {
      reloading = true;
    } else {
      status = LoadStatus.loading;
      reloading = false;
      jump = null;
      _pendingJump = null;
    }
    notifyListeners();
    final client = api;
    try {
      final s = keepView && stock != null ? stock! : await client.fetchStock(q);
      if (id != _requestId || _disposed) return;
      final DateTime start;
      final DateTime? end;
      if (keepView) {
        start = loadedFrom!;
        end = loadedTo;
      } else {
        final r = _initialRange(p, s, center?.time, from);
        start = r.start;
        end = r.end;
      }
      final page = await client.fetchBars(
        symbol: s.symbol,
        period: p,
        adjust: adj,
        start: start,
        end: end,
        fetch: keepView ? 'none' : 'background',
      );
      if (id != _requestId || _disposed) return;
      reloading = false;
      if (!keepView) {
        loadedFrom = start;
        loadedTo = end;
        generation = id;
        if (center != null) {
          _pendingJump = JumpRequest(center.time, centerCount: center.count);
        } else if (from != null) {
          _pendingJump = JumpRequest(from);
        }
      }
      stock = s;
      bars = page.bars;
      if (!keepView) {
        for (final t in page.tasks.where((t) => t.active)) {
          downloads.add(Download(DownloadKind.initial, t, start, end));
        }
        _startPolling();
      }
      _afterBarsChanged(newSeries: !keepView);
      notifyListeners();
    } on ApiException catch (e) {
      if (id != _requestId || _disposed) return;
      reloading = false;
      error = e.message;
      errorIsConnection = e.isConnection;
      status = LoadStatus.error;
      notifyListeners();
    } catch (_) {
      if (id != _requestId || _disposed) return;
      reloading = false;
      error = '发生未知错误,请重试';
      errorIsConnection = false;
      status = LoadStatus.error;
      notifyListeners();
    }
  }

  /// 数据变化后更新状态:有数据 → ok;没数据但在下载 → downloading;否则 empty。
  void _afterBarsChanged({required bool newSeries}) {
    final hadStatus = status;
    if (bars.isNotEmpty) {
      status = LoadStatus.ok;
      if (_pendingJump != null) {
        jump = _pendingJump;
        _pendingJump = null;
      }
      if (newSeries || hadStatus == LoadStatus.downloading) {
        onStockLoaded?.call(stock!);
      }
    } else if (downloadOf(DownloadKind.initial) != null ||
        initialDownloadError != null) {
      status = LoadStatus.downloading;
    } else {
      status = LoadStatus.empty;
    }
  }

  /// 一次完整加载的请求范围。
  ({DateTime start, DateTime? end}) _initialRange(
    Period p,
    Stock s,
    DateTime? center,
    DateTime? from,
  ) {
    final t = today;
    final floor = sourceFloor(p, s);
    final days = extendDays(p);
    DateTime start;
    DateTime? end;
    if (center != null) {
      final c = DateTime(center.year, center.month, center.day);
      start = _addDays(c, -centerHalfDays(p));
      end = _addDays(c, centerHalfDays(p));
    } else if (from != null) {
      start = from;
      end = _addDays(from, days);
    } else {
      start = _addDays(t, -days);
      end = null;
    }
    if (start.isBefore(floor)) start = floor;
    if (end != null) {
      final least = _addDays(start, days);
      if (end.isBefore(least)) end = least;
      if (!end.isBefore(t)) end = null;
    }
    return (start: start, end: end);
  }

  // ---- 向两端补充(预加载) ----

  /// 向前([older] 为 true)或向后补充一小段数据,接在已有数据旁边。
  /// 预加载([urgent] 为 false)只读本地:本地有就接入,没有就先不请求、不联网;
  /// 窗口真的拖近端点([urgent] 为 true)而本地没有时,才提交后台下载。
  /// 同时只有一个补充;慢的补充(或失败)后等待 [extendGap],命中本地的补充后不用等。
  Future<void> extend({required bool older, bool urgent = false}) async {
    if (_busy ||
        status != LoadStatus.ok ||
        bars.isEmpty ||
        stock == null ||
        (older ? olderExhausted : newerExhausted) ||
        downloadOf(older ? DownloadKind.older : DownloadKind.newer) != null ||
        downloadOf(DownloadKind.initial) != null) {
      return;
    }
    if (!urgent && (older ? _olderNeedsDownload : _newerNeedsDownload)) return;
    final id = _requestId;
    final sw = Stopwatch()..start();
    var ok = false;
    final s = stock!;
    final days = extendDays(period);
    final floor = sourceFloor(period, s);
    final DateTime start;
    final DateTime? end;
    if (older) {
      start = _addDays(loadedFrom!, -days).isBefore(floor)
          ? floor
          : _addDays(loadedFrom!, -days);
      end = _addDays(loadedFrom!, -1);
    } else {
      start = _addDays(loadedTo!, 1);
      final e = _addDays(loadedTo!, days);
      end = e.isBefore(today) ? e : null;
    }
    extendingOlder = older;
    if (older) {
      olderFailed = false;
      olderError = null;
    } else {
      newerFailed = false;
      newerError = null;
    }
    notifyListeners();
    try {
      var page = await api.fetchBars(
        symbol: s.symbol,
        period: period,
        adjust: adjust,
        start: start,
        end: end,
        fetch: 'none',
      );
      if (id != _requestId || _disposed) return;
      if (page.missing.isEmpty) {
        _accept(older, page.bars, start, end);
        ok = true;
      } else if (!urgent) {
        if (older) {
          _olderNeedsDownload = true;
        } else {
          _newerNeedsDownload = true;
        }
        ok = true;
      } else {
        page = await api.fetchBars(
          symbol: s.symbol,
          period: period,
          adjust: adjust,
          start: start,
          end: end,
          fetch: 'background',
        );
        if (id != _requestId || _disposed) return;
        final tasks = page.tasks.where((t) => t.active).toList();
        if (page.missing.isEmpty || tasks.isEmpty) {
          _accept(older, page.bars, start, end);
          ok = true;
        } else {
          for (final t in tasks) {
            downloads.add(
              Download(
                older ? DownloadKind.older : DownloadKind.newer,
                t,
                start,
                end,
              ),
            );
          }
          _startPolling();
        }
      }
      extendingOlder = null;
      notifyListeners();
    } catch (_) {
      if (id != _requestId || _disposed) return;
      extendingOlder = null;
      if (older) {
        olderFailed = true;
        olderError = null;
      } else {
        newerFailed = true;
        newerError = null;
      }
      notifyListeners();
    }
    if (!(ok && sw.elapsed < extendFast)) _startCooling();
  }

  /// 把补充来的一段接在已有数据的前面或后面,按时间去重。
  void _accept(bool older, List<Bar> got, DateTime start, DateTime? end) {
    if (older) {
      loadedFrom = start;
      _olderNeedsDownload = false;
      final first = bars.first.time;
      final fresh = got.where((b) => b.time.isBefore(first)).toList();
      if (fresh.isNotEmpty) bars = [...fresh, ...bars];
    } else {
      loadedTo = end;
      _newerNeedsDownload = false;
      final last = bars.last.time;
      final fresh = got.where((b) => b.time.isAfter(last)).toList();
      if (fresh.isNotEmpty) bars = [...bars, ...fresh];
    }
  }

  void _startCooling() {
    if (extendGap == Duration.zero || _disposed) return;
    _cooling = true;
    notifyListeners();
    _coolTimer?.cancel();
    _coolTimer = Timer(extendGap, () {
      if (_disposed) return;
      _cooling = false;
      notifyListeners();
    });
  }

  // ---- 下载进度 ----

  void _startPolling() {
    if (downloads.isEmpty || _pollTimer != null) return;
    _pollTimer = Timer.periodic(pollInterval, (_) => _poll());
  }

  void _stopPollingIfIdle() {
    if (downloads.isEmpty) {
      _pollTimer?.cancel();
      _pollTimer = null;
    }
  }

  Future<void> _poll() async {
    if (_polling || _disposed) return;
    _polling = true;
    final id = _requestId;
    try {
      for (final d in List.of(downloads)) {
        DownloadTask t;
        try {
          t = await api.fetchTask(d.task.id);
        } on ApiException {
          continue; // 这次没问到,下次再问
        }
        if (id != _requestId || _disposed) return;
        final progressed = t.done != d.task.done || t.state != d.task.state;
        d.task = t;
        if (t.state == 'done') {
          downloads.remove(d);
          await _finishDownload(d, id);
        } else if (!t.active) {
          downloads.remove(d);
          _failDownload(d, t);
          if (t.state == 'cancelled') await _refreshDownloaded(d, id);
        } else if (progressed && d.kind == DownloadKind.initial) {
          await _refreshDownloaded(d, id);
        }
        if (id != _requestId || _disposed) return;
        notifyListeners();
      }
    } finally {
      _polling = false;
      _stopPollingIfIdle();
    }
  }

  /// 完整加载的下载有新进展:重新读同一范围,已下载好的部分马上出现。
  Future<void> _refreshDownloaded(Download d, int id) async {
    if (d.kind != DownloadKind.initial || stock == null) return;
    try {
      final page = await api.fetchBars(
        symbol: stock!.symbol,
        period: period,
        adjust: adjust,
        start: d.start,
        end: d.end,
        fetch: 'none',
      );
      if (id != _requestId || _disposed) return;
      bars = page.bars;
      _afterBarsChanged(newSeries: false);
    } catch (_) {
      // 下次进度变化时再读
    }
  }

  Future<void> _finishDownload(Download d, int id) async {
    if (d.kind == DownloadKind.initial) {
      await _refreshDownloaded(d, id);
      if (id == _requestId) _afterBarsChanged(newSeries: false);
      return;
    }
    final older = d.kind == DownloadKind.older;
    try {
      final page = await api.fetchBars(
        symbol: stock!.symbol,
        period: period,
        adjust: adjust,
        start: d.start,
        end: d.end,
        fetch: 'none',
      );
      if (id != _requestId || _disposed) return;
      _accept(older, page.bars, d.start, d.end);
    } catch (_) {
      if (older) {
        olderFailed = true;
      } else {
        newerFailed = true;
      }
    }
  }

  void _failDownload(Download d, DownloadTask t) {
    if (t.state == 'cancelled') {
      if (d.kind == DownloadKind.older) _olderNeedsDownload = true;
      if (d.kind == DownloadKind.newer) _newerNeedsDownload = true;
      if (d.kind == DownloadKind.initial) _afterBarsChanged(newSeries: false);
      return;
    }
    final msg = t.error ?? '下载失败';
    switch (d.kind) {
      case DownloadKind.initial:
        initialDownloadError = msg;
        _afterBarsChanged(newSeries: false);
      case DownloadKind.older:
        olderFailed = true;
        olderError = msg;
      case DownloadKind.newer:
        newerFailed = true;
        newerError = msg;
    }
  }

  /// 取消当前所有下载(排队中立即取消,进行中取完当前一小段即停)。
  Future<void> cancelDownloads() async {
    final ids = [for (final d in downloads) d.task.id];
    if (ids.isEmpty) return;
    for (final id in ids) {
      try {
        await api.cancelTask(id);
      } catch (_) {
        // 取消失败不影响界面:下次进度查询会看到真实状态
      }
    }
    if (_disposed) return;
    await _poll();
  }

  /// 完整加载的下载失败后重新提交。
  Future<void> retryInitialDownload() async {
    if (stock == null || loadedFrom == null) return;
    final id = _requestId;
    final start = loadedFrom!;
    final end = loadedTo;
    initialDownloadError = null;
    notifyListeners();
    try {
      final page = await api.fetchBars(
        symbol: stock!.symbol,
        period: period,
        adjust: adjust,
        start: start,
        end: end,
        fetch: 'background',
      );
      if (id != _requestId || _disposed) return;
      bars = page.bars;
      for (final t in page.tasks.where((t) => t.active)) {
        downloads.add(Download(DownloadKind.initial, t, start, end));
      }
      _startPolling();
      _afterBarsChanged(newSeries: false);
    } on ApiException catch (e) {
      initialDownloadError = e.message;
    }
    notifyListeners();
  }

  void _dropDownloads({required bool cancelOnServer}) {
    final ids = [for (final d in downloads) d.task.id];
    downloads.clear();
    _pollTimer?.cancel();
    _pollTimer = null;
    if (cancelOnServer) {
      for (final id in ids) {
        unawaited(api.cancelTask(id).then<void>((_) {}, onError: (_) {}));
      }
    }
  }

  // ---- 跳转 ----

  /// 可跳转的年份:从数据源最早(或上市)的年份到今年。
  List<int> years() => [
    for (var y = sourceFloor(period, stock).year; y <= today.year; y++) y,
  ];

  /// 把该年第一根 K 线放到窗口最左端;该年不在已加载的这一段里时,改为从该年起重新加载一小段。
  void jumpToYear(int year) {
    if (status != LoadStatus.ok || bars.isEmpty) return;
    final floor = sourceFloor(period, stock);
    var target = DateTime(year);
    if (target.isBefore(floor)) target = floor;
    final inRange =
        !target.isBefore(loadedFrom!) &&
        (loadedTo == null || !target.isAfter(loadedTo!));
    if (inRange) {
      jump = JumpRequest(target);
      notifyListeners();
    } else {
      load(from: target);
    }
  }

  @override
  void dispose() {
    _disposed = true;
    _coolTimer?.cancel();
    _pollTimer?.cancel();
    super.dispose();
  }
}
