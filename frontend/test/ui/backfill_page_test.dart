import 'dart:convert';

import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:quantlab_frontend/ui/kline_app.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response _json(Object body, [int code = 200]) => http.Response.bytes(
  utf8.encode(jsonEncode(body)),
  code,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

const _datasets = [
  {'dataset': 'daily', 'label': '日 K 线', 'total': 10, 'done': 6, 'running': 1, 'pending': 3, 'failed': 0},
  {'dataset': 'stock_basic', 'label': '证券基础信息', 'total': 10, 'done': 10, 'running': 0, 'pending': 0, 'failed': 0},
];
const _sources = {
  'baostock': {'cooldown_until': null, 'requests_today': 10, 'refusal_count': 0},
  'akshare': {'cooldown_until': '2026-12-14 12:30:00', 'requests_today': 5, 'refusal_count': 1},
};

class BackfillFixture {
  BackfillFixture({this.stocks, this.failures, this.failStatus = false, this.failed = 0});

  final List<Map<String, Object?>>? stocks;
  final List<Map<String, Object?>>? failures;
  final bool failStatus;
  final int failed;
  final requests = <Uri>[];
  String? lastPauseOrResume;

  Map<String, Object?> get status => {
    'state': 'running', 'total': 100, 'done': 40, 'running': 2, 'pending': 58,
    'failed': failed, 'eta_seconds': 3600, 'retry_at': null,
  };

  MockClient get client => MockClient((req) async {
    requests.add(req.url);
    final path = req.url.path;
    if (path == '/backfill/status') {
      if (failStatus) {
        return http.Response('', 0); // 连接失败:ClientException 由测试直接模拟
      }
      return _json(status);
    }
    if (path == '/backfill/pause') {
      lastPauseOrResume = 'pause';
      return _json({...status, 'state': 'paused'});
    }
    if (path == '/backfill/resume') {
      lastPauseOrResume = 'resume';
      return _json(status);
    }
    if (path == '/backfill/datasets') return _json(_datasets);
    if (path == '/backfill/stocks') {
      final items = stocks ?? [
        {'symbol': '600000.SH', 'name': '浦发银行', 'exchange': 'SH', 'board': '主板', 'list_status': 'L', 'status': 'done', 'done': 3, 'total': 3, 'daily_progress': 1.0},
        {'symbol': '600036.SH', 'name': '招商银行', 'exchange': 'SH', 'board': '主板', 'list_status': 'L', 'status': 'running', 'done': 2, 'total': 5, 'daily_progress': 0.6},
        {'symbol': '600087.SH', 'name': '退市长油', 'exchange': 'SH', 'board': '主板', 'list_status': 'D', 'status': 'failed', 'done': 0, 'total': 3, 'daily_progress': null},
      ];
      return _json({'total': items.length, 'items': items});
    }
    if (path.startsWith('/backfill/stocks/')) {
      final symbol = path.substring('/backfill/stocks/'.length);
      return _json({
        'symbol': symbol, 'name': '浦发银行', 'status': 'done', 'daily_progress': 1.0,
        'units': [
          {'dataset': 'daily', 'state': 'done', 'attempts': 0, 'error': null, 'next_try_at': null},
          {'dataset': 'daily_status', 'state': 'running', 'attempts': 1, 'error': null, 'next_try_at': null},
        ],
      });
    }
    if (path == '/backfill/failures') {
      final items = failures ?? [
        {'dataset': 'daily', 'key': '600087.SH', 'state': 'failed', 'attempts': 3, 'error': '数据源超时', 'next_try_at': null, 'updated_at': '2026-12-14 09:00:00'},
      ];
      return _json({'total': items.length, 'items': items});
    }
    if (path == '/backfill/sources') return _json(_sources);
    if (path == '/backfill/retry') return _json({'retried': 1});
    if (path == '/sync/view') {
      return _json({
        'queue': {
          'queued_user': 1,
          'queued_backfill': 10,
          'running': 1,
          'done_today': 3,
          'failed_today': 0,
        },
        'workers': {
          'baostock': {
            'state': 'normal',
            'cooldown_until': null,
            'requests_today': 10,
            'budget_remaining': 100,
            'claimable': 5,
            'current': {
              'id': 1,
              'source': 'baostock',
              'priority': 'backfill',
              'dataset': 'daily',
              'symbol': '600966.SH',
              'start': '2004-06-08',
              'end': '2024-01-01',
              'state': 'running',
              'error': null,
              'elapsed_seconds': 39,
              'at': '2026-12-16 14:00:00',
            },
          },
        },
        'queued': [
          {
            'id': 2,
            'source': null,
            'priority': 'user',
            'dataset': 'daily',
            'symbol': '600036.SH',
            'start': '2024-01-01',
            'end': '2024-06-01',
            'state': 'queued',
            'error': null,
            'elapsed_seconds': null,
            'at': null,
          },
        ],
        'queued_total': 11,
        'running': [
          {
            'id': 1,
            'source': 'baostock',
            'priority': 'backfill',
            'dataset': 'daily',
            'symbol': '600966.SH',
            'start': '2004-06-08',
            'end': '2024-01-01',
            'state': 'running',
            'error': null,
            'elapsed_seconds': 39,
            'at': '2026-12-16 14:00:00',
          },
        ],
        'recent': [
          {
            'id': 3,
            'source': 'baostock',
            'priority': 'backfill',
            'dataset': 'daily',
            'symbol': '600900.SH',
            'start': '2020-01-01',
            'end': '2024-01-01',
            'state': 'done',
            'error': null,
            'elapsed_seconds': 12,
            'at': '2026-12-16 14:01:00',
          },
        ],
        'failed': [],
      });
    }
    // 兼容旧路径(若仍有调用)
    if (path == '/sync/queue') {
      return _json({
        'queued_user': 1,
        'queued_backfill': 10,
        'running': 1,
        'done_today': 3,
        'failed_today': 0,
      });
    }
    if (path == '/sync/consumers') {
      return _json({
        'baostock': {
          'state': 'normal',
          'cooldown_until': null,
          'requests_today': 10,
          'budget_remaining': 100,
          'claimable': 5,
          'current': null,
        },
      });
    }
    if (path == '/sync/activity') {
      return _json({'total': 0, 'items': []});
    }
    // K 线接口
    if (path == '/stocks') return _json([]);
    if (path.startsWith('/stocks/')) {
      final code = path.substring('/stocks/'.length);
      final digits = code.replaceAll(RegExp(r'[^0-9]'), '');
      final known = {
        '600000': {'symbol': '600000.SH', 'name': '浦发银行', 'list_date': '1999-11-10'},
        '600036': {'symbol': '600036.SH', 'name': '招商银行', 'list_date': '2002-04-09'},
        '600087': {'symbol': '600087.SH', 'name': '退市长油', 'list_date': '1997-07-24'},
      };
      return known.containsKey(digits)
          ? _json(known[digits]!)
          : _json({'detail': '?'}, 404);
    }
    if (path.startsWith('/bars/')) {
      return _json({'bars': [], 'missing': [], 'tasks': []});
    }
    return _json({'detail': '?'}, 404);
  });
}

Future<void> _pump(
  WidgetTester tester,
  BackfillFixture f, {
  Map<String, Object> prefs = const {},
}) async {
  SharedPreferences.setMockInitialValues(prefs);
  tester.view.physicalSize = const Size(1400, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    KlineApp(
      prefs: await SharedPreferences.getInstance(),
      client: f.client,
      now: () => DateTime(2026, 12, 14, 20),
      extendGap: Duration.zero,
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openBackfill(WidgetTester tester) async {
  await tester.tap(find.byKey(const Key('navData')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('工具栏徽标:补全中显示百分比', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await tester.pump(const Duration(milliseconds: 50));
    final badge = tester.widget<Text>(find.byKey(const Key('backfillBadge')));
    expect(badge.data, '40%');
  });

  testWidgets('工具栏徽标:有失败项优先显示 ⚠', (tester) async {
    final f = BackfillFixture(failed: 3);
    await _pump(tester, f);
    await tester.pump(const Duration(milliseconds: 50));
    final badge = tester.widget<Text>(find.byKey(const Key('backfillBadge')));
    expect(badge.data, '⚠');
  });

  testWidgets('补全页:整体进度、各数据集、股票列表(无底栏数据源)', (tester) async {
    final f = BackfillFixture(failed: 3);
    await _pump(tester, f);
    await _openBackfill(tester);
    expect(find.byKey(const Key('hubTabBackfill')), findsOneWidget);
    expect(find.byKey(const Key('hubTabConsumption')), findsOneWidget);
    expect(find.byKey(const Key('backToKline')), findsNothing);
    // 整体进度
    expect(find.text('状态:补全中'), findsOneWidget);
    expect(find.textContaining('预计还需'), findsOneWidget);
    expect(find.textContaining('失败 3 个'), findsOneWidget);
    // 各数据集
    expect(find.text('日 K 线'), findsOneWidget);
    expect(find.text('证券基础信息'), findsOneWidget);
    expect(find.text('✓'), findsWidgets);
    // 股票列表
    expect(find.text('浦发银行'), findsOneWidget);
    expect(find.text('招商银行'), findsOneWidget);
    expect(find.text('✓ 已补完'), findsWidgets);
    expect(find.text('⏳ 补全中'), findsOneWidget);
    expect(find.text('✕ 失败'), findsOneWidget);
    // 数据源已迁到下载监视 Tab
    expect(find.text('baostock 正常'), findsNothing);
  });

  testWidgets('下载监视 Tab:总览立刻有指标格与可点入口,不转圈', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('hubTabConsumption')));
    await tester.pump(); // 一帧即可,不必等下一轮轮询
    expect(find.byKey(const Key('consumptionLoading')), findsNothing);
    expect(find.text('下载监视'), findsWidgets);
    expect(find.text('快捷入口'), findsNothing);
    expect(find.byKey(const Key('consumptionQueue')), findsOneWidget);
    expect(find.text('排队'), findsOneWidget);
    expect(find.text('进行中'), findsOneWidget);
    expect(find.byKey(const Key('consumer-baostock')), findsOneWidget);
    expect(find.text('查看该源执行'), findsOneWidget);
    expect(find.byKey(const Key('monitorLinkTaskList')), findsOneWidget);
    expect(find.byKey(const Key('monitorLinkRecent')), findsOneWidget);
    expect(find.textContaining('排队 ·'), findsOneWidget);
  });

  testWidgets('下载监视:总任务列表=排队+进行中;最近完成独立;单源最近执行', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('hubTabConsumption')));
    await tester.pump();

    // 总任务列表
    await tester.tap(find.byKey(const Key('monitorLinkTaskList')));
    await tester.pump();
    expect(find.text('总任务列表'), findsOneWidget);
    expect(find.textContaining('正在执行'), findsOneWidget);
    expect(find.textContaining('排队中'), findsOneWidget);
    expect(find.byKey(const Key('consumptionTaskList')), findsOneWidget);
    expect(find.byKey(const Key('consumptionQueuedList')), findsOneWidget);
    expect(find.text('600966.SH'), findsOneWidget);
    expect(find.text('600036.SH'), findsOneWidget);
    expect(find.textContaining('还有 10 条'), findsOneWidget);

    // 回总览 → 最近完成
    await tester.tap(find.byKey(const Key('monitorBack')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('monitorLinkRecent')));
    await tester.pump();
    expect(find.text('最近完成'), findsOneWidget);
    expect(find.byKey(const Key('consumptionRecentList')), findsOneWidget);
    expect(find.text('600900.SH'), findsOneWidget);

    // 回总览 → 单源
    await tester.tap(find.byKey(const Key('monitorBack')));
    await tester.pump();
    await tester.tap(find.byKey(const Key('consumer-baostock')));
    await tester.pump();
    expect(find.textContaining('工作源 · baostock'), findsOneWidget);
    expect(find.byKey(const Key('consumptionSourceCurrent')), findsOneWidget);
    expect(find.byKey(const Key('consumptionSourceRecent')), findsOneWidget);
    expect(find.text('最近执行'), findsOneWidget);
  });

  testWidgets('暂停变继续并调用对应接口', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    expect(find.text('暂停'), findsOneWidget);
    await tester.tap(find.byKey(const Key('pauseResume')));
    await tester.pumpAndSettle();
    expect(f.lastPauseOrResume, 'pause');
    expect(find.text('状态:已暂停'), findsOneWidget);
    expect(find.text('继续'), findsOneWidget);
    await tester.tap(find.byKey(const Key('pauseResume')));
    await tester.pumpAndSettle();
    expect(f.lastPauseOrResume, 'resume');
    expect(find.text('状态:补全中'), findsOneWidget);
  });

  testWidgets('重试失败项:全部重试按钮', (tester) async {
    final f = BackfillFixture(failed: 3);
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('retryAll')));
    await tester.pumpAndSettle();
    expect(
      f.requests.where((u) => u.path == '/backfill/retry'),
      isNotEmpty,
    );
  });

  testWidgets('状态/板块过滤与搜索的请求参数正确', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    f.requests.clear();
    await tester.tap(find.byKey(const Key('stockStatusFilter')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('已补完').last);
    await tester.pumpAndSettle();
    expect(
      f.requests.lastWhere((u) => u.path == '/backfill/stocks')
          .queryParameters['status'],
      'done',
    );
  });

  testWidgets('点击股票某行切到行情并打开该股票', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('row_600036.SH')));
    await tester.pumpAndSettle();
    expect(find.text('数据补全'), findsNothing);
    expect(
      tester.widget<Text>(find.byKey(const Key('title'))).data,
      '招商银行 600036.SH',
    );
  });

  testWidgets('点「行情」回到行情且股票不变', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    expect(
      tester.widget<Text>(find.byKey(const Key('title'))).data,
      '浦发银行 600000.SH',
    );
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('navMarket')));
    await tester.pumpAndSettle();
    expect(find.text('数据补全'), findsNothing);
    expect(
      tester.widget<Text>(find.byKey(const Key('title'))).data,
      '浦发银行 600000.SH',
    );
  });

  testWidgets('失败项标签页:列表与单行重试', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('tabFailures')));
    await tester.pumpAndSettle();
    expect(find.text('失败项(1)'), findsOneWidget);
    expect(find.text('600087.SH'), findsOneWidget);
    expect(find.text('数据源超时'), findsOneWidget);
    await tester.tap(find.byKey(const Key('retry_daily_600087.SH')));
    await tester.pumpAndSettle();
    expect(
      f.requests.any((u) => u.path == '/backfill/retry'),
      isTrue,
    );
  });

  testWidgets('失败项为 0:标签页显示「没有失败项」且不带数字', (tester) async {
    final f = BackfillFixture(failures: []);
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.tap(find.byKey(const Key('tabFailures')));
    await tester.pumpAndSettle();
    expect(find.text('没有失败项'), findsOneWidget);
    expect(find.text('失败项(0)'), findsNothing);
  });

  testWidgets('无匹配股票显示提示', (tester) async {
    final f = BackfillFixture(stocks: []);
    await _pump(tester, f);
    await _openBackfill(tester);
    await tester.enterText(find.byKey(const Key('stockKeyword')), '不存在');
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pump();
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('noStocks')), findsOneWidget);
  });

  testWidgets('悬停股票行显示该股票各数据集的完成情况', (tester) async {
    final f = BackfillFixture();
    await _pump(tester, f);
    await _openBackfill(tester);
    final row = find.byKey(const Key('row_600000.SH'));
    expect(row, findsOneWidget);
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: Offset.zero);
    addTearDown(mouse.removePointer);
    await mouse.moveTo(tester.getCenter(row));
    await tester.pumpAndSettle();
    // 悬停后向后端取该股票的详情
    expect(
      f.requests.any((u) => u.path.startsWith('/backfill/stocks/')),
      isTrue,
    );
    expect(find.byType(Tooltip), findsWidgets);
  });

  testWidgets('连不上后端:补全页显示「连不上后端」与重试、去设置', (tester) async {
    // 用连接失败的客户端:所有请求抛 ClientException
    final bad = MockClient((req) async {
      throw http.ClientException('refused');
    });
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(1400, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      KlineApp(
        prefs: await SharedPreferences.getInstance(),
        client: bad,
        now: () => DateTime(2026, 12, 14, 20),
        extendGap: Duration.zero,
      ),
    );
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('navData')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('backfillDisconnected')), findsOneWidget);
    expect(find.text('重试'), findsOneWidget);
    expect(find.text('去设置'), findsOneWidget);
  });
}
