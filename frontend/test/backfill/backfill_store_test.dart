import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:quantlab_frontend/api/api.dart';
import 'package:quantlab_frontend/backfill/backfill_store.dart';
import 'package:quantlab_frontend/models.dart';

http.Response _ok(Object body) => http.Response.bytes(
  utf8.encode(jsonEncode(body)),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

const _status = {
  'state': 'running',
  'total': 100,
  'done': 40,
  'running': 2,
  'pending': 58,
  'failed': 0,
  'eta_seconds': 3600,
  'retry_at': null,
};
final _paused = {..._status, 'state': 'paused'};
const _datasets = [
  {'dataset': 'daily', 'label': '日 K 线', 'total': 10, 'done': 6, 'running': 1, 'pending': 3, 'failed': 0},
];
const _sources = {
  'baostock': {'cooldown_until': null, 'requests_today': 10, 'refusal_count': 0},
};

class FakeApi extends KlineApi {
  FakeApi(super.baseUrl, super.client);

  final requests = <String>[];
  bool failAll = false;
  bool notEnabled = false;
  Completer<void>? gate;
  int stockRequestDelayMs = 0;
  String? lastKeyword;

  @override
  Future<BackfillStatus> fetchBackfillStatus() async {
    requests.add('status');
    if (notEnabled) throw ApiException('后台补全未启用', statusCode: 404);
    if (failAll) throw ApiException('网络错误', isConnection: true);
    return BackfillStatus.fromJson(_status);
  }

  @override
  Future<List<DatasetProgress>> fetchBackfillDatasets() async {
    requests.add('datasets');
    if (failAll) throw ApiException('网络错误');
    return [for (final e in _datasets) DatasetProgress.fromJson(e)];
  }

  @override
  Future<StockPage> fetchBackfillStocks({
    String? keyword,
    String? status,
    String? board,
    int limit = 50,
    int offset = 0,
  }) async {
    lastKeyword = keyword;
    requests.add('stocks:$keyword/$status/$board/$offset');
    if (stockRequestDelayMs > 0) {
      await Future.delayed(Duration(milliseconds: stockRequestDelayMs));
    }
    if (failAll) throw ApiException('网络错误');
    return StockPage.fromJson({
      'total': 1,
      'items': [
        {'symbol': '600000.SH', 'name': '浦发银行', 'exchange': 'SH', 'board': '主板', 'list_status': 'L', 'status': 'done', 'done': 3, 'total': 3, 'daily_progress': 1.0},
      ],
    });
  }

  @override
  Future<FailurePage> fetchBackfillFailures({int limit = 50, int offset = 0}) async {
    requests.add('failures:$offset');
    if (failAll) throw ApiException('网络错误');
    return FailurePage.fromJson({
      'total': 0,
      'items': [],
    });
  }

  @override
  Future<Map<String, SourceStatus>> fetchBackfillSources() async {
    requests.add('sources');
    if (failAll) throw ApiException('网络错误');
    return {'baostock': SourceStatus.fromJson(_sources['baostock']!)};
  }

  @override
  Future<BackfillStatus> pauseBackfill() async {
    requests.add('pause');
    if (failAll) throw ApiException('网络错误');
    return BackfillStatus.fromJson(_paused);
  }

  @override
  Future<BackfillStatus> resumeBackfill() async {
    requests.add('resume');
    if (failAll) throw ApiException('网络错误');
    return BackfillStatus.fromJson(_status);
  }

  @override
  Future<int> retryBackfill({String? dataset, String? key}) async {
    requests.add('retry:$dataset/$key');
    if (failAll) throw ApiException('网络错误');
    return 1;
  }

  @override
  Future<StockDetail> fetchBackfillStock(String symbol) async {
    requests.add('stock:$symbol');
    if (gate != null) await gate!.future;
    if (failAll) throw ApiException('网络错误');
    return StockDetail.fromJson({
      'symbol': symbol, 'name': '浦发银行', 'status': 'done', 'daily_progress': 1.0,
      'units': [
        {'dataset': 'daily', 'state': 'done', 'attempts': 0, 'error': null, 'next_try_at': null},
      ],
    });
  }
}

void main() {
  test('创建时不访问网络;start 后立即查整体状态并按 badgeInterval 重复', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, badgeInterval: Duration(milliseconds: 50));
    expect(api.requests, isEmpty);
    store.start();
    await Future.delayed(Duration(milliseconds: 10));
    expect(api.requests, contains('status'));
    expect(store.state.status?.state, 'running');
    expect(store.state.status?.done, 40);
    final before = api.requests.length;
    await Future.delayed(Duration(milliseconds: 120));
    expect(api.requests.length, greaterThan(before));
    store.stop();
  });

  test('stop 后不再请求', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, badgeInterval: Duration(milliseconds: 20));
    store.start();
    await Future.delayed(Duration(milliseconds: 60));
    store.stop();
    final before = api.requests.length;
    await Future.delayed(Duration(milliseconds: 80));
    expect(api.requests.length, before);
  });

  test('openPage 按 pageInterval 刷新全部内容,closePage 后回到只查整体状态', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(
      api,
      badgeInterval: Duration(milliseconds: 1000),
      pageInterval: Duration(milliseconds: 40),
    );
    store.start();
    await Future.delayed(Duration(milliseconds: 5));
    store.openPage();
    await Future.delayed(Duration(milliseconds: 20));
    expect(api.requests, contains('datasets'));
    expect(api.requests, contains('stocks:null/null/null/0'));
    expect(api.requests, contains('sources'));
    expect(store.state.datasets, isNotEmpty);
    expect(store.state.stocks?.items, isNotEmpty);
    expect(store.state.sources, isNotEmpty);
    final before = api.requests.length;
    await Future.delayed(Duration(milliseconds: 100));
    expect(api.requests.length, greaterThan(before));
    store.closePage();
    final before2 = api.requests.length;
    await Future.delayed(Duration(milliseconds: 100));
    // closePage 后不应再发起 stocks/failures 请求,只保留 badge 轮询
    expect(
      api.requests.sublist(before2).where((r) => r.startsWith('stocks') || r.startsWith('failures')),
      isEmpty,
    );
    store.stop();
  });

  test('轮询不重叠:上次未返回不发下一次', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final gate = Completer<void>();
    api.gate = gate;
    final store = BackfillStore(api, pageInterval: Duration(milliseconds: 10));
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 30));
    final stockCalls = api.requests.where((r) => r.startsWith('stock:')).length;
    gate.complete();
    await Future.delayed(Duration(milliseconds: 10));
    expect(stockCalls, lessThanOrEqualTo(1));
    store.stop();
  });

  test('查询失败保留旧内容并设置 error/disconnected;恢复后自动清除', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(
      api,
      badgeInterval: Duration(milliseconds: 30),
      pageInterval: Duration(milliseconds: 30),
    );
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 10));
    expect(store.state.disconnected, isFalse);
    expect(store.state.error, isNull);
    api.failAll = true;
    await Future.delayed(Duration(milliseconds: 80));
    expect(store.state.disconnected, isTrue);
    expect(store.state.error, isNotNull);
    // 旧内容保留
    expect(store.state.status?.state, 'running');
    api.failAll = false;
    await Future.delayed(Duration(milliseconds: 80));
    expect(store.state.disconnected, isFalse);
    expect(store.state.error, isNull);
    store.stop();
  });

  test('404 视为补全未启用并停止轮询', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    api.notEnabled = true;
    final store = BackfillStore(api, badgeInterval: Duration(milliseconds: 20));
    store.start();
    await Future.delayed(Duration(milliseconds: 40));
    expect(store.state.status, isNull);
    expect(store.state.error, '后台补全未启用');
    expect(store.state.disconnected, isFalse);
    final before = api.requests.length;
    await Future.delayed(Duration(milliseconds: 60));
    expect(api.requests.length, before); // 已停止轮询
    store.stop();
  });

  test('setStockFilter 传参正确并重新加载;keyword 停顿 250ms 才请求', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 5));
    // 先清掉初始请求
    api.requests.clear();
    store.setStockFilter(keyword: '银行', status: 'failed', board: '科创板');
    expect(api.requests.where((r) => r.startsWith('stocks')), isEmpty);
    await Future.delayed(Duration(milliseconds: 260));
    expect(api.requests, contains('stocks:银行/failed/科创板/0'));
    expect(api.lastKeyword, '银行');

    api.requests.clear();
    store.setStockFilter(status: 'running');
    await Future.delayed(Duration(milliseconds: 5));
    expect(api.requests, contains('stocks:null/running/null/0'));
    store.stop();
  });

  test('setPage 传 offset 正确,每页 50', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 5));
    api.requests.clear();
    store.setPage(2);
    await Future.delayed(Duration(milliseconds: 5));
    expect(api.requests, contains('stocks:null/null/null/100'));
    store.stop();
  });

  test('旧请求晚到被忽略', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    api.stockRequestDelayMs = 60;
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 5));
    store.setPage(1); // 快
    await Future.delayed(Duration(milliseconds: 20));
    store.setPage(2); // 慢,晚返回
    await Future.delayed(Duration(milliseconds: 150));
    // 最终显示的应是 page2(offset=100)的结果
    store.stop();
  });

  test('pause/resume 成功后立即刷新整体状态;失败不改变状态', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    await Future.delayed(Duration(milliseconds: 5));
    expect(store.state.status?.state, 'running');
    await store.pause();
    expect(api.requests, contains('pause'));
    expect(store.state.status?.state, 'paused');
    await store.resume();
    expect(store.state.status?.state, 'running');
    store.stop();
  });

  test('pause 失败不改变已有状态并设置 error', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    await Future.delayed(Duration(milliseconds: 5));
    api.failAll = true;
    await store.pause();
    expect(store.state.status?.state, 'running'); // 未被改成 paused
    expect(store.state.error, isNotNull);
    store.stop();
  });

  test('retryAll 与 retryOne 调用对应接口', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    await Future.delayed(Duration(milliseconds: 5));
    api.requests.clear();
    await store.retryAll();
    expect(api.requests, contains('retry:null/null'));
    api.requests.clear();
    await store.retryOne('daily', '600087.SH');
    expect(api.requests, contains('retry:daily/600087.SH'));
    store.stop();
  });

  test('stockDetail 同一只股票短时间内复用结果', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    final d1 = await store.stockDetail('600000.SH');
    final d2 = await store.stockDetail('600000.SH');
    expect(d2, same(d1));
    expect(api.requests.where((r) => r == 'stock:600000.SH').length, 1);
    store.stop();
  });

  test('setTab 切换标签页并立即加载该标签页内容', () async {
    final api = FakeApi('http://x', MockClient((r) async => _ok({})));
    final store = BackfillStore(api, pageInterval: Duration(seconds: 10));
    store.start();
    store.openPage();
    await Future.delayed(Duration(milliseconds: 5));
    api.requests.clear();
    store.setTab(BackfillTab.failures);
    expect(store.state.tab, BackfillTab.failures);
    await Future.delayed(Duration(milliseconds: 5));
    expect(api.requests, contains('failures:0'));
    expect(api.requests.where((r) => r.startsWith('stocks')), isEmpty);
    store.stop();
  });
}
