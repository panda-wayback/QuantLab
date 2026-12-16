import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/chart/chart_prefs.dart';
import 'package:quantlab_frontend/models.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  test('mergeBars 按 n 根合成:开首收末高低极值量求和,不足一组丢弃', () {
    final bars = [
      for (var i = 0; i < 7; i++)
        Bar(
          time: DateTime(2024, 1, i + 1),
          open: 10.0 + i,
          high: 12.0 + i,
          low: 9.0 + i,
          close: 11.0 + i,
          volume: 100.0 + i,
        ),
    ];
    final merged = mergeBars(bars, 3);
    expect(merged.length, 2);
    expect(merged[0].open, 10.0);
    expect(merged[0].close, 13.0);
    expect(merged[0].high, 14.0);
    expect(merged[0].low, 9.0);
    expect(merged[0].volume, 303.0);
    expect(merged[0].time, DateTime(2024, 1, 3));
  });

  test('PeriodSpec:3日K 取日K 再合并 3;10分钟取 m5 再合并 2', () {
    final d3 = PeriodSpec(id: 'd3', isMinute: false, size: 3);
    expect(d3.fetchPeriod, Period.day);
    expect(d3.mergeCount, 3);
    expect(d3.label, '3日');
    final m10 = PeriodSpec(id: 'm10', isMinute: true, size: 10);
    expect(m10.fetchPeriod, Period.m5);
    expect(m10.mergeCount, 2);
    expect(m10.label, '10分钟');
  });

  test('ChartPrefs 默认周期与均线可持久化', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final a = ChartPrefs(prefs);
    expect(a.visiblePeriods.map((p) => p.label).toList(), [
      '日K',
      '5分钟',
      '15分钟',
      '30分钟',
      '60分钟',
    ]);
    a.mas.add(MaSpec(id: 'ma60', period: 60));
    a.subCharts.add(SubChartSpec(id: 'macd', type: SubChartType.macd));
    a.save();
    final b = ChartPrefs(prefs);
    expect(b.maPeriods, [5, 10, 20, 60]);
    expect(b.subCharts.map((s) => s.type).toList(), [
      SubChartType.volume,
      SubChartType.macd,
    ]);
  });

  test('周期列表重排后顺序会持久化', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final a = ChartPrefs(prefs);
    final moved = a.periods.removeAt(0);
    a.periods.insert(2, moved);
    a.save();
    final b = ChartPrefs(prefs);
    expect(b.periods.map((p) => p.label).toList(), [
      '5分钟',
      '15分钟',
      '日K',
      '30分钟',
      '60分钟',
    ]);
  });
}
