import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/chart/indicators.dart';
import 'package:quantlab_frontend/models.dart';

Bar b(int i, double close) => Bar(
  time: DateTime.utc(2026, 1, i + 1),
  open: close,
  high: close,
  low: close,
  close: close,
  volume: 1,
);

void main() {
  test('SMA:不足周期为 null,之后为均值', () {
    final bars = [for (var i = 0; i < 5; i++) b(i, (i + 1) * 1.0)];
    final m = sma(bars, 3);
    expect(m[0], isNull);
    expect(m[1], isNull);
    expect(m[2], closeTo(2.0, 1e-9)); // (1+2+3)/3
    expect(m[4], closeTo(4.0, 1e-9)); // (3+4+5)/3
  });

  test('MACD:足够根数后出现 dif/dea/hist', () {
    final bars = [
      for (var i = 0; i < 40; i++) b(i, 10 + i * 0.1),
    ];
    final m = macd(bars);
    expect(m.last.dif, isNotNull);
    expect(m.last.dea, isNotNull);
    expect(m.last.hist, isNotNull);
  });
}
