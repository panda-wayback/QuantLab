import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/chart/chart_math.dart';
import 'package:quantlab_frontend/models.dart';

Bar bar(double o, double c, {double h = 0, double l = 0, double v = 100}) =>
    Bar(
      time: DateTime(2026, 1, 1),
      open: o,
      high: h == 0 ? (o > c ? o : c) : h,
      low: l == 0 ? (o < c ? o : c) : l,
      close: c,
      volume: v,
    );

void main() {
  test('涨跌颜色:收盘不低于开盘为涨(含平盘)', () {
    expect(isUp(bar(10, 11)), isTrue);
    expect(isUp(bar(10, 10)), isTrue);
    expect(isUp(bar(10, 9)), isFalse);
  });

  test('涨跌幅相对前一根收盘价,第一根为 --', () {
    final bars = [bar(10, 10), bar(10, 11), bar(11, 9.9)];
    expect(formatChange(changePct(bars, 0)), '--');
    expect(formatChange(changePct(bars, 1)), '+10.00%');
    expect(formatChange(changePct(bars, 2)), '-10.00%');
  });

  test('成交量简写', () {
    expect(formatVolume(999), '999');
    expect(formatVolume(12345), '1.2万');
    expect(formatVolume(250000000), '2.50亿');
  });

  test('时间格式', () {
    final t = DateTime(2026, 3, 5, 9, 35);
    expect(formatBarTime(t, minute: false), '2026-03-05');
    expect(formatBarTime(t, minute: true), '2026-03-05 09:35');
  });

  test('时间刻度:个数按宽度,首尾包含,不超过 K 线数', () {
    expect(timeTickCount(300, 100), 2);
    expect(timeTickCount(600, 100), 5);
    expect(timeTickCount(2000, 100), 8);
    expect(timeTickCount(600, 3), 3);
    expect(timeTickCount(600, 1), 1);
  });

  test('时间刻度:分钟 K 两行(日期、时间),日 K 一行', () {
    final t = DateTime(2026, 3, 5, 9, 35);
    expect(timeTickLines(t, minute: true), ['2026-03-05', '09:35']);
    expect(timeTickLines(t, minute: false), ['2026-03-05']);
  });

  test('布局:分钟 K 的时间轴比日 K 高,绘图区相应变矮', () {
    final daily = ChartLayout(width: 400, height: 300, bars: [bar(10, 10)]);
    final minute = ChartLayout(
      width: 400,
      height: 300,
      bars: [bar(10, 10)],
      minute: true,
    );
    expect(daily.bottom, 24);
    expect(minute.bottom, 38);
    expect(minute.volumeBottom, closeTo(daily.volumeBottom - 14, 1e-9));
  });

  test('布局:价格越高越靠上,位置与索引互相对应', () {
    final bars = [
      bar(10, 12, h: 13, l: 9),
      bar(12, 11, h: 12, l: 10),
      bar(11, 14, h: 15, l: 11),
    ];
    final layout = ChartLayout(width: 400, height: 300, bars: bars);
    expect(layout.priceY(15) < layout.priceY(9), isTrue);
    expect(layout.priceY(layout.maxPrice), closeTo(layout.priceTop, 1e-9));
    expect(layout.priceY(layout.minPrice), closeTo(layout.priceBottom, 1e-9));
    for (var i = 0; i < bars.length; i++) {
      expect(layout.indexAt(layout.xCenter(i)), i);
    }
    expect(layout.indexAt(0), isNull);
    expect(layout.indexAt(399), isNull);
  });

  test('布局:单根与空数据不出错', () {
    final one = ChartLayout(width: 400, height: 300, bars: [bar(10, 10)]);
    expect(one.maxPrice > one.minPrice, isTrue);
    final none = ChartLayout(width: 400, height: 300, bars: const []);
    expect(none.indexAt(100), isNull);
  });

  group('TimeWindow', () {
    test('默认显示最近 120 根;不足 120 根显示全部', () {
      final w = TimeWindow.initial(300);
      expect((w.from, w.to), (180, 300));
      final small = TimeWindow.initial(50);
      expect((small.from, small.to), (0, 50));
      final none = TimeWindow.initial(0);
      expect((none.from, none.to), (0, 0));
    });

    test('平移不能超出两端', () {
      final w = TimeWindow.initial(300);
      expect(w.pan(-50).from, 130);
      expect(w.pan(-1000).from, 0);
      expect(w.pan(1000).to, 300);
      expect(w.pan(-1000).to, 120);
    });

    test('缩放:根数在 20 到全部之间,锚点位置的 K 线不变', () {
      final w = TimeWindow.initial(300);
      final zin = w.zoom(2, 0.5);
      expect(zin.count, 60);
      expect(zin.start + zin.count / 2, closeTo(w.start + w.count / 2, 1e-9));
      expect(w.zoom(100, 0.5).count, 20);
      expect(w.zoom(0.001, 0.5).count, 300);
      expect(w.zoom(0.001, 0.5).from, 0);
      // 锚点在最右端:最右一根保持不变
      expect(w.zoom(3, 1).to, 300);
      // 锚点在最左端:最左一根保持不变
      expect(w.zoom(3, 0).from, 180);
    });

    test('跳转:左端移到指定一根、宽度不变;不够一个窗口时贴着最右端', () {
      final w = TimeWindow.initial(300);
      final j = w.jumpTo(50);
      expect((j.from, j.to), (50, 170));
      expect(w.jumpTo(250).to, 300);
      expect(w.jumpTo(250).from, 180);
      expect(w.jumpTo(300).to, 300);
      expect(w.jumpTo(0).from, 0);
    });

    test('居中:指定一根放在窗口正中、宽度改为指定根数;靠近两端时贴着该端', () {
      final w = TimeWindow.initial(300);
      final c = w.centerOn(100, 60);
      expect((c.from, c.to), (71, 131)); // 第 100 根在正中
      final left = w.centerOn(5, 120);
      expect((left.from, left.to), (0, 120));
      final right = w.centerOn(299, 120);
      expect((right.from, right.to), (180, 300));
    });

    test('总根数变化后位置和宽度尽量保持', () {
      final w = TimeWindow.initial(300).pan(-50); // 130..250
      final same = w.withTotal(300);
      expect((same.from, same.to), (130, 250));
      final less = w.withTotal(200);
      expect(less.to, 200);
      expect(less.to - less.from, 120);
    });

    test('接近两端:离端点不足两个窗口(且不少于 20 根)就需要补充', () {
      final end = TimeWindow.initial(1000); // 880..1000
      expect(end.nearEnd, isTrue);
      expect(end.nearStart, isFalse);
      expect(end.pan(-500).nearStart, isFalse); // 380..500
      expect(end.pan(-500).nearEnd, isFalse);
      expect(end.pan(-700).nearStart, isTrue); // 180..300,离左端 180 < 240
      expect(end.pan(-700).nearEnd, isFalse);
      expect(end.pan(-1000).nearStart, isTrue);
      expect(TimeWindow.initial(60).nearStart, isTrue);
    });

    test('数据不足 20 根时无法缩放', () {
      final w = TimeWindow.initial(10);
      expect(w.zoom(5, 0.5).count, 10);
      expect(w.zoom(0.2, 0.5).count, 10);
    });
  });
}
