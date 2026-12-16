import '../models.dart';

/// 简单移动平均;不足 [period] 根时对应位置为 null。
List<double?> sma(List<Bar> bars, int period) {
  if (period <= 0) return List<double?>.filled(bars.length, null);
  final out = List<double?>.filled(bars.length, null);
  var sum = 0.0;
  for (var i = 0; i < bars.length; i++) {
    sum += bars[i].close;
    if (i >= period) sum -= bars[i - period].close;
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

class MacdPoint {
  const MacdPoint({this.dif, this.dea, this.hist});

  final double? dif;
  final double? dea;
  final double? hist;
}

/// MACD(12,26,9);前期不足时字段为 null。
List<MacdPoint> macd(
  List<Bar> bars, {
  int fast = 12,
  int slow = 26,
  int signal = 9,
}) {
  final emaFast = _ema(bars, fast);
  final emaSlow = _ema(bars, slow);
  final dif = List<double?>.generate(bars.length, (i) {
    final a = emaFast[i];
    final b = emaSlow[i];
    if (a == null || b == null) return null;
    return a - b;
  });
  final dea = _emaOf(dif, signal);
  return [
    for (var i = 0; i < bars.length; i++)
      MacdPoint(
        dif: dif[i],
        dea: dea[i],
        hist: (dif[i] != null && dea[i] != null) ? dif[i]! - dea[i]! : null,
      ),
  ];
}

List<double?> _ema(List<Bar> bars, int period) {
  final out = List<double?>.filled(bars.length, null);
  if (bars.isEmpty || period <= 0) return out;
  final k = 2 / (period + 1);
  double? prev;
  for (var i = 0; i < bars.length; i++) {
    final c = bars[i].close;
    if (i < period - 1) {
      continue;
    }
    if (i == period - 1) {
      var sum = 0.0;
      for (var j = 0; j < period; j++) {
        sum += bars[j].close;
      }
      prev = sum / period;
      out[i] = prev;
      continue;
    }
    prev = c * k + prev! * (1 - k);
    out[i] = prev;
  }
  return out;
}

List<double?> _emaOf(List<double?> series, int period) {
  final out = List<double?>.filled(series.length, null);
  if (period <= 0) return out;
  final k = 2 / (period + 1);
  double? prev;
  var seeded = false;
  final buf = <double>[];
  for (var i = 0; i < series.length; i++) {
    final v = series[i];
    if (v == null) continue;
    if (!seeded) {
      buf.add(v);
      if (buf.length < period) continue;
      prev = buf.reduce((a, b) => a + b) / period;
      out[i] = prev;
      seeded = true;
      continue;
    }
    prev = v * k + prev! * (1 - k);
    out[i] = prev;
  }
  return out;
}
