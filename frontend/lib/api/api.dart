import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../models.dart';

/// 分钟 K 一次请求的上限(后端 limit 的最大值)。
const minuteLimit = 20000;

/// 展示给用户的错误。
class ApiException implements Exception {
  ApiException(this.message, {this.isConnection = false, this.statusCode});

  final String message;

  /// 是否为无法连接后端(此时界面提供「去设置」)。
  final bool isConnection;

  /// HTTP 状态码;不是 HTTP 错误(连接失败、超时等)时为 null。
  final int? statusCode;

  @override
  String toString() => message;
}

class KlineApi {
  KlineApi(String baseUrl, this._client) : baseUrl = normalizeBaseUrl(baseUrl);

  final String baseUrl;
  final http.Client _client;

  Future<Stock> fetchStock(String symbol) async {
    final json = await _get('/stocks/${Uri.encodeComponent(symbol)}');
    return Stock.fromJson(json as Map<String, dynamic>);
  }

  /// 按代码或名称搜索上市中的股票,最多 [limit] 条。
  Future<List<Stock>> searchStocks(String keyword, {int limit = 8}) async {
    final json = await _get('/stocks', {
      'keyword': keyword,
      'status': 'L',
      'limit': '$limit',
    });
    return (json as List)
        .map((e) => Stock.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// 取 [start]~[end](含)的 K 线;[end] 为空时取到最近已收盘交易日。
  /// [fetch]:none 只读本地;background 缺的部分提交后台下载;wait 等补齐。
  /// 分钟 K 一次超过上限时用 offset 分页取完。
  Future<BarsPage> fetchBars({
    required String symbol,
    required Period period,
    required Adjust adjust,
    required DateTime start,
    DateTime? end,
    String fetch = 'background',
  }) async {
    final all = <Bar>[];
    var missing = <DateRange>[];
    var tasks = <DownloadTask>[];
    for (var offset = 0; ; offset += minuteLimit) {
      final query = <String, String>{
        'symbol': symbol,
        'start': formatDate(start),
        'end': ?(end == null ? null : formatDate(end)),
        'adjust': adjust.param,
        'fetch': fetch,
        if (period.isMinute) 'freq': '${period.freq}',
        if (period.isMinute) 'limit': '$minuteLimit',
        if (offset > 0) 'offset': '$offset',
      };
      final path = period.isMinute ? '/bars/minute' : '/bars/daily';
      final json = await _get(path, query) as Map<String, dynamic>;
      final page = (json['bars'] as List)
          .map((e) => Bar.fromJson(e as Map<String, dynamic>))
          .toList();
      if (offset == 0) {
        missing = [
          for (final m in json['missing'] as List)
            DateRange.fromJson(m as Map<String, dynamic>),
        ];
        tasks = [
          for (final t in json['tasks'] as List)
            DownloadTask.fromJson(t as Map<String, dynamic>),
        ];
      }
      all.addAll(page);
      if (!period.isMinute || page.length < minuteLimit) {
        return BarsPage(all, missing, tasks);
      }
    }
  }

  Future<DownloadTask> fetchTask(int id) async {
    final json = await _get('/sync/tasks/$id');
    return DownloadTask.fromJson(json as Map<String, dynamic>);
  }

  /// 取消下载任务:排队中立即取消,进行中取完当前一小段即停。
  Future<DownloadTask> cancelTask(int id) async {
    final json = await _get('/sync/tasks/$id', null, 'DELETE');
    return DownloadTask.fromJson(json as Map<String, dynamic>);
  }

  // ---- 后台补全 ----

  Future<BackfillStatus> fetchBackfillStatus() async {
    final json = await _get('/backfill/status');
    return BackfillStatus.fromJson(json as Map<String, dynamic>);
  }

  Future<List<DatasetProgress>> fetchBackfillDatasets() async {
    final json = await _get('/backfill/datasets');
    return [
      for (final e in json as List)
        DatasetProgress.fromJson(e as Map<String, dynamic>),
    ];
  }

  Future<StockPage> fetchBackfillStocks({
    String? keyword,
    String? status,
    String? board,
    int limit = 50,
    int offset = 0,
  }) async {
    final json = await _get('/backfill/stocks', {
      if (keyword != null && keyword.isNotEmpty) 'keyword': keyword,
      'status': ?status,
      'board': ?board,
      'limit': '$limit',
      'offset': '$offset',
    });
    return StockPage.fromJson(json as Map<String, dynamic>);
  }

  Future<StockDetail> fetchBackfillStock(String symbol) async {
    final json = await _get('/backfill/stocks/${Uri.encodeComponent(symbol)}');
    return StockDetail.fromJson(json as Map<String, dynamic>);
  }

  Future<FailurePage> fetchBackfillFailures({int limit = 50, int offset = 0}) async {
    final json = await _get('/backfill/failures', {
      'limit': '$limit',
      'offset': '$offset',
    });
    return FailurePage.fromJson(json as Map<String, dynamic>);
  }

  Future<Map<String, SourceStatus>> fetchBackfillSources() async {
    final json = await _get('/backfill/sources') as Map<String, dynamic>;
    return {
      for (final e in json.entries)
        e.key: SourceStatus.fromJson(e.value as Map<String, dynamic>),
    };
  }

  Future<SyncQueueSummary> fetchSyncQueue() async {
    final json = await _get('/sync/queue') as Map<String, dynamic>;
    return SyncQueueSummary.fromJson(json);
  }

  Future<Map<String, SyncConsumer>> fetchSyncConsumers() async {
    final json = await _get('/sync/consumers') as Map<String, dynamic>;
    return {
      for (final e in json.entries)
        e.key: SyncConsumer.fromJson(e.value as Map<String, dynamic>),
    };
  }

  Future<SyncActivityPage> fetchSyncActivity({
    required String kind,
    int limit = 50,
  }) async {
    final json = await _get('/sync/activity', {
      'kind': kind,
      'limit': '$limit',
    });
    return SyncActivityPage.fromJson(json as Map<String, dynamic>);
  }

  /// 下载监视整页快照(排队/在途/最近完成/失败 + 各源)。
  Future<SyncViewSnapshot> fetchSyncView({int limit = 50}) async {
    final json = await _get('/sync/view', {'limit': '$limit'});
    return SyncViewSnapshot.fromJson(json as Map<String, dynamic>);
  }

  Future<BackfillStatus> pauseBackfill() async {
    final json = await _get('/backfill/pause', null, 'POST');
    return BackfillStatus.fromJson(json as Map<String, dynamic>);
  }

  Future<BackfillStatus> resumeBackfill() async {
    final json = await _get('/backfill/resume', null, 'POST');
    return BackfillStatus.fromJson(json as Map<String, dynamic>);
  }

  /// 把全部(或指定数据集与对象)失败、已放弃的单元重新排入补全,返回排入数量。
  Future<int> retryBackfill({String? dataset, String? key}) async {
    final json = await _get('/backfill/retry', {
      'dataset': ?dataset,
      'key': ?key,
    }, 'POST');
    return (json as Map<String, dynamic>)['retried'] as int;
  }

  Future<dynamic> _get(
    String path, [
    Map<String, String>? query,
    String method = 'GET',
  ]) async {
    final base = Uri.parse(baseUrl);
    final uri = base.replace(path: '${base.path}$path', queryParameters: query);
    final sw = Stopwatch()..start();
    try {
      final req = http.Request(method, uri);
      final resp = await http.Response.fromStream(
        await _client.send(req).timeout(const Duration(seconds: 180)),
      );
      final tNet = sw.elapsedMilliseconds;
      if (resp.statusCode == 200) {
        final data = jsonDecode(utf8.decode(resp.bodyBytes));
        // 耗时诊断:网络往返 / 解析 JSON
        // ignore: avoid_print
        print(
          '[timing] GET $path net=${tNet}ms parse=${sw.elapsedMilliseconds - tNet}ms bytes=${resp.bodyBytes.length}',
        );
        return data;
      }
      throw ApiException(
        _errorMessage(resp),
        statusCode: resp.statusCode,
      );
    } on ApiException {
      rethrow;
    } on TimeoutException {
      throw ApiException('请求超时,请稍后重试');
    } on http.ClientException {
      throw ApiException('无法连接后端 $baseUrl', isConnection: true);
    } on SocketException {
      throw ApiException('无法连接后端 $baseUrl', isConnection: true);
    } on FormatException {
      throw ApiException('后端返回了无法识别的数据');
    }
  }

  String _errorMessage(http.Response resp) {
    const showDetail = {400, 404, 502};
    if (showDetail.contains(resp.statusCode)) {
      try {
        final body = jsonDecode(utf8.decode(resp.bodyBytes));
        if (body is Map && body['detail'] is String) {
          return body['detail'] as String;
        }
      } on FormatException {
        // 使用下面的通用提示
      }
    }
    if (resp.statusCode == 422) return '请求参数有误';
    return '后端返回错误(状态码 ${resp.statusCode})';
  }
}
