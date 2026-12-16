import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../api/api.dart';
import '../models.dart';

/// 下载监视四屏导航。
enum MonitorScreen { overview, taskList, recent, source }

/// 下载监视可显示的全部内容(同一份快照,按屏过滤)。
class ConsumptionState {
  const ConsumptionState({
    this.snapshot = const SyncViewSnapshot(),
    this.screen = MonitorScreen.overview,
    this.sourceName,
    this.onlyFailed = false,
    this.ready = false,
    this.error,
    this.disconnected = false,
    this.updatedAt,
  });

  final SyncViewSnapshot snapshot;
  final MonitorScreen screen;
  final String? sourceName;
  final bool onlyFailed;
  final bool ready;
  final String? error;
  final bool disconnected;
  final DateTime? updatedAt;

  SyncQueueSummary get queue => snapshot.queue;
  Map<String, SyncConsumer> get workers => snapshot.workers;

  /// 总任务列表:正在执行。
  List<SyncActivityItem> get running => snapshot.running;

  /// 总任务列表:排队中。
  List<SyncActivityItem> get queued => snapshot.queued;
  int get queuedTotal => snapshot.queuedTotal;
  int get queuedHidden =>
      queuedTotal > queued.length ? queuedTotal - queued.length : 0;

  /// 最近完成(可选仅失败)。
  List<SyncActivityItem> get recentItems {
    if (onlyFailed) return snapshot.failed;
    return snapshot.recent;
  }

  /// 单源:该源当前任务。
  SyncActivityItem? get sourceCurrent {
    final name = sourceName;
    if (name == null) return null;
    return workers[name]?.current;
  }

  /// 单源:该源最近执行(完成 + 失败,按 at 倒序)。
  List<SyncActivityItem> get sourceRecent {
    final name = sourceName;
    if (name == null) return const [];
    final items = <SyncActivityItem>[
      ...snapshot.recent.where((e) => e.source == name),
      ...snapshot.failed.where((e) => e.source == name),
    ];
    items.sort((a, b) {
      final atA = a.at;
      final atB = b.at;
      if (atA == null && atB == null) return 0;
      if (atA == null) return 1;
      if (atB == null) return -1;
      return atB.compareTo(atA);
    });
    return items;
  }
}

/// 下载监视:订阅 `/sync/view` 单快照,定时静默刷新;切屏只过滤本地。
class ConsumptionStore extends ChangeNotifier {
  ConsumptionStore(this.api, {this.interval = const Duration(seconds: 3)});

  KlineApi api;
  final Duration interval;

  ConsumptionState _state = const ConsumptionState();
  ConsumptionState get state => _state;

  Timer? _timer;
  bool _polling = false;
  bool _open = false;
  bool _disposed = false;
  MonitorScreen _screen = MonitorScreen.overview;
  String? _sourceName;
  bool _onlyFailed = false;

  /// 进入数据区时调用;已有缓存则立刻展示(不在此处 notify,避免 build/initState 里 setState)。
  void open() {
    if (_disposed) return;
    final wasOpen = _open;
    _open = true;
    if (!wasOpen) {
      _timer?.cancel();
      _timer = Timer.periodic(interval, (_) => _poll());
    }
    if (!_polling) _poll();
  }

  /// 停轮询,保留缓存供下次立刻展示。
  void close() {
    _open = false;
    _timer?.cancel();
    _timer = null;
  }

  void goOverview() {
    _screen = MonitorScreen.overview;
    _sourceName = null;
    _onlyFailed = false;
    _emit();
  }

  void goTaskList() {
    _screen = MonitorScreen.taskList;
    _sourceName = null;
    _emit();
  }

  void goRecent({bool onlyFailed = false}) {
    _screen = MonitorScreen.recent;
    _sourceName = null;
    _onlyFailed = onlyFailed;
    _emit();
  }

  void goSource(String name) {
    _screen = MonitorScreen.source;
    _sourceName = name;
    _emit();
  }

  void setOnlyFailed(bool value) {
    if (_onlyFailed == value) return;
    _onlyFailed = value;
    _emit();
  }

  @override
  void dispose() {
    _disposed = true;
    close();
    super.dispose();
  }

  void _emit() {
    _state = ConsumptionState(
      snapshot: _state.snapshot,
      screen: _screen,
      sourceName: _sourceName,
      onlyFailed: _onlyFailed,
      ready: _state.ready,
      error: _state.error,
      disconnected: _state.disconnected,
      updatedAt: _state.updatedAt,
    );
    notifyListeners();
  }

  Future<void> _poll() async {
    if (!_open || _polling || _disposed) return;
    _polling = true;
    try {
      final snap = await api.fetchSyncView();
      if (_disposed || !_open) return;
      _state = ConsumptionState(
        snapshot: snap,
        screen: _screen,
        sourceName: _sourceName,
        onlyFailed: _onlyFailed,
        ready: true,
        error: null,
        disconnected: false,
        updatedAt: DateTime.now(),
      );
      notifyListeners();
    } on ApiException catch (e) {
      if (_disposed || !_open) return;
      _state = ConsumptionState(
        snapshot: _state.snapshot,
        screen: _screen,
        sourceName: _sourceName,
        onlyFailed: _onlyFailed,
        ready: _state.ready,
        error: e.message,
        disconnected: e.isConnection,
        updatedAt: _state.updatedAt,
      );
      notifyListeners();
    } catch (e) {
      if (_disposed || !_open) return;
      _state = ConsumptionState(
        snapshot: _state.snapshot,
        screen: _screen,
        sourceName: _sourceName,
        onlyFailed: _onlyFailed,
        ready: _state.ready,
        error: e.toString(),
        disconnected: true,
        updatedAt: _state.updatedAt,
      );
      notifyListeners();
    } finally {
      _polling = false;
    }
  }
}
