import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../models.dart';

/// 用户自定义的一根周期(工具条上的一档)。
class PeriodSpec {
  PeriodSpec({
    required this.id,
    required this.isMinute,
    required this.size,
    this.visible = true,
  });

  final String id;
  final bool isMinute;

  /// 日K:1=日K,3=3日K;分钟:5=5分。
  int size;
  bool visible;

  String get label {
    if (isMinute) return '${size}分钟';
    return size <= 1 ? '日K' : '${size}日';
  }

  /// 向后端请求时用的基础周期。
  Period get fetchPeriod {
    if (!isMinute) return Period.day;
    switch (size) {
      case 5:
        return Period.m5;
      case 15:
        return Period.m15;
      case 30:
        return Period.m30;
      case 60:
        return Period.m60;
      default:
        return Period.m5;
    }
  }

  /// 在 fetchPeriod 结果上再合并多少根;1 表示不再合并。
  int get mergeCount {
    if (!isMinute) return size < 1 ? 1 : size;
    if (size == 5 || size == 15 || size == 30 || size == 60) return 1;
    if (size % 5 == 0 && size > 5) return size ~/ 5;
    return 1;
  }

  Map<String, dynamic> toJson() => {
    'id': id,
    'isMinute': isMinute,
    'size': size,
    'visible': visible,
  };

  factory PeriodSpec.fromJson(Map<String, dynamic> j) => PeriodSpec(
    id: j['id'] as String,
    isMinute: j['isMinute'] as bool? ?? false,
    size: (j['size'] as num?)?.toInt() ?? 1,
    visible: j['visible'] as bool? ?? true,
  );
}

class MaSpec {
  MaSpec({required this.id, required this.period});

  final String id;
  int period;

  Map<String, dynamic> toJson() => {'id': id, 'period': period};

  factory MaSpec.fromJson(Map<String, dynamic> j) => MaSpec(
    id: j['id'] as String,
    period: (j['period'] as num?)?.toInt() ?? 5,
  );
}

enum SubChartType { volume, macd }

class SubChartSpec {
  SubChartSpec({required this.id, required this.type});

  final String id;
  SubChartType type;

  String get label => switch (type) {
    SubChartType.volume => 'VOL',
    SubChartType.macd => 'MACD',
  };

  Map<String, dynamic> toJson() => {'id': id, 'type': type.name};

  factory SubChartSpec.fromJson(Map<String, dynamic> j) {
    final name = j['type'] as String? ?? 'volume';
    final type = SubChartType.values.firstWhere(
      (t) => t.name == name,
      orElse: () => SubChartType.volume,
    );
    return SubChartSpec(id: j['id'] as String, type: type);
  }
}

/// 图表周期/均线/附图配置(本机)。
class ChartPrefs {
  ChartPrefs(this._prefs) {
    _load();
  }

  final SharedPreferences _prefs;
  static const _key = 'chartPrefs';

  late List<PeriodSpec> periods;
  late String selectedPeriodId;
  late bool maEnabled;
  late List<MaSpec> mas;
  late List<SubChartSpec> subCharts;

  List<PeriodSpec> get visiblePeriods => [
    for (final p in periods)
      if (p.visible) p,
  ];

  PeriodSpec get selectedPeriod {
    for (final p in periods) {
      if (p.id == selectedPeriodId) return p;
    }
    return periods.first;
  }

  List<int> get maPeriods => maEnabled
      ? [for (final m in mas) if (m.period > 0) m.period]
      : const [];

  void selectPeriod(String id) {
    if (periods.every((p) => p.id != id)) return;
    selectedPeriodId = id;
    save();
  }

  void save() {
    _prefs.setString(
      _key,
      jsonEncode({
        'periods': [for (final p in periods) p.toJson()],
        'selectedPeriodId': selectedPeriodId,
        'maEnabled': maEnabled,
        'mas': [for (final m in mas) m.toJson()],
        'subCharts': [for (final s in subCharts) s.toJson()],
      }),
    );
  }

  void _load() {
    final raw = _prefs.getString(_key);
    if (raw != null && raw.isNotEmpty) {
      try {
        final j = jsonDecode(raw) as Map<String, dynamic>;
        periods = [
          for (final e in (j['periods'] as List? ?? const []))
            PeriodSpec.fromJson(Map<String, dynamic>.from(e as Map)),
        ];
        selectedPeriodId = j['selectedPeriodId'] as String? ?? '';
        maEnabled = j['maEnabled'] as bool? ?? true;
        mas = [
          for (final e in (j['mas'] as List? ?? const []))
            MaSpec.fromJson(Map<String, dynamic>.from(e as Map)),
        ];
        subCharts = [
          for (final e in (j['subCharts'] as List? ?? const []))
            SubChartSpec.fromJson(Map<String, dynamic>.from(e as Map)),
        ];
      } catch (_) {
        _defaults();
      }
    } else {
      _defaults();
    }
    if (periods.isEmpty) _defaults();
    if (selectedPeriodId.isEmpty ||
        periods.every((p) => p.id != selectedPeriodId)) {
      selectedPeriodId = periods.first.id;
    }
    if (mas.isEmpty) {
      mas = [
        MaSpec(id: 'ma5', period: 5),
        MaSpec(id: 'ma10', period: 10),
        MaSpec(id: 'ma20', period: 20),
      ];
    }
    if (subCharts.isEmpty) {
      subCharts = [SubChartSpec(id: 'vol', type: SubChartType.volume)];
    }
  }

  void _defaults() {
    periods = [
      PeriodSpec(id: 'd1', isMinute: false, size: 1),
      PeriodSpec(id: 'm5', isMinute: true, size: 5),
      PeriodSpec(id: 'm15', isMinute: true, size: 15),
      PeriodSpec(id: 'm30', isMinute: true, size: 30),
      PeriodSpec(id: 'm60', isMinute: true, size: 60),
    ];
    selectedPeriodId = 'd1';
    maEnabled = true;
    mas = [
      MaSpec(id: 'ma5', period: 5),
      MaSpec(id: 'ma10', period: 10),
      MaSpec(id: 'ma20', period: 20),
    ];
    subCharts = [SubChartSpec(id: 'vol', type: SubChartType.volume)];
  }
}

/// 把连续 [n] 根合成一根(开首、收末、高低极值、量求和)。
List<Bar> mergeBars(List<Bar> bars, int n) {
  if (n <= 1 || bars.isEmpty) return bars;
  final out = <Bar>[];
  for (var i = 0; i < bars.length; i += n) {
    final end = (i + n > bars.length) ? bars.length : i + n;
    // 最后一组不足 n 根则丢弃(与分钟合成习惯一致)
    if (end - i < n) break;
    final chunk = bars.sublist(i, end);
    var high = chunk.first.high;
    var low = chunk.first.low;
    var vol = 0.0;
    for (final b in chunk) {
      if (b.high > high) high = b.high;
      if (b.low < low) low = b.low;
      vol += b.volume;
    }
    out.add(
      Bar(
        time: chunk.last.time,
        open: chunk.first.open,
        high: high,
        low: low,
        close: chunk.last.close,
        volume: vol,
      ),
    );
  }
  return out;
}
