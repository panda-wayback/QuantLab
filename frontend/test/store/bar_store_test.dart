import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:quantlab_frontend/api/api.dart';
import 'package:quantlab_frontend/models.dart';
import 'package:quantlab_frontend/store/bar_store.dart';

final _today = DateTime(2026, 12, 12);

String _d(DateTime d) => formatDate(d);

Map<String, Object?> _bar(DateTime d) => {
  'trade_date': _d(d),
  'open': 10.0,
  'high': 12.0,
  'low': 9.0,
  'close': 11.0,
  'volume': 100.0,
};

Map<String, Object?> _task(
  int id,
  String state, {
  int done = 0,
  int total = 3,
  String? error,
  String start = '2025-12-12',
  String end = '2026-12-12',
}) => {
  'id': id,
  'symbol': '600000.SH',
  'dataset': 'daily',
  'start': start,
  'end': end,
  'state': state,
  'done': done,
  'total': total,
  'error': error,
};

/// 脚本化的后端:按 fetch 模式返回不同内容,可随时改变任务状态。
class FakeBackend {
  /// 日 K 数据:每个自然日一根,覆盖 [from, to]。
  DateTime from = DateTime(2020, 1, 1);
  DateTime to = DateTime(2026, 12, 12);

  /// 本地没有的范围(读取时报告为 missing);为空表示完整。
  List<(DateTime, DateTime)> missing = [];
  List<Map<String, Object?>> tasks = []; // background 读取时返回的任务
  final taskStates = <int, Map<String, Object?>>{};
  final requests = <http.Request>[];
  final deleted = <int>[];

  /// 被读取的区间里只返回这一段(模拟本地只有一部分)。
  (DateTime, DateTime)? localOnly;

  MockClient get client => MockClient((req) async {
    requests.add(req);
    final path = req.url.path;
    if (path.startsWith('/stocks/')) {
      return _ok({
        'symbol': '600000.SH',
        'name': '浦发银行',
        'list_date': '1999-11-10',
      });
    }
    if (path == '/bars/daily') {
      final q = req.url.queryParameters;
      var s = DateTime.parse(q['start']!);
      var e = q['end'] == null ? _today : DateTime.parse(q['end']!);
      if (s.isBefore(from)) s = from;
      if (e.isAfter(to)) e = to;
      final bars = <Map<String, Object?>>[];
      final lo = localOnly;
      for (var d = s; !d.isAfter(e); d = d.add(const Duration(days: 1))) {
        if (lo != null && (d.isBefore(lo.$1) || d.isAfter(lo.$2))) continue;
        bars.add(_bar(d));
      }
      final fetch = q['fetch'];
      return _ok({
        'bars': bars,
        'missing': [
          for (final m in missing) {'start': _d(m.$1), 'end': _d(m.$2)},
        ],
        'tasks': fetch == 'background' ? tasks : [],
      });
    }
    final m = RegExp(r'^/sync/tasks/(\d+)$').firstMatch(path);
    if (m != null) {
      final id = int.parse(m.group(1)!);
      if (req.method == 'DELETE') {
        deleted.add(id);
        taskStates[id] = {...?taskStates[id], 'state': 'cancelled'};
      }
      return _ok(taskStates[id] ?? _task(id, 'done'));
    }
    return http.Response('{"detail":"?"}', 404);
  });

  Iterable<http.Request> reads(String fetch) => requests.where(
    (r) =>
        r.url.path == '/bars/daily' && r.url.queryParameters['fetch'] == fetch,
  );
}

