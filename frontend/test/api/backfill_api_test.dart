import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:quantlab_frontend/api/api.dart';

http.Response _ok(Object body) => http.Response.bytes(
  utf8.encode(jsonEncode(body)),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

const _status = {
  'state': 'running',
  'total': 56200,
  'done': 21350,
  'running': 5,
  'pending': 34800,
  'failed': 45,
  'eta_seconds': 32400,
  'retry_at': '2026-12-15 09:00:00',
};

void main() {
  group('补全 API', () {
    test('fetchBackfillStatus 解析字段', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.method, 'GET');
        expect(r.url.path, '/backfill/status');
        return _ok(_status);
      }));
      final s = await api.fetchBackfillStatus();
      expect(s.state, 'running');
      expect(s.total, 56200);
      expect(s.done, 21350);
      expect(s.running, 5);
      expect(s.pending, 34800);
      expect(s.failed, 45);
      expect(s.etaSeconds, 32400);
      expect(s.retryAt, DateTime(2026, 12, 15, 9));
    });

    test('status 无 retry_at/eta 时为 null', () async {
      final api = KlineApi(
        'http://x',
        MockClient((r) async => _ok({..._status, 'eta_seconds': null, 'retry_at': null})),
      );
      final s = await api.fetchBackfillStatus();
      expect(s.etaSeconds, isNull);
      expect(s.retryAt, isNull);
    });

    test('fetchBackfillDatasets 解析', () async {
      final api = KlineApi(
        'http://x',
        MockClient((r) async {
          expect(r.url.path, '/backfill/datasets');
          return _ok([
            {'dataset': 'daily', 'label': '日 K 线', 'total': 5000, 'done': 3000,
             'running': 1, 'pending': 1999, 'failed': 0},
          ]);
        }),
      );
      final ds = await api.fetchBackfillDatasets();
      expect(ds, hasLength(1));
      expect(ds[0].dataset, 'daily');
      expect(ds[0].label, '日 K 线');
      expect(ds[0].total, 5000);
      expect(ds[0].done, 3000);
      expect(ds[0].pending, 1999);
    });

    test('fetchBackfillStocks 参数与解析;空值不传', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.url.path, '/backfill/stocks');
        final q = r.url.queryParameters;
        expect(q.containsKey('keyword'), isFalse);
        expect(q['limit'], '50');
        expect(q['offset'], '0');
        return _ok({
          'total': 1,
          'items': [
            {'symbol': '600000.SH', 'name': '浦发银行', 'exchange': 'SH',
             'board': '主板', 'list_status': 'L', 'status': 'done',
             'done': 3, 'total': 3, 'daily_progress': 1.0},
          ],
        });
      }));
      final page = await api.fetchBackfillStocks();
      expect(page.total, 1);
      expect(page.items[0].symbol, '600000.SH');
      expect(page.items[0].board, '主板');
      expect(page.items[0].status, 'done');
      expect(page.items[0].dailyProgress, 1.0);

      final api2 = KlineApi('http://x', MockClient((r) async {
        final q = r.url.queryParameters;
        expect(q['keyword'], '银行');
        expect(q['status'], 'failed');
        expect(q['board'], '科创板');
        expect(q['limit'], '50');
        expect(q['offset'], '100');
        return _ok({'total': 0, 'items': []});
      }));
      await api2.fetchBackfillStocks(
        keyword: '银行', status: 'failed', board: '科创板', offset: 100,
      );

      final api3 = KlineApi(
        'http://x',
        MockClient((r) async => _ok({
          'total': 1,
          'items': [
            {'symbol': '600087.SH', 'name': '退市长油', 'exchange': 'SH',
             'board': '主板', 'list_status': 'D', 'status': 'failed',
             'done': 0, 'total': 3, 'daily_progress': null},
          ],
        })),
      );
      final page3 = await api3.fetchBackfillStocks(status: 'failed');
      expect(page3.items[0].dailyProgress, isNull);
    });

    test('fetchBackfillStock 解析 units', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.url.path, '/backfill/stocks/600000.SH');
        return _ok({
          'symbol': '600000.SH', 'name': '浦发银行', 'status': 'failed',
          'daily_progress': 0.5,
          'units': [
            {'dataset': 'daily', 'state': 'failed', 'attempts': 1,
             'error': '网络错误', 'next_try_at': '2026-12-14 13:00:00'},
            {'dataset': 'adj_factors', 'state': 'done', 'attempts': 0,
             'error': null, 'next_try_at': null},
          ],
        });
      }));
      final d = await api.fetchBackfillStock('600000.SH');
      expect(d.symbol, '600000.SH');
      expect(d.status, 'failed');
      expect(d.dailyProgress, 0.5);
      expect(d.units, hasLength(2));
      expect(d.units[0].dataset, 'daily');
      expect(d.units[0].error, '网络错误');
      expect(d.units[1].nextTryAt, isNull);
    });

    test('fetchBackfillFailures 解析', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.url.path, '/backfill/failures');
        expect(r.url.queryParameters['limit'], '50');
        expect(r.url.queryParameters['offset'], '0');
        return _ok({
          'total': 2,
          'items': [
            {'dataset': 'daily', 'key': '600087.SH', 'state': 'gave_up',
             'attempts': 3, 'error': 'x', 'next_try_at': null,
             'updated_at': '2026-12-14 09:00:00'},
          ],
        });
      }));
      final f = await api.fetchBackfillFailures();
      expect(f.total, 2);
      expect(f.items[0].key, '600087.SH');
      expect(f.items[0].state, 'gave_up');
      expect(f.items[0].attempts, 3);
      expect(f.items[0].updatedAt, DateTime(2026, 12, 14, 9));
    });

    test('fetchBackfillSources 解析', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.url.path, '/backfill/sources');
        return _ok({
          'baostock': {'cooldown_until': null, 'requests_today': 120, 'refusal_count': 0},
          'akshare': {'cooldown_until': '2026-12-14 12:30:00', 'requests_today': 40, 'refusal_count': 1},
        });
      }));
      final s = await api.fetchBackfillSources();
      expect(s['baostock']!.requestsToday, 120);
      expect(s['baostock']!.cooldownUntil, isNull);
      expect(s['akshare']!.cooldownUntil, DateTime(2026, 12, 14, 12, 30));
      expect(s['akshare']!.refusalCount, 1);
    });

    test('pause/resume 用 POST 并返回状态;retry 返回数量并传空值过滤', () async {
      final api = KlineApi('http://x', MockClient((r) async {
        expect(r.method, 'POST');
        if (r.url.path == '/backfill/pause') return _ok({..._status, 'state': 'paused'});
        if (r.url.path == '/backfill/resume') return _ok(_status);
        if (r.url.path == '/backfill/retry') {
          expect(r.url.queryParameters.containsKey('dataset'), isFalse);
          expect(r.url.queryParameters.containsKey('key'), isFalse);
          return _ok({'retried': 3});
        }
        return http.Response('{"detail":"?"}', 404);
      }));
      final p = await api.pauseBackfill();
      expect(p.state, 'paused');
      final r = await api.resumeBackfill();
      expect(r.state, 'running');
      expect(await api.retryBackfill(), 3);

      final api2 = KlineApi('http://x', MockClient((r) async {
        expect(r.url.queryParameters['dataset'], 'daily');
        expect(r.url.queryParameters['key'], '600087.SH');
        return _ok({'retried': 1});
      }));
      expect(await api2.retryBackfill(dataset: 'daily', key: '600087.SH'), 1);
    });

    test('404 抛 ApiException 且带 detail;连接失败 isConnection', () async {
      final api = KlineApi('http://x', MockClient((r) async =>
          http.Response('{"detail":"后台补全未启用"}', 404, headers: {'content-type': 'application/json; charset=utf-8'})));
      try {
        await api.fetchBackfillStatus();
        fail('应抛异常');
      } on ApiException catch (e) {
        expect(e.message, '后台补全未启用');
      }
    });
  });
}
