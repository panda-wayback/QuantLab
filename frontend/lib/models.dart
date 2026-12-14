const defaultBaseUrl = 'http://127.0.0.1:8000';

/// 去掉首尾空白与结尾的 /;没写协议时补上 http://。
String normalizeBaseUrl(String raw) {
  var url = raw.trim();
  while (url.endsWith('/')) {
    url = url.substring(0, url.length - 1);
  }
  if (url.isNotEmpty && !url.contains('://')) {
    url = 'http://$url';
  }
  return url;
}

String formatDate(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

/// K 线周期。
enum Period {
  day('日K', null),
  m5('5分钟', 5),
  m15('15分钟', 15),
  m30('30分钟', 30),
  m60('60分钟', 60);

  const Period(this.label, this.freq);

  final String label;

  /// 分钟周期;日 K 为 null。
  final int? freq;

  bool get isMinute => freq != null;
}

/// 复权方式。
enum Adjust {
  none('除权', 'none'),
  qfq('前复权', 'qfq'),
  hfq('后复权', 'hfq');

  const Adjust(this.label, this.param);

  final String label;

  /// 后端参数值。
  final String param;
}

class Stock {
  const Stock({required this.symbol, required this.name, this.listDate});

  final String symbol;
  final String name;

  /// 上市日;后端没有给出时为 null。只用于限制可查看的最早日期,不保存到本机。
  final DateTime? listDate;

  factory Stock.fromJson(Map<String, dynamic> json) {
    final raw = json['list_date'];
    return Stock(
      symbol: json['symbol'] as String,
      name: json['name'] as String,
      listDate: raw is String ? DateTime.tryParse(raw) : null,
    );
  }

  Map<String, dynamic> toJson() => {'symbol': symbol, 'name': name};
}

class Bar {
  const Bar({
    required this.time,
    required this.open,
    required this.high,
    required this.low,
    required this.close,
    required this.volume,
  });

  final DateTime time;
  final double open;
  final double high;
  final double low;
  final double close;
  final double volume;

  /// 日 K 用 trade_date(YYYY-MM-DD),分钟 K 用 bar_time(YYYY-MM-DD HH:MM:SS)。
  factory Bar.fromJson(Map<String, dynamic> json) {
    final raw = (json['trade_date'] ?? json['bar_time']) as String;
    return Bar(
      time: DateTime.parse(raw.replaceFirst(' ', 'T')),
      open: (json['open'] as num).toDouble(),
      high: (json['high'] as num).toDouble(),
      low: (json['low'] as num).toDouble(),
      close: (json['close'] as num).toDouble(),
      volume: (json['volume'] as num).toDouble(),
    );
  }
}

/// 一段日期范围(含两端)。
class DateRange {
  const DateRange(this.start, this.end);

  final DateTime start;
  final DateTime end;

  factory DateRange.fromJson(Map<String, dynamic> json) => DateRange(
    DateTime.parse(json['start'] as String),
    DateTime.parse(json['end'] as String),
  );
}

/// 后端的后台下载任务。
class DownloadTask {
  const DownloadTask({
    required this.id,
    required this.symbol,
    required this.dataset,
    required this.start,
    required this.end,
    required this.state,
    required this.done,
    required this.total,
    this.error,
  });

  final int id;
  final String symbol;
  final String dataset;
  final DateTime start;
  final DateTime end;

  /// queued | running | done | failed | cancelled
  final String state;
  final int done;
  final int total;
  final String? error;

  bool get active => state == 'queued' || state == 'running';

  factory DownloadTask.fromJson(Map<String, dynamic> json) => DownloadTask(
    id: json['id'] as int,
    symbol: json['symbol'] as String,
    dataset: json['dataset'] as String,
    start: DateTime.parse(json['start'] as String),
    end: DateTime.parse(json['end'] as String),
    state: json['state'] as String,
    done: json['done'] as int,
    total: json['total'] as int,
    error: json['error'] as String?,
  );
}

/// 读取 K 线的结果:本地已有的 K 线、本地没获取过的范围、为缺失部分提交或复用的下载任务。
class BarsPage {
  const BarsPage(this.bars, this.missing, this.tasks);

  final List<Bar> bars;
  final List<DateRange> missing;
  final List<DownloadTask> tasks;
}