http.Response _ok(Object body) => http.Response.bytes(
  utf8.encode(jsonEncode(body)),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

BarStore _store(FakeBackend b, {void Function(Stock)? onLoaded}) => BarStore(
  api: KlineApi('http://x', b.client),
  now: () => _today,
  extendGap: Duration.zero,
  pollInterval: const Duration(milliseconds: 10),
  onStockLoaded: onLoaded,
);

Future<void> _until(bool Function() cond, {int ms = 3000}) async {
  final end = DateTime.now().add(Duration(milliseconds: ms));
  while (!cond()) {
    if (DateTime.now().isAfter(end)) fail('等待条件超时');
    await Future<void>.delayed(const Duration(milliseconds: 5));
  }
}

void main() {
  test('本地完整:打开只用 background 读一次,没有下载,通知最近查看', () async {
    final b = FakeBackend();
    final loaded = <String>[];
    final s = _store(b, onLoaded: (st) => loaded.add(st.symbol));
    await s.load();
    expect(s.status, LoadStatus.ok);
    expect(s.bars, isNotEmpty);
    expect(s.downloads, isEmpty);
    expect(b.reads('background'), hasLength(1));
    expect(loaded, ['600000.SH']);
    s.dispose();
  });

  test('本地没有:先显示下载中,下载好一段就看到一段,完成后数据完整', () async {
    final b = FakeBackend()
      ..missing = [(DateTime(2025, 12, 12), DateTime(2026, 12, 12))]
      ..localOnly =
          (DateTime(2100), DateTime(2100)) // 本地一根也没有
      ..tasks = [_task(7, 'running')];
    b.taskStates[7] = _task(7, 'running');
    final loaded = <String>[];
    final s = _store(b, onLoaded: (st) => loaded.add(st.symbol));
    await s.load();
    expect(s.status, LoadStatus.downloading);
    expect(s.bars, isEmpty);
    expect(s.downloadOf(DownloadKind.initial)!.task.id, 7);
    expect(loaded, ['600000.SH'], reason: '一打开就记入最近,不等有 K 线');

    // 下载了 1/3:本地已有一部分
    b.localOnly = (DateTime(2026, 6, 1), DateTime(2026, 12, 12));
    b.taskStates[7] = _task(7, 'running', done: 1);
    await _until(() => s.status == LoadStatus.ok);
    final partial = s.bars.length;
    expect(partial, greaterThan(0));
    expect(s.downloads, isNotEmpty);
    expect(s.jump, isNull, reason: '默认打开没有跳转请求');
    expect(loaded, ['600000.SH'], reason: '只记一次');

    // 下载完成
    b.localOnly = null;
    b.missing = [];
    b.taskStates[7] = _task(7, 'done', done: 3);
    await _until(() => s.downloads.isEmpty);
    expect(s.bars.length, greaterThan(partial));
    expect(s.status, LoadStatus.ok);
    expect(loaded, ['600000.SH'], reason: '只记一次');
    s.dispose();
  });

  test('完整加载的下载失败:显示原因,可重试', () async {
    final b = FakeBackend()
      ..missing = [(DateTime(2025, 12, 12), DateTime(2026, 12, 12))]
      ..localOnly = (DateTime(2100), DateTime(2100))
      ..tasks = [_task(3, 'running')];
    b.taskStates[3] = _task(3, 'running');
    final s = _store(b);
    await s.load();
    b.taskStates[3] = _task(3, 'failed', error: '数据源拒绝访问');
    await _until(() => s.initialDownloadError != null);
    expect(s.initialDownloadError, '数据源拒绝访问');
    expect(s.status, LoadStatus.downloading);
    expect(s.downloads, isEmpty);

    b.tasks = [_task(4, 'running')];
    b.taskStates[4] = _task(4, 'running');
    await s.retryInitialDownload();
    expect(s.initialDownloadError, isNull);
    expect(s.downloadOf(DownloadKind.initial)!.task.id, 4);
    s.dispose();
  });

  test('取消下载:发出取消请求,任务变为已取消后不再显示下载中', () async {
    final b = FakeBackend()
      ..missing = [(DateTime(2025, 12, 12), DateTime(2026, 12, 12))]
      ..localOnly = (DateTime(2100), DateTime(2100))
      ..tasks = [_task(9, 'running')];
    b.taskStates[9] = _task(9, 'running');
    final s = _store(b);
    await s.load();
    await s.cancelDownloads();
    expect(b.deleted, [9]);
    expect(s.downloads, isEmpty);
    expect(s.status, LoadStatus.empty);
    s.dispose();
  });

  test('预加载:本地有就只用 none 读并接入,不提交下载', () async {
    final b = FakeBackend();
    final s = _store(b);
    await s.load();
    final before = s.bars.length;
    b.requests.clear();
    await s.extend(older: true);
    expect(s.bars.length, greaterThan(before));
    expect(b.reads('none'), hasLength(1));
    expect(b.reads('background'), isEmpty);
    s.dispose();
  });

  test('预加载:本地没有时不联网;拖近了(urgent)才提交下载,下载完成后接入', () async {
    final b = FakeBackend()..from = DateTime(2020, 1, 1);
    final s = _store(b);
    await s.load();
    final before = s.bars.length;
    final first = s.bars.first.time;
    // 更早的一段本地没有
    b.missing = [(DateTime(2024, 12, 12), DateTime(2025, 12, 11))];
    b.localOnly = (DateTime(2025, 12, 12), DateTime(2026, 12, 12));
    b.requests.clear();

    await s.extend(older: true); // 预加载
    expect(b.reads('none'), hasLength(1));
    expect(b.reads('background'), isEmpty, reason: '预加载不联网');
    expect(s.bars.length, before);
    expect(s.downloads, isEmpty);

    await s.extend(older: true); // 再次预加载:已知本地没有,不重复请求
    expect(b.reads('none'), hasLength(1));

    b.tasks = [_task(11, 'running', start: '2024-12-12', end: '2025-12-11')];
    b.taskStates[11] = b.tasks.first;
    await s.extend(older: true, urgent: true);
    expect(b.reads('background'), hasLength(1));
    expect(s.downloadOf(DownloadKind.older)!.task.id, 11);
    expect(s.canLoadOlder, isFalse, reason: '下载期间不再请求更早的');

    b.missing = [];
    b.localOnly = null;
    b.taskStates[11] = _task(11, 'done', done: 3, start: '2024-12-12');
    await _until(() => s.downloads.isEmpty);
    expect(s.bars.first.time.isBefore(first), isTrue);
    expect(s.bars.length, greaterThan(before));
    s.dispose();
  });

  test('向前补充的下载失败:显示原因,继续拖动可重试', () async {
    final b = FakeBackend();
    final s = _store(b);
    await s.load();
    b.missing = [(DateTime(2024, 12, 12), DateTime(2025, 12, 11))];
    b.tasks = [_task(21, 'running')];
    b.taskStates[21] = b.tasks.first;
    await s.extend(older: true, urgent: true);
    b.taskStates[21] = _task(21, 'failed', error: '被拒绝');
    await _until(() => s.olderFailed);
    expect(s.olderError, '被拒绝');
    expect(s.downloads, isEmpty);
    expect(s.canLoadOlder, isTrue);
    s.dispose();
  });

  test('切换股票:取消还在下载的旧任务,旧任务的结果被忽略', () async {
    final b = FakeBackend()
      ..missing = [(DateTime(2025, 12, 12), DateTime(2026, 12, 12))]
      ..localOnly = (DateTime(2100), DateTime(2100))
      ..tasks = [_task(31, 'running')];
    b.taskStates[31] = _task(31, 'running');
    final s = _store(b);
    await s.load();
    b.missing = [];
    b.localOnly = null;
    b.tasks = [];
    s.query = '600000';
    await s.load();
    await _until(() => b.deleted.contains(31));
    expect(s.downloads, isEmpty);
    expect(s.status, LoadStatus.ok);
    s.dispose();
  });
}
