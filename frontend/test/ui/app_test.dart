import 'dart:async';
import 'dart:convert';

import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:quantlab_frontend/chart/chart_math.dart';
import 'package:quantlab_frontend/chart/kline_chart.dart';
import 'package:quantlab_frontend/ui/kline_app.dart';
import 'package:shared_preferences/shared_preferences.dart';

final _now = DateTime(2026, 12, 12, 20);

const _stocks = [
  {'symbol': '600000.SH', 'name': '浦发银行'},
  {'symbol': '000001.SZ', 'name': '平安银行'},
  {'symbol': '601988.SH', 'name': '中国银行'},
];

String _dateOf(int i) => DateTime.utc(
  2026,
  12,
  1,
).add(Duration(days: i)).toIso8601String().substring(0, 10);

String _bars({int n = 3}) => jsonEncode([
  for (var i = 0; i < n; i++)
    {
      'trade_date': _dateOf(i),
      'open': 10.0 + i,
      'high': 12.0 + i,
      'low': 9.0 + i,
      'close': 11.0 + i,
      'volume': 12345.0 * (i + 1),
    },
]);

http.Response _json(String body, [int code = 200]) => http.Response.bytes(
  utf8.encode(body),
  code,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

class Fixture {
  Fixture(this.handler);

  final FutureOr<http.Response> Function(http.Request) handler;
  final requests = <Uri>[];

  /// 旧的测试处理器仍返回 K 线数组;这里按后端的新格式包成 {bars, missing, tasks}。
  /// 处理器已经返回对象(以 { 开头)或不是 200 的响应原样放行。
  MockClient get client => MockClient((req) async {
    requests.add(req.url);
    final resp = await handler(req);
    if (req.url.path.startsWith('/bars/') && resp.statusCode == 200) {
      final body = utf8.decode(resp.bodyBytes);
      if (body.trimLeft().startsWith('[')) {
        return _json('{"bars":$body,"missing":[],"tasks":[]}');
      }
    }
    return resp;
  });

  Iterable<Uri> get searches => requests.where((u) => u.path == '/stocks');
}

Map<String, String>? _stockByCode(String code) {
  final digits = code.replaceAll(RegExp(r'[^0-9]'), '');
  for (final s in _stocks) {
    if (s['symbol']!.startsWith(digits)) {
      return s.map((k, v) => MapEntry(k, v));
    }
  }
  return null;
}

http.Response _ok(http.Request r, {int n = 3}) {
  if (r.url.path == '/stocks') {
    final kw = r.url.queryParameters['keyword'] ?? '';
    final found = _stocks
        .where((s) => s['symbol']!.contains(kw) || s['name']!.contains(kw))
        .toList();
    return _json(jsonEncode(found));
  }
  if (r.url.path.startsWith('/stocks/')) {
    final s = _stockByCode(r.url.pathSegments.last);
    return s == null ? _json('{"detail":"股票不存在"}', 404) : _json(jsonEncode(s));
  }
  if (r.url.path == '/backfill/status') {
    return _json(jsonEncode({
      'state': 'running', 'total': 0, 'done': 0, 'running': 0,
      'pending': 0, 'failed': 0, 'eta_seconds': null, 'retry_at': null,
    }));
  }
  if (r.url.path.startsWith('/backfill/')) {
    // 补全页的其它接口在专门的测试里提供,这里默认空数据
    if (r.url.path == '/backfill/datasets') return _json('[]');
    if (r.url.path == '/backfill/stocks') {
      return _json(jsonEncode({'total': 0, 'items': []}));
    }
    if (r.url.path == '/backfill/failures') {
      return _json(jsonEncode({'total': 0, 'items': []}));
    }
    if (r.url.path == '/backfill/sources') return _json('{}');
    return _json('{"detail":"?"}', 404);
  }
  return _json(_bars(n: n));
}

late SharedPreferences _prefs;

Future<void> _pump(
  WidgetTester tester,
  Fixture f, {
  Map<String, Object> prefs = const {},
}) async {
  SharedPreferences.setMockInitialValues(prefs);
  _prefs = await SharedPreferences.getInstance();
  tester.view.physicalSize = const Size(1200, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    KlineApp(
      prefs: _prefs,
      client: f.client,
      now: () => _now,
      extendGap: Duration.zero,
    ),
  );
  await tester.pumpAndSettle();
}

String _detail(WidgetTester tester) => tester
    .widget<Text>(find.byKey(const Key('detail')))
    .textSpan!
    .toPlainText();

String _title(WidgetTester tester) =>
    tester.widget<Text>(find.byKey(const Key('title'))).data!;

/// 在搜索框输入并等待防抖后的候选出现。
Future<void> _type(WidgetTester tester, String text) async {
  await tester.enterText(find.byKey(const Key('searchField')), text);
  await tester.pump(const Duration(milliseconds: 300));
  await tester.pump();
}

Finder _suggestion(String name) => find.descendant(
  of: find.byKey(const Key('suggestions')),
  matching: find.text(name),
);

Future<void> _submit(WidgetTester tester) async {
  await tester.testTextInput.receiveAction(TextInputAction.done);
  await tester.pumpAndSettle();
}

void main() {
  group('加载与设置', () {
    testWidgets('默认请求 600000 日K 前复权,只取最近 1 年,显示名称与图表', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      final daily = f.requests.firstWhere((u) => u.path == '/bars/daily');
      expect(daily.host, '127.0.0.1');
      expect(daily.port, 8000);
      expect(daily.queryParameters, {
        'symbol': '600000.SH',
        'start': '2025-12-12',
        'adjust': 'qfq',
        'fetch': 'background',
      });
      expect(f.requests.any((u) => u.path == '/stocks/600000'), isTrue);
      expect(_title(tester), '浦发银行 600000.SH');
      expect(find.byType(KlineChart), findsOneWidget);
      expect(find.byKey(const Key('error')), findsNothing);
      expect(find.byKey(const Key('loading')), findsNothing);
    });

    testWidgets('已保存的 API 地址启动时被使用', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f, prefs: {'apiBaseUrl': 'http://10.0.0.5:9000'});
      expect(f.requests, isNotEmpty);
      expect(
        f.requests.every((u) => u.host == '10.0.0.5' && u.port == 9000),
        isTrue,
      );
    });

    testWidgets('在设置里改地址并保存:新地址被保存并用于请求;空地址不生效', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await tester.tap(find.byKey(const Key('navSettings')));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<TextField>(find.byKey(const Key('settingsApiField')))
            .controller!
            .text,
        'http://127.0.0.1:8000',
      );

      await tester.enterText(find.byKey(const Key('settingsApiField')), '  ');
      await tester.tap(find.byKey(const Key('settingsSave')));
      await tester.pumpAndSettle();
      expect(find.text('API 地址不能为空'), findsOneWidget);
      expect(_prefs.getString('apiBaseUrl'), isNull);

      f.requests.clear();
      await tester.enterText(
        find.byKey(const Key('settingsApiField')),
        '10.0.0.5:9000/',
      );
      await tester.tap(find.byKey(const Key('settingsSave')));
      await tester.pumpAndSettle();
      expect(_prefs.getString('apiBaseUrl'), 'http://10.0.0.5:9000');
      expect(f.requests, isNotEmpty);
      expect(
        f.requests.every((u) => u.host == '10.0.0.5' && u.port == 9000),
        isTrue,
      );
    });

    testWidgets('切换周期与复权会重新请求', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      f.requests.clear();
      await tester.tap(find.text('5分钟'));
      await tester.pumpAndSettle();
      final minute = f.requests.firstWhere((u) => u.path == '/bars/minute');
      expect(minute.queryParameters['freq'], '5');
      expect(minute.queryParameters['limit'], '20000');
      expect(minute.queryParameters['start'], '2026-11-02');
      expect(minute.queryParameters.containsKey('end'), isFalse);

      f.requests.clear();
      await tester.tap(find.text('后复权'));
      await tester.pumpAndSettle();
      final hfq = f.requests.firstWhere((u) => u.path == '/bars/minute');
      expect(hfq.queryParameters['adjust'], 'hfq');

      f.requests.clear();
      await tester.tap(find.text('日K'));
      await tester.pumpAndSettle();
      expect(f.requests.any((u) => u.path == '/bars/daily'), isTrue);
    });

    testWidgets('空数据显示暂无数据', (tester) async {
      final f = Fixture(
        (r) => r.url.path.startsWith('/bars/') ? _json('[]') : _ok(r),
      );
      await _pump(tester, f);
      expect(find.text('暂无数据'), findsOneWidget);
    });

    for (final c in [
      (400, '{"detail":"股票代码格式错误"}', '股票代码格式错误'),
      (404, '{"detail":"股票不存在: 999999"}', '股票不存在: 999999'),
      (502, '{"detail":"数据源不可用"}', '数据源不可用'),
    ]) {
      testWidgets('${c.$1} 显示后端 detail,点重试可恢复', (tester) async {
        var fail = true;
        final f = Fixture((r) => fail ? _json(c.$2, c.$1) : _ok(r));
        await _pump(tester, f);
        expect(find.text(c.$3), findsOneWidget);
        expect(find.text('去设置'), findsNothing);
        fail = false;
        await tester.tap(find.text('重试'));
        await tester.pumpAndSettle();
        expect(_title(tester), '浦发银行 600000.SH');
        expect(find.byKey(const Key('error')), findsNothing);
      });
    }

    testWidgets('连接失败提示无法连接后端 <地址>,可去设置', (tester) async {
      final f = Fixture((r) => throw http.ClientException('refused'));
      await _pump(tester, f);
      expect(find.text('无法连接后端 http://127.0.0.1:8000'), findsOneWidget);
      await tester.tap(find.text('去设置'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('settingsApiField')), findsOneWidget);
    });

    testWidgets('快速切换股票时只显示最后一次操作的结果', (tester) async {
      final slow = Completer<http.Response>();
      var first = true;
      final f = Fixture((r) {
        if (r.url.path == '/bars/daily' &&
            r.url.queryParameters['symbol'] == '600000' &&
            first) {
          first = false;
          return slow.future; // 启动时的请求卡住
        }
        return _ok(r);
      });
      await _pump(tester, f);
      await tester.enterText(find.byKey(const Key('searchField')), '000001');
      await _submit(tester);
      expect(_title(tester), '平安银行 000001.SZ');
      slow.complete(_json(_bars(n: 1)));
      await tester.pumpAndSettle();
      expect(_title(tester), '平安银行 000001.SZ');
      expect(_title(tester), isNot('浦发银行 600000.SH'));
    });

    testWidgets('搜索框为空时回车不发请求', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await tester.enterText(find.byKey(const Key('searchField')), '  ');
      await tester.pump(const Duration(milliseconds: 300));
      f.requests.clear();
      await _submit(tester);
      expect(f.requests, isEmpty);
    });
  });

  group('搜索', () {
    testWidgets('输入后出现候选,点击候选切换股票', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await _type(tester, '平安');
      expect(f.searches, hasLength(1));
      expect(f.searches.first.queryParameters, {
        'keyword': '平安',
        'status': 'L',
        'limit': '8',
      });
      expect(_suggestion('平安银行'), findsOneWidget);
      expect(_suggestion('浦发银行'), findsNothing);

      f.requests.clear();
      await tester.tap(_suggestion('平安银行'));
      await tester.pumpAndSettle();
      expect(f.requests.any((u) => u.path == '/stocks/000001.SZ'), isTrue);
      expect(_title(tester), '平安银行 000001.SZ');
      expect(find.byKey(const Key('suggestions')), findsNothing);
    });

    testWidgets('回车选中第一条候选', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await _type(tester, '银行');
      f.requests.clear();
      await _submit(tester);
      expect(f.requests.any((u) => u.path == '/stocks/600000.SH'), isTrue);
    });

    testWidgets('↑/↓ 在候选中移动,Esc 关闭候选', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await _type(tester, '银行');
      await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
      await tester.pump();
      f.requests.clear();
      await _submit(tester);
      expect(f.requests.any((u) => u.path == '/stocks/000001.SZ'), isTrue);

      await _type(tester, '银行');
      expect(find.byKey(const Key('suggestions')), findsOneWidget);
      await tester.sendKeyEvent(LogicalKeyboardKey.escape);
      await tester.pump();
      expect(find.byKey(const Key('suggestions')), findsNothing);
    });

    testWidgets('无匹配显示「无匹配股票」', (tester) async {
      await _pump(tester, Fixture(_ok));
      await _type(tester, '不存在');
      expect(find.text('无匹配股票'), findsOneWidget);
    });

    testWidgets('候选请求失败不影响页面', (tester) async {
      final f = Fixture(
        (r) =>
            r.url.path == '/stocks' ? _json('{"detail":"boom"}', 502) : _ok(r),
      );
      await _pump(tester, f);
      await _type(tester, '平安');
      expect(find.byKey(const Key('suggestions')), findsNothing);
      expect(find.byKey(const Key('error')), findsNothing);
      expect(_title(tester), '浦发银行 600000.SH');
    });

    testWidgets('较早的候选结果晚于较新的返回时被忽略', (tester) async {
      final slow = Completer<http.Response>();
      final f = Fixture((r) {
        if (r.url.path == '/stocks' &&
            r.url.queryParameters['keyword'] == '平') {
          return slow.future;
        }
        return _ok(r);
      });
      await _pump(tester, f);
      await _type(tester, '平');
      await _type(tester, '浦发');
      expect(_suggestion('浦发银行'), findsOneWidget);
      slow.complete(_json(jsonEncode([_stocks[1]])));
      await tester.pump();
      expect(_suggestion('浦发银行'), findsOneWidget);
      expect(_suggestion('平安银行'), findsNothing);
    });

    testWidgets('没有候选时回车,按输入当代码直接查询', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await tester.enterText(find.byKey(const Key('searchField')), 'sh.600000');
      f.requests.clear();
      await _submit(tester);
      expect(f.requests.any((u) => u.path == '/stocks/sh.600000'), isTrue);
      expect(f.requests.any((u) => u.path == '/bars/daily'), isTrue);
    });

    testWidgets('输入中文名后立刻回车:按名称搜索并打开,不当代码提交', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await tester.enterText(find.byKey(const Key('searchField')), '中国银行');
      f.requests.clear();
      // 不等防抖,直接回车(复现候选未到就提交)
      await _submit(tester);
      expect(
        f.requests.any((u) => u.path == '/stocks/%E4%B8%AD%E5%9B%BD%E9%93%B6%E8%A1%8C'),
        isFalse,
        reason: '中文名不能当 /stocks/{symbol} 提交',
      );
      expect(
        f.requests.any((u) => u.path == '/stocks/中国银行'),
        isFalse,
      );
      expect(
        f.searches.any((u) => u.queryParameters['keyword'] == '中国银行'),
        isTrue,
      );
      expect(f.requests.any((u) => u.path == '/stocks/601988.SH'), isTrue);
      expect(_title(tester), '中国银行 601988.SH');
    });

    testWidgets('点击候选切换股票后再次回车,不会把「名称 代码」当成代码提交', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      await _type(tester, '平安');
      await tester.tap(_suggestion('平安银行'));
      await tester.pumpAndSettle();
      expect(_title(tester), '平安银行 000001.SZ');

      f.requests.clear();
      await tester.tap(find.byKey(const Key('searchField')));
      await tester.pump();
      await _submit(tester);
      expect(f.requests, isEmpty);
      expect(find.byKey(const Key('error')), findsNothing);
      expect(_title(tester), '平安银行 000001.SZ');
    });
  });

  group('列表工作台·最近', () {
    List<String> recentNames() {
      final raw = _prefs.getString('stockPools');
      if (raw == null) return const [];
      final lists = jsonDecode(raw) as List;
      for (final item in lists) {
        final m = item as Map<String, dynamic>;
        if (m['id'] == 'recent') {
          return [
            for (final s in (m['members'] as List))
              (s as Map)['name'] as String,
          ];
        }
      }
      return const [];
    }

    testWidgets('加载成功记入最近;点最近列表切换不改顺序;搜索再查看会置顶', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      expect(recentNames(), ['浦发银行']);

      await tester.enterText(find.byKey(const Key('searchField')), '000001');
      await _submit(tester);
      expect(recentNames(), ['平安银行', '浦发银行']);

      await tester.tap(find.byKey(const Key('poolTree-recent')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('poolRow-600000.SH')));
      await tester.pumpAndSettle();
      expect(recentNames(), ['平安银行', '浦发银行']);
      expect(_title(tester), '浦发银行 600000.SH');

      await tester.enterText(find.byKey(const Key('searchField')), '000001');
      await _submit(tester);
      await tester.enterText(find.byKey(const Key('searchField')), '600000');
      await _submit(tester);
      expect(recentNames(), ['浦发银行', '平安银行']);
    });

    testWidgets('无 K 线也记入最近,方便列表操作', (tester) async {
      final f = Fixture(
        (r) => r.url.path.startsWith('/bars/') ? _json('[]') : _ok(r),
      );
      await _pump(tester, f);
      expect(recentNames(), ['浦发银行']);
    });

    testWidgets('失败的不记入最近', (tester) async {
      final f = Fixture((r) => _json('{"detail":"x"}', 502));
      await _pump(tester, f);
      expect(recentNames(), isEmpty);
    });

    testWidgets('最近最多 10 只', (tester) async {
      final seeded = [
        for (var i = 0; i < 10; i++)
          jsonEncode({'symbol': '60100$i.SH', 'name': '股票$i'}),
      ];
      await _pump(tester, Fixture(_ok), prefs: {'recentStocks': seeded});
      final names = recentNames();
      expect(names, hasLength(10));
      expect(names.first, '浦发银行');
    });

    testWidgets('收起列表后可展开;重启后最近仍在', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      expect(find.byKey(const Key('poolCurrentTitle')), findsOneWidget);
      await tester.tap(find.byKey(const Key('poolCollapse')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('poolCurrentTitle')), findsNothing);
      await tester.tap(find.byKey(const Key('poolExpand')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('poolCurrentTitle')), findsOneWidget);

      await tester.pumpWidget(const SizedBox());
      await tester.pumpWidget(
        KlineApp(
          prefs: _prefs,
          client: f.client,
          now: () => _now,
          extendGap: Duration.zero,
        ),
      );
      await tester.pumpAndSettle();
      expect(recentNames(), ['浦发银行']);
      await tester.tap(find.byKey(const Key('poolTree-recent')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('poolRow-600000.SH')), findsOneWidget);
    });
  });

  group('悬停', () {
    testWidgets('信息行显示最新一根;悬停显示该根,第一根涨跌幅为 --,离开后回到最新一根', (tester) async {
      final f = Fixture(_ok);
      await _pump(tester, f);
      expect(_detail(tester), contains('2026-12-03'));
      expect(_detail(tester), contains('涨跌幅 +8.33%'));

      final rect = tester.getRect(find.byType(KlineChart));
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: Offset.zero);
      addTearDown(mouse.removePointer);
      await mouse.moveTo(Offset(rect.left + 10, rect.center.dy));
      await tester.pump();
      expect(_detail(tester), contains('2026-12-01'));
      expect(_detail(tester), contains('涨跌幅 --'));
      expect(_detail(tester), contains('开 10.00'));

      await mouse.moveTo(Offset(rect.right - 65, rect.center.dy));
      await tester.pump();
      final text = _detail(tester);
      expect(text, contains('2026-12-03'));
      expect(text, contains('开 12.00'));
      expect(text, contains('收 13.00'));
      expect(text, contains('量 3.7万'));

      await mouse.moveTo(Offset.zero);
      await tester.pump();
      expect(_detail(tester), contains('2026-12-03'));
    });
  });

  group('拖动与缩放', () {
    // 300 根,默认窗口显示最近 120 根,即下标 180..299
    http.Response big(http.Request r) => _ok(r, n: 300);

    Future<TestGesture> setup(WidgetTester tester, Fixture f) async {
      await _pump(tester, f);
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: Offset.zero);
      addTearDown(mouse.removePointer);
      return mouse;
    }

    Rect chartRect(WidgetTester tester) =>
        tester.getRect(find.byType(KlineChart));

    /// 悬停在最左或最右一根上,读信息行里的日期。
    Future<String> edge(
      WidgetTester tester,
      TestGesture mouse, {
      required bool left,
    }) async {
      final r = chartRect(tester);
      await mouse.moveTo(Offset.zero);
      await tester.pump();
      await mouse.moveTo(
        Offset(left ? r.left + 10 : r.right - 65, r.center.dy),
      );
      await tester.pump();
      return _detail(tester).substring(0, 10);
    }

    Future<void> wheel(WidgetTester tester, Offset at, double dy) async {
      final pointer = TestPointer(9, PointerDeviceKind.mouse);
      await tester.sendEventToBinding(pointer.hover(at));
      await tester.sendEventToBinding(pointer.scroll(Offset(0, dy)));
      await tester.pump();
    }

    testWidgets('默认窗口是最近 120 根,向右拖动看更早的数据,到头后不再变化', (tester) async {
      final mouse = await setup(tester, Fixture(big));
      expect(await edge(tester, mouse, left: true), _dateOf(180));
      expect(await edge(tester, mouse, left: false), _dateOf(299));

      await tester.drag(find.byType(KlineChart), const Offset(300, 0));
      await tester.pump();
      final moved = await edge(tester, mouse, left: true);
      expect(moved.compareTo(_dateOf(180)) < 0, isTrue);
      expect(moved.compareTo(_dateOf(100)) > 0, isTrue);

      await tester.drag(find.byType(KlineChart), const Offset(5000, 0));
      await tester.pump();
      expect(await edge(tester, mouse, left: true), _dateOf(0));

      await tester.drag(find.byType(KlineChart), const Offset(-9000, 0));
      await tester.pump();
      expect(await edge(tester, mouse, left: false), _dateOf(299));
      expect(await edge(tester, mouse, left: true), _dateOf(180));
    });

    testWidgets('滚轮放大到 20 根、缩小到全部后不再变化', (tester) async {
      final f = Fixture(big);
      final mouse = await setup(tester, f);
      final r = chartRect(tester);
      final center = Offset(
        r.left + ChartLayout.left + ChartLayout.plotWidthOf(r.width) / 2,
        r.center.dy,
      );
      f.requests.clear();

      await wheel(tester, center, -3000);
      expect(await edge(tester, mouse, left: true), _dateOf(230));
      expect(await edge(tester, mouse, left: false), _dateOf(249));

      expect(f.requests, isEmpty, reason: '窗口不在边缘时缩放不应触发网络请求');

      await wheel(tester, center, 3000);
      expect(await edge(tester, mouse, left: true), _dateOf(0));
      expect(await edge(tester, mouse, left: false), _dateOf(299));
    });

    testWidgets('以鼠标位置为中心缩放:鼠标在最右端时,最新一根保持在最右', (tester) async {
      final mouse = await setup(tester, Fixture(big));
      final r = chartRect(tester);
      await wheel(tester, Offset(r.right - 66, r.center.dy), -3000);
      expect(await edge(tester, mouse, left: false), _dateOf(299));
      expect(await edge(tester, mouse, left: true), _dateOf(280));
    });

    testWidgets('键盘 ←/→ 平移,↑/↓ 缩放', (tester) async {
      final mouse = await setup(tester, Fixture(big));
      await tester.tapAt(chartRect(tester).center); // 获得焦点
      await tester.pump();
      for (var i = 0; i < 5; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowLeft);
      }
      await tester.pump();
      expect(await edge(tester, mouse, left: true), _dateOf(150));
      for (var i = 0; i < 5; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.arrowRight);
      }
      await tester.pump();
      expect(await edge(tester, mouse, left: true), _dateOf(180));
      await tester.sendKeyEvent(LogicalKeyboardKey.arrowUp);
      await tester.pump();
      final zoomed = await edge(tester, mouse, left: true);
      expect(zoomed.compareTo(_dateOf(180)) > 0, isTrue);
      await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
      await tester.pump();
      expect(await edge(tester, mouse, left: true), _dateOf(180));
    });

    testWidgets('切换周期:以当前窗口正中的时间为中心,不回到最右端', (tester) async {
      final mouse = await setup(tester, Fixture(big));
      await tester.drag(find.byType(KlineChart), const Offset(5000, 0));
      await tester.pump();
      expect(await edge(tester, mouse, left: true), _dateOf(0));
      await tester.tap(find.text('5分钟'));
      await tester.pumpAndSettle();
      // 原窗口 0..119 的正中在第 59 根;新数据相同,窗口仍在最左端
      expect(await edge(tester, mouse, left: true), _dateOf(0));
      expect(await edge(tester, mouse, left: false), _dateOf(119));
    });

    testWidgets('切换周期:窗口位置取窗口正中,宽度保持', (tester) async {
      final mouse = await setup(tester, Fixture(big));
      await tester.drag(find.byType(KlineChart), const Offset(300, 0));
      await tester.pump();
      final left = await edge(tester, mouse, left: true);
      final right = await edge(tester, mouse, left: false);
      await tester.tap(find.text('15分钟'));
      await tester.pumpAndSettle();
      final l2 = await edge(tester, mouse, left: true);
      final r2 = await edge(tester, mouse, left: false);
      expect(
        (DateTime.parse(l2).difference(DateTime.parse(left))).inDays.abs(),
        lessThanOrEqualTo(1),
      );
      expect(
        (DateTime.parse(r2).difference(DateTime.parse(right))).inDays.abs(),
        lessThanOrEqualTo(1),
      );
    });

    testWidgets('切换复权:不转圈,请求同一范围,窗口位置和宽度保持不变', (tester) async {
      final f = Fixture(big);
      final mouse = await setup(tester, f);
      await tester.drag(find.byType(KlineChart), const Offset(300, 0));
      await tester.pump();
      final left = await edge(tester, mouse, left: true);
      final right = await edge(tester, mouse, left: false);
      expect(left, isNot(_dateOf(180)));

      f.requests.clear();
      await tester.tap(find.text('后复权'));
      await tester.pump();
      expect(find.byKey(const Key('loading')), findsNothing);
      expect(find.byType(KlineChart), findsOneWidget);
      await tester.pumpAndSettle();
      final daily = f.requests.firstWhere((u) => u.path == '/bars/daily');
      expect(daily.queryParameters['adjust'], 'hfq');
      // 预加载可能已向前补过几段:起点不晚于初始起点,终点不传
      expect(
        daily.queryParameters['start']!.compareTo('2025-12-12') <= 0,
        isTrue,
      );
      expect(daily.queryParameters.containsKey('end'), isFalse);
      expect(await edge(tester, mouse, left: true), left);
      expect(await edge(tester, mouse, left: false), right);
    });

    testWidgets('跳转:按年份把该年第一根放到最左端;年份从数据源最早年份起,只加载该年起一小段', (tester) async {
      final start = DateTime.utc(2023, 1, 1);
      final f = Fixture((r) {
        if (r.url.path != '/bars/daily') return _ok(r);
        return _json(
          jsonEncode([
            for (var i = 0; i < 1000; i++)
              {
                'trade_date': start
                    .add(Duration(days: i))
                    .toIso8601String()
                    .substring(0, 10),
                'open': 10.0,
                'high': 12.0,
                'low': 9.0,
                'close': 11.0,
                'volume': 1000.0,
              },
          ]),
        );
      });
      final mouse = await setup(tester, f);
      Future<void> jump(int year) async {
        await tester.tap(find.byKey(const Key('jumpButton')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(Key('year-$year')));
        await tester.pumpAndSettle();
      }

      await tester.tap(find.byKey(const Key('jumpButton')));
      await tester.pumpAndSettle();
      for (final y in [2005, 2006, 2025, 2026]) {
        expect(find.byKey(Key('year-$y')), findsOneWidget);
      }
      expect(find.byKey(const Key('year-2004')), findsNothing);
      expect(find.byKey(const Key('year-2027')), findsNothing);
      f.requests.clear();
      await tester.tap(find.byKey(const Key('year-2025')));
      await tester.pumpAndSettle();
      // 该年不在已加载的这一段里:从该年起只取一年
      final q = f.requests.firstWhere((u) => u.path == '/bars/daily');
      expect(q.queryParameters['start'], '2025-01-01');
      expect(q.queryParameters['end'], '2026-01-01');
      expect(await edge(tester, mouse, left: true), '2025-01-01');

      await jump(2024);
      expect(await edge(tester, mouse, left: true), '2024-01-01');
      await jump(2023);
      expect(await edge(tester, mouse, left: true), '2023-01-01');

      // 数据结束于 2025-09-26:跳到 2026 时窗口贴着最右端
      await jump(2026);
      expect(await edge(tester, mouse, left: false), '2025-09-26');
    });

    testWidgets('加载中不能跳转:按钮不可用', (tester) async {
      final gate = Completer<http.Response>();
      final f = Fixture((r) => gate.future);
      SharedPreferences.setMockInitialValues({});
      _prefs = await SharedPreferences.getInstance();
      await tester.pumpWidget(
        KlineApp(
          prefs: _prefs,
          client: f.client,
          now: () => _now,
          extendGap: Duration.zero,
        ),
      );
      await tester.pump();
      final button = tester.widget<TextButton>(
        find.byKey(const Key('jumpButton')),
      );
      expect(button.onPressed, isNull);
      gate.complete(_json('{"detail":"x"}', 404));
      await tester.pumpAndSettle();
    });
  });

  group('小段按需加载', () {
    // 假后端:按请求的 start/end 返回每天一段数据(日 K 每天 1 根,分钟 K 每天 30 根);
    // 没有 end 时取到最近已收盘交易日 2026-12-11。
    String two(int n) => n.toString().padLeft(2, '0');
    String ymd(DateTime d) => '${d.year}-${two(d.month)}-${two(d.day)}';
    final latest = DateTime.utc(2026, 12, 11);

    http.Response ranged(http.Request r, {String? listDate}) {
      final path = r.url.path;
      if (path == '/stocks/600000' && listDate != null) {
        return _json(
          jsonEncode({
            'symbol': '600000.SH',
            'name': '浦发银行',
            'list_date': listDate,
          }),
        );
      }
      if (!path.startsWith('/bars/')) return _ok(r);
      final q = r.url.queryParameters;
      final start = DateTime.parse('${q['start']}T00:00:00Z');
      final end = q['end'] == null
          ? latest
          : DateTime.parse('${q['end']}T00:00:00Z');
      final bars = <Map<String, Object>>[];
      for (var d = start; !d.isAfter(end); d = d.add(const Duration(days: 1))) {
        if (path == '/bars/daily') {
          bars.add({
            'trade_date': ymd(d),
            'open': 10.0,
            'high': 12.0,
            'low': 9.0,
            'close': 11.0,
            'volume': 1000.0,
          });
        } else {
          for (var k = 0; k < 30; k++) {
            final m = 35 + k * 5;
            bars.add({
              'bar_time': '${ymd(d)} ${two(9 + m ~/ 60)}:${two(m % 60)}:00',
              'open': 10.0,
              'high': 11.0,
              'low': 9.0,
              'close': 10.5,
              'volume': 1000.0,
            });
          }
        }
      }
      return _json(jsonEncode(bars));
    }

    Future<void> settle(WidgetTester tester) async {
      for (var i = 0; i < 12; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
    }

    Future<void> pumpApp(
      WidgetTester tester,
      Fixture f, {
      Duration gap = Duration.zero,
      Duration fast = Duration.zero,
    }) async {
      SharedPreferences.setMockInitialValues({});
      _prefs = await SharedPreferences.getInstance();
      tester.view.physicalSize = const Size(1200, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        KlineApp(
          prefs: _prefs,
          client: f.client,
          now: () => _now,
          extendGap: gap,
          extendFast: fast,
        ),
      );
      await settle(tester);
    }

    Future<TestGesture> mouseOf(WidgetTester tester) async {
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: Offset.zero);
      addTearDown(mouse.removePointer);
      return mouse;
    }

    Future<String> leftDate(WidgetTester tester, TestGesture mouse) async {
      final r = tester.getRect(find.byType(KlineChart));
      await mouse.moveTo(Offset.zero);
      await tester.pump();
      await mouse.moveTo(Offset(r.left + 10, r.center.dy));
      await tester.pump();
      return _detail(tester).substring(0, 10);
    }

    Future<String> rightDate(WidgetTester tester, TestGesture mouse) async {
      final r = tester.getRect(find.byType(KlineChart));
      await mouse.moveTo(Offset.zero);
      await tester.pump();
      await mouse.moveTo(Offset(r.right - 65, r.center.dy));
      await tester.pump();
      return _detail(tester).substring(0, 10);
    }

    Iterable<Uri> bars(Fixture f, String kind) =>
        f.requests.where((u) => u.path == '/bars/$kind');

    /// 切到 5 分钟:以日 K 窗口正中(2026-10-12)为中心取前后各 30 天。
    Future<void> toMinute(WidgetTester tester) async {
      await tester.tap(find.text('5分钟'));
      await settle(tester);
    }

    testWidgets('日K打开只取最近 1 年;分钟K以窗口正中为中心只取前后各 1 个月', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      final daily = bars(f, 'daily').toList();
      expect(daily, hasLength(1));
      expect(daily.first.queryParameters['start'], '2025-12-12');
      expect(daily.first.queryParameters.containsKey('end'), isFalse);

      f.requests.clear();
      await toMinute(tester);
      final minute = bars(f, 'minute').toList();
      expect(minute, hasLength(1));
      expect(minute.first.queryParameters['start'], '2026-09-12');
      expect(minute.first.queryParameters['end'], '2026-11-11');
      expect(minute.first.queryParameters['symbol'], '600000.SH');
    });

    testWidgets('向前补充:拖到最左端再补 60 天,补充中显示提示,窗口内的 K 线不跳动', (tester) async {
      // 第一次补充卡住,便于观察补充前后窗口
      final gate = Completer<http.Response>();
      var first = false;
      final g = Fixture((r) {
        if (first &&
            r.url.path == '/bars/minute' &&
            r.url.queryParameters['end'] != null) {
          first = false;
          return gate.future;
        }
        return ranged(r);
      });
      await pumpApp(tester, g);
      await toMinute(tester);
      first = true;
      final mouse = await mouseOf(tester);
      g.requests.clear();

      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await tester.pump();
      final before = await leftDate(tester, mouse);
      expect(before, '2026-09-12');
      expect(find.byKey(const Key('olderHint')), findsOneWidget);
      expect(find.text('加载更早数据…'), findsOneWidget);
      final older = bars(g, 'minute').toList();
      expect(older, hasLength(1));
      expect(older.first.queryParameters['start'], '2026-07-14');
      expect(older.first.queryParameters['end'], '2026-09-11');

      gate.complete(ranged(http.Request('GET', older.first)));
      await settle(tester);
      expect(find.byKey(const Key('olderHint')), findsNothing);
      expect(await leftDate(tester, mouse), before, reason: '补充后窗口内的 K 线位置不变');

      await tester.drag(find.byType(KlineChart), const Offset(3000, 0));
      await tester.pump();
      expect(
        (await leftDate(tester, mouse)).compareTo('2026-09-12') < 0,
        isTrue,
        reason: '窗口里能看到补充进来的更早数据',
      );
    });

    testWidgets('向后补充:拖到最右端取后面一段,取到最近交易日后不再请求', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      await toMinute(tester);
      final mouse = await mouseOf(tester);
      f.requests.clear();

      await tester.drag(find.byType(KlineChart), const Offset(-9000, 0));
      await settle(tester);
      final newer = bars(f, 'minute').toList();
      expect(newer, hasLength(1));
      expect(newer.first.queryParameters['start'], '2026-11-12');
      expect(
        newer.first.queryParameters.containsKey('end'),
        isFalse,
        reason: '后面一段已到今天,取到最近已收盘交易日',
      );
      await tester.drag(find.byType(KlineChart), const Offset(-30000, 0));
      await tester.pump();
      expect(await rightDate(tester, mouse), '2026-12-11');

      await tester.drag(find.byType(KlineChart), const Offset(-9000, 0));
      await settle(tester);
      expect(bars(f, 'minute'), hasLength(1), reason: '已到最新,不再请求');
    });

    testWidgets('到了数据源最早日期(上市日)后不再向前请求', (tester) async {
      final f = Fixture((r) => ranged(r, listDate: '2026-08-20'));
      await pumpApp(tester, f);
      await toMinute(tester);
      final mouse = await mouseOf(tester);
      // 中心一段 2026-09-12 起;先补 60 天 → 夹到上市日 2026-08-20
      f.requests.clear();
      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester);
      final older = bars(f, 'minute').toList();
      expect(older, hasLength(1));
      expect(older.first.queryParameters['start'], '2026-08-20');
      expect(older.first.queryParameters['end'], '2026-09-14');

      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester);
      expect(bars(f, 'minute'), hasLength(1), reason: '已到最早,不再请求');
      expect(await leftDate(tester, mouse), '2026-08-20');

      await tester.tap(find.byKey(const Key('jumpButton')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('year-2026')), findsOneWidget);
      expect(find.byKey(const Key('year-2025')), findsNothing);
    });

    testWidgets('补充失败显示提示且不自动重试,继续拖动才重试', (tester) async {
      var fail = false;
      final f = Fixture((r) {
        if (fail &&
            r.url.path == '/bars/minute' &&
            r.url.queryParameters['end'] != null) {
          return _json('{"detail":"数据源不可用"}', 502);
        }
        return ranged(r);
      });
      await pumpApp(tester, f);
      await toMinute(tester);
      fail = true;
      f.requests.clear();

      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester);
      expect(find.text('更早数据加载失败,继续向左拖动可重试'), findsOneWidget);
      final count = bars(f, 'minute').length;
      await tester.pump(const Duration(seconds: 2));
      expect(bars(f, 'minute').length, count, reason: '失败后不自动重试');
      expect(find.byKey(const Key('error')), findsNothing, reason: '不影响已有数据');

      fail = false;
      await tester.drag(find.byType(KlineChart), const Offset(900, 0));
      await settle(tester);
      expect(bars(f, 'minute').length, count + 1);
      expect(find.byKey(const Key('olderHint')), findsNothing);
    });

    testWidgets('两次补充之间至少间隔 extendGap', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f, gap: const Duration(seconds: 2));
      await tester.tap(find.text('5分钟'));
      await settle(tester);
      f.requests.clear();

      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester);
      expect(bars(f, 'minute'), hasLength(1));
      await tester.drag(find.byType(KlineChart), const Offset(30000, 0));
      await tester.pump(const Duration(milliseconds: 500));
      expect(bars(f, 'minute'), hasLength(1), reason: '等待期内不请求');
      await tester.pump(const Duration(seconds: 2));
      await settle(tester);
      expect(bars(f, 'minute'), hasLength(2), reason: '等待期结束后继续补充');
      await tester.pump(const Duration(seconds: 3));
    });

    testWidgets('补充很快返回(命中本地数据)时不等待,可连续补充', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(
        tester,
        f,
        gap: const Duration(seconds: 2),
        fast: const Duration(seconds: 5),
      );
      await tester.tap(find.text('5分钟'));
      await settle(tester);
      f.requests.clear();

      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester);
      await tester.drag(find.byType(KlineChart), const Offset(30000, 0));
      await tester.pump(const Duration(milliseconds: 100));
      await settle(tester);
      expect(
        bars(f, 'minute').length,
        greaterThanOrEqualTo(2),
        reason: '无需等待 extendGap 就继续补充',
      );
    });

    testWidgets('补充进行中切换周期,旧的补充结果被忽略', (tester) async {
      final gate = Completer<http.Response>();
      var gated = false;
      final f = Fixture((r) {
        if (gated &&
            r.url.path == '/bars/minute' &&
            r.url.queryParameters['freq'] == '5' &&
            r.url.queryParameters['end'] != null) {
          gated = false;
          return gate.future;
        }
        return ranged(r);
      });
      await pumpApp(tester, f);
      await toMinute(tester);
      gated = true;
      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await tester.pump();
      expect(find.byKey(const Key('olderHint')), findsOneWidget);

      await tester.tap(find.text('15分钟'));
      await settle(tester);
      final mouse = await mouseOf(tester);
      final left = await leftDate(tester, mouse);

      gate.complete(
        ranged(
          http.Request(
            'GET',
            Uri.parse(
              'http://x/bars/minute?start=2026-01-01&end=2026-01-31&freq=5',
            ),
          ),
        ),
      );
      await settle(tester);
      expect(await leftDate(tester, mouse), left, reason: '旧周期的补充结果不应混入新数据');
      expect(find.byKey(const Key('olderHint')), findsNothing);
    });

    testWidgets('切换复权:按已加载的范围重取,窗口位置不变,不转圈', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      await toMinute(tester);
      final mouse = await mouseOf(tester);
      await tester.drag(find.byType(KlineChart), const Offset(9000, 0));
      await settle(tester); // 向前补充了一段:已加载 2026-07-14 ~ 2026-11-11
      await tester.drag(find.byType(KlineChart), const Offset(1500, 0));
      await tester.pump();
      final left = await leftDate(tester, mouse);

      f.requests.clear();
      await tester.tap(find.text('后复权'));
      await tester.pump();
      expect(find.byKey(const Key('loading')), findsNothing);
      await settle(tester);
      final reload = bars(f, 'minute').toList();
      expect(reload, hasLength(1));
      expect(reload.first.queryParameters['adjust'], 'hfq');
      expect(reload.first.queryParameters['start'], '2026-07-14');
      expect(reload.first.queryParameters['end'], '2026-11-11');
      expect(await leftDate(tester, mouse), left);
    });

    testWidgets('跳转年份:不在已加载范围时从该年起只取一小段;在范围内直接移动', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      await toMinute(tester);
      final mouse = await mouseOf(tester);

      await tester.tap(find.byKey(const Key('jumpButton')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('year-2020')), findsOneWidget);
      expect(find.byKey(const Key('year-2019')), findsNothing);
      f.requests.clear();
      await tester.tap(find.byKey(const Key('year-2025')));
      await settle(tester);
      final q = bars(f, 'minute').toList();
      expect(q.first.queryParameters['start'], '2025-01-01');
      expect(q.first.queryParameters['end'], '2025-03-02');
      expect(await leftDate(tester, mouse), '2025-01-01');
    });

    testWidgets('跳转年份:该年在已加载的范围内时直接移动,不请求', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      final mouse = await mouseOf(tester);
      f.requests.clear();
      await tester.tap(find.byKey(const Key('jumpButton')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('year-2026')));
      await settle(tester);
      // 窗口贴近左端时按常规向前补一段,但不会为跳转重新加载 2026 年
      expect(bars(f, 'daily').map((u) => u.queryParameters['end']), [
        '2025-12-11',
      ]);
      expect(await leftDate(tester, mouse), '2026-01-01');
    });

    testWidgets('点选一根作为中心:再点同一根取消;切换周期用选中的时间作中心', (tester) async {
      final f = Fixture(ranged);
      await pumpApp(tester, f);
      final r = tester.getRect(find.byType(KlineChart));
      // 点最左一根:日 K 窗口 245..364,最左根是 2025-12-12 + 245 天 = 2026-08-14
      final spot = Offset(r.left + 10, r.center.dy);
      await tester.tapAt(spot);
      await tester.pump();

      f.requests.clear();
      await toMinute(tester);
      var minute = bars(f, 'minute').first;
      expect(minute.queryParameters['start'], '2026-07-15');
      expect(minute.queryParameters['end'], '2026-09-13');

      // 切换后选择取消:回日K时以窗口正中为中心(不再是之前选的)
      await tester.tap(find.text('日K'));
      await settle(tester);
      final mouse = await mouseOf(tester);
      expect(
        (await leftDate(tester, mouse)).compareTo('2026-08-14') < 0,
        isTrue,
      );

      // 点两次同一根 = 取消选择;之后用移动后的窗口正中作中心
      await tester.tapAt(spot);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tapAt(spot);
      await tester.pump(const Duration(milliseconds: 400));
      await tester.drag(find.byType(KlineChart), const Offset(300, 0));
      await tester.pump();
      f.requests.clear();
      await toMinute(tester);
      minute = bars(f, 'minute').first;
      expect(minute.queryParameters['start'], isNot('2026-07-15'));
    });
  });

  group('后台下载', () {
    Map<String, Object?> task(String state, {int done = 0, String? error}) => {
      'id': 5,
      'symbol': '600000.SH',
      'dataset': 'daily',
      'start': '2025-12-12',
      'end': '2026-12-12',
      'state': state,
      'done': done,
      'total': 3,
      'error': error,
    };

    Future<void> pumpDownload(WidgetTester tester, Fixture f) async {
      SharedPreferences.setMockInitialValues({});
      _prefs = await SharedPreferences.getInstance();
      tester.view.physicalSize = const Size(1200, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        KlineApp(
          prefs: _prefs,
          client: f.client,
          now: () => _now,
          extendGap: Duration.zero,
          pollInterval: const Duration(milliseconds: 20),
        ),
      );
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 30));
      }
    }

    testWidgets('本地没有数据:显示下载进度,可取消;下载好后出现图', (tester) async {
      var state = task('running');
      var haveData = false;
      final deleted = <String>[];
      final f = Fixture((r) {
        if (r.url.path.startsWith('/sync/tasks/')) {
          if (r.method == 'DELETE') deleted.add(r.url.path);
          return _json(jsonEncode(state));
        }
        if (r.url.path == '/bars/daily') {
          final bars = haveData ? jsonDecode(_bars(n: 3)) : [];
          return _json(
            jsonEncode({
              'bars': bars,
              'missing': haveData
                  ? []
                  : [
                      {'start': '2025-12-12', 'end': '2026-12-12'},
                    ],
              'tasks': haveData ? [] : [task('running')],
            }),
          );
        }
        return _ok(r);
      });
      await pumpDownload(tester, f);
      expect(find.byKey(const Key('downloading')), findsOneWidget);
      expect(find.textContaining('2025-12-12'), findsWidgets);
      expect(find.byType(KlineChart), findsNothing);

      state = task('running', done: 1);
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.textContaining('(1/3)'), findsOneWidget);

      await tester.tap(find.byKey(const Key('cancelDownload')));
      await tester.pump();
      expect(deleted, ['/sync/tasks/5']);

      haveData = true;
      state = task('done', done: 3);
      for (var i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 30));
      }
      expect(find.byType(KlineChart), findsOneWidget);
      expect(find.byKey(const Key('downloading')), findsNothing);
    });

    testWidgets('下载失败:显示原因和重试', (tester) async {
      final f = Fixture((r) {
        if (r.url.path.startsWith('/sync/tasks/')) {
          return _json(jsonEncode(task('failed', error: '数据源拒绝访问')));
        }
        if (r.url.path == '/bars/daily') {
          return _json(
            jsonEncode({
              'bars': [],
              'missing': [
                {'start': '2025-12-12', 'end': '2026-12-12'},
              ],
              'tasks': [task('running')],
            }),
          );
        }
        return _ok(r);
      });
      await pumpDownload(tester, f);
      expect(find.textContaining('数据源拒绝访问'), findsOneWidget);
      expect(find.text('重试'), findsOneWidget);
      expect(find.byKey(const Key('downloading')), findsNothing);
    });
  });
}
