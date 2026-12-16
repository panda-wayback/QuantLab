import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import '../models.dart';

const maxRecent = 10;

/// 把 [stock] 放到最前,按代码去重,最多保留 [max] 只。
List<Stock> pushRecent(List<Stock> list, Stock stock, {int max = maxRecent}) {
  final next = [stock, ...list.where((s) => s.symbol != stock.symbol)];
  return next.length > max ? next.sublist(0, max) : next;
}

/// 本机保存的设置:API 地址与最近查看。
class AppPrefs {
  AppPrefs(this._prefs);

  final SharedPreferences _prefs;

  /// 给 pool 等其它本机存储用。
  SharedPreferences get raw => _prefs;

  static const _apiKey = 'apiBaseUrl';
  static const _recentKey = 'recentStocks';

  String get apiBaseUrl {
    final saved = normalizeBaseUrl(_prefs.getString(_apiKey) ?? '');
    return saved.isEmpty ? defaultBaseUrl : saved;
  }

  Future<void> setApiBaseUrl(String url) =>
      _prefs.setString(_apiKey, normalizeBaseUrl(url));

  List<Stock> get recent {
    final raw = _prefs.getStringList(_recentKey) ?? const [];
    final result = <Stock>[];
    for (final item in raw) {
      try {
        result.add(Stock.fromJson(jsonDecode(item) as Map<String, dynamic>));
      } catch (_) {
        // 跳过损坏的记录
      }
    }
    return result;
  }

  Future<void> setRecent(List<Stock> stocks) => _prefs.setStringList(
    _recentKey,
    [for (final s in stocks) jsonEncode(s.toJson())],
  );
}
