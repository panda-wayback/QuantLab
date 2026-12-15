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

/// 后台补全的整体状态。
class BackfillStatus {
  const BackfillStatus({
    required this.state,
    required this.total,
    required this.done,
    required this.running,
    required this.pending,
    required this.failed,
    this.etaSeconds,
    this.retryAt,
  });

  /// idle | running | paused | cooling | done
  final String state;
  final int total;
  final int done;
  final int running;
  final int pending;
  final int failed; // 含已放弃
  final int? etaSeconds;
  final DateTime? retryAt;

  factory BackfillStatus.fromJson(Map<String, dynamic> json) {
    final raw = json['retry_at'];
    return BackfillStatus(
      state: json['state'] as String,
      total: json['total'] as int,
      done: json['done'] as int,
      running: json['running'] as int,
      pending: json['pending'] as int,
      failed: json['failed'] as int,
      etaSeconds: json['eta_seconds'] as int?,
      retryAt: raw is String ? DateTime.parse(raw.replaceFirst(' ', 'T')) : null,
    );
  }
}

/// 一个数据集的补全进度。
class DatasetProgress {
  const DatasetProgress({
    required this.dataset,
    required this.label,
    required this.total,
    required this.done,
    required this.running,
    required this.pending,
    required this.failed,
  });

  final String dataset;
  final String label;
  final int total;
  final int done;
  final int running;
  final int pending;
  final int failed;

  factory DatasetProgress.fromJson(Map<String, dynamic> json) => DatasetProgress(
    dataset: json['dataset'] as String,
    label: json['label'] as String,
    total: json['total'] as int,
    done: json['done'] as int,
    running: json['running'] as int,
    pending: json['pending'] as int,
    failed: json['failed'] as int,
  );
}

/// 一只股票的补全状态。
class StockProgress {
  const StockProgress({
    required this.symbol,
    required this.name,
    required this.exchange,
    required this.board,
    required this.listStatus,
    required this.status,
    required this.done,
    required this.total,
    this.dailyProgress,
  });

  final String symbol;
  final String name;
  final String exchange;
  final String board;
  final String listStatus;

  /// done | running | queued | failed
  final String status;
  final int done;
  final int total;
  final double? dailyProgress;

  factory StockProgress.fromJson(Map<String, dynamic> json) {
    final p = json['daily_progress'];
    return StockProgress(
      symbol: json['symbol'] as String,
      name: json['name'] as String,
      exchange: json['exchange'] as String,
      board: json['board'] as String,
      listStatus: json['list_status'] as String,
      status: json['status'] as String,
      done: json['done'] as int,
      total: json['total'] as int,
      dailyProgress: p is num ? p.toDouble() : null,
    );
  }
}

/// 股票列表的一页。
class StockPage {
  const StockPage({required this.total, required this.items});

  final int total;
  final List<StockProgress> items;

  factory StockPage.fromJson(Map<String, dynamic> json) => StockPage(
    total: json['total'] as int,
    items: [
      for (final e in json['items'] as List)
        StockProgress.fromJson(e as Map<String, dynamic>),
    ],
  );
}

/// 一个补全单元(数据集 + 对象)。
class UnitInfo {
  const UnitInfo({
    required this.dataset,
    this.key,
    required this.state,
    required this.attempts,
    this.error,
    this.nextTryAt,
    this.updatedAt,
  });

  final String dataset;

  /// 失败项才有;股票详情的 units 里没有。
  final String? key;
  final String state; // pending | running | done | failed | gave_up
  final int attempts;
  final String? error;
  final DateTime? nextTryAt;
  final DateTime? updatedAt;

  factory UnitInfo.fromJson(Map<String, dynamic> json) {
    final n = json['next_try_at'];
    final u = json['updated_at'];
    return UnitInfo(
      dataset: json['dataset'] as String,
      key: json['key'] as String?,
      state: json['state'] as String,
      attempts: json['attempts'] as int,
      error: json['error'] as String?,
      nextTryAt: n is String ? DateTime.parse(n.replaceFirst(' ', 'T')) : null,
      updatedAt: u is String ? DateTime.parse(u.replaceFirst(' ', 'T')) : null,
    );
  }
}

/// 一只股票的补全详情。
class StockDetail {
  const StockDetail({
    required this.symbol,
    required this.name,
    required this.status,
    this.dailyProgress,
    required this.units,
  });

  final String symbol;
  final String name;
  final String status;
  final double? dailyProgress;
  final List<UnitInfo> units;

  factory StockDetail.fromJson(Map<String, dynamic> json) {
    final p = json['daily_progress'];
    return StockDetail(
      symbol: json['symbol'] as String,
      name: json['name'] as String,
      status: json['status'] as String,
      dailyProgress: p is num ? p.toDouble() : null,
      units: [
        for (final e in json['units'] as List)
          UnitInfo.fromJson(e as Map<String, dynamic>),
      ],
    );
  }
}

/// 失败项的一页。
class FailurePage {
  const FailurePage({required this.total, required this.items});

  final int total;
  final List<UnitInfo> items;

  factory FailurePage.fromJson(Map<String, dynamic> json) => FailurePage(
    total: json['total'] as int,
    items: [
      for (final e in json['items'] as List)
        UnitInfo.fromJson(e as Map<String, dynamic>),
    ],
  );
}

/// 一个数据源的当前状态。
class SourceStatus {
  const SourceStatus({
    this.cooldownUntil,
    this.requestsToday = 0,
    this.refusalCount = 0,
  });

  final DateTime? cooldownUntil;
  final int requestsToday;
  final int refusalCount;

  factory SourceStatus.fromJson(Map<String, dynamic> json) {
    final c = json['cooldown_until'];
    return SourceStatus(
      cooldownUntil: c is String ? DateTime.parse(c.replaceFirst(' ', 'T')) : null,
      requestsToday: (json['requests_today'] as num?)?.toInt() ?? 0,
      refusalCount: (json['refusal_count'] as num?)?.toInt() ?? 0,
    );
  }
}
