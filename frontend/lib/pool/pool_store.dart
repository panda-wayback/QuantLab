import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../models.dart';

const maxRecentMembers = 10;
const defaultFavoritesId = 'fav-default';
const recentListId = 'recent';

enum PoolKind { favorites, category, portfolio, recent }

class StockList {
  StockList({
    required this.id,
    required this.kind,
    required this.name,
    List<Stock>? members,
  }) : members = List<Stock>.from(members ?? const []);

  final String id;
  final PoolKind kind;
  String name;
  final List<Stock> members;

  Map<String, dynamic> toJson() => {
    'id': id,
    'kind': kind.name,
    'name': name,
    'members': [for (final s in members) s.toJson()],
  };

  factory StockList.fromJson(Map<String, dynamic> json) {
    final kindName = json['kind'] as String? ?? 'category';
    final kind = PoolKind.values.firstWhere(
      (k) => k.name == kindName,
      orElse: () => PoolKind.category,
    );
    final raw = json['members'];
    final members = <Stock>[];
    if (raw is List) {
      for (final item in raw) {
        if (item is Map<String, dynamic>) {
          members.add(Stock.fromJson(item));
        } else if (item is Map) {
          members.add(Stock.fromJson(Map<String, dynamic>.from(item)));
        }
      }
    }
    return StockList(
      id: json['id'] as String,
      kind: kind,
      name: json['name'] as String? ?? '',
      members: members,
    );
  }
}

/// 股票列表工作台:多收藏组 / 分类 / 组合 / 最近。
class PoolStore extends ChangeNotifier {
  PoolStore(this._prefs) {
    _load();
  }

  final SharedPreferences _prefs;
  static const _key = 'stockPools';

  final List<StockList> _lists = [];
  String _currentId = defaultFavoritesId;
  String _filter = '';

  List<StockList> get lists => List.unmodifiable(_lists);

  String get currentListId => _currentId;

  String get filter => _filter;

  StockList? get currentList {
    for (final l in _lists) {
      if (l.id == _currentId) return l;
    }
    return _lists.isEmpty ? null : _lists.first;
  }

  /// 当前列表经关键字过滤后的成员。
  List<Stock> get visibleMembers {
    final list = currentList;
    if (list == null) return const [];
    final q = _filter.trim().toLowerCase();
    if (q.isEmpty) return List.unmodifiable(list.members);
    return [
      for (final s in list.members)
        if (s.symbol.toLowerCase().contains(q) ||
            s.name.toLowerCase().contains(q))
          s,
    ];
  }

  Set<String> get favoriteSymbols {
    final out = <String>{};
    for (final l in _lists) {
      if (l.kind != PoolKind.favorites) continue;
      for (final s in l.members) {
        out.add(s.symbol);
      }
    }
    return out;
  }

  List<StockList> listsOf(PoolKind kind) => [
    for (final l in _lists)
      if (l.kind == kind) l,
  ];

  void selectList(String id) {
    if (_lists.every((l) => l.id != id)) return;
    if (_currentId == id) return;
    _currentId = id;
    notifyListeners();
  }

  void setFilter(String keyword) {
    if (_filter == keyword) return;
    _filter = keyword;
    notifyListeners();
  }

  StockList createList(PoolKind kind, String name) {
    if (kind == PoolKind.recent) {
      throw ArgumentError('不能新建最近列表');
    }
    final id =
        '${kind.name}-${DateTime.now().millisecondsSinceEpoch}';
    final list = StockList(id: id, kind: kind, name: name.trim().isEmpty ? '未命名' : name.trim());
    // 插在同类末尾、最近之前
    final recentIdx = _lists.indexWhere((l) => l.id == recentListId);
    if (recentIdx >= 0) {
      _lists.insert(recentIdx, list);
    } else {
      _lists.add(list);
    }
    _currentId = list.id;
    _persist();
    notifyListeners();
    return list;
  }

  void renameList(String id, String name) {
    final list = _byId(id);
    if (list == null || list.kind == PoolKind.recent) return;
    final n = name.trim();
    if (n.isEmpty) return;
    list.name = n;
    _persist();
    notifyListeners();
  }

  bool deleteList(String id) {
    final list = _byId(id);
    if (list == null) return false;
    if (list.id == defaultFavoritesId || list.kind == PoolKind.recent) {
      return false;
    }
    _lists.removeWhere((l) => l.id == id);
    if (_currentId == id) _currentId = defaultFavoritesId;
    _persist();
    notifyListeners();
    return true;
  }

  void addMember(String listId, Stock stock) {
    final list = _byId(listId);
    if (list == null || list.kind == PoolKind.recent) return;
    if (list.members.any((s) => s.symbol == stock.symbol)) return;
    list.members.add(Stock(symbol: stock.symbol, name: stock.name));
    _persist();
    notifyListeners();
  }

  void removeMember(String listId, String symbol) {
    final list = _byId(listId);
    if (list == null) return;
    if (list.kind == PoolKind.recent) return;
    list.members.removeWhere((s) => s.symbol == symbol);
    _persist();
    notifyListeners();
  }

  void moveMember(String listId, int from, int to) {
    final list = _byId(listId);
    if (list == null || list.kind == PoolKind.recent) return;
    if (from < 0 || from >= list.members.length) return;
    if (to < 0 || to >= list.members.length) return;
    final item = list.members.removeAt(from);
    list.members.insert(to, item);
    _persist();
    notifyListeners();
  }

  /// 切换是否在收藏组中;默认当前打开的收藏组,否则「我的自选」。
  void toggleFavorite(Stock stock, {String? favoritesListId}) {
    final id = favoritesListId ??
        (currentList?.kind == PoolKind.favorites
            ? currentList!.id
            : defaultFavoritesId);
    final list = _byId(id);
    if (list == null || list.kind != PoolKind.favorites) return;
    if (list.members.any((s) => s.symbol == stock.symbol)) {
      list.members.removeWhere((s) => s.symbol == stock.symbol);
    } else {
      list.members.add(Stock(symbol: stock.symbol, name: stock.name));
    }
    _persist();
    notifyListeners();
  }

  void recordRecent(Stock stock, {bool keepOrder = false}) {
    final list = _byId(recentListId);
    if (list == null) return;
    if (keepOrder && list.members.any((s) => s.symbol == stock.symbol)) {
      return;
    }
    list.members.removeWhere((s) => s.symbol == stock.symbol);
    list.members.insert(0, Stock(symbol: stock.symbol, name: stock.name));
    if (list.members.length > maxRecentMembers) {
      list.members.removeRange(maxRecentMembers, list.members.length);
    }
    _persist();
    notifyListeners();
  }

  StockList? _byId(String id) {
    for (final l in _lists) {
      if (l.id == id) return l;
    }
    return null;
  }

  void _load() {
    final raw = _prefs.getString(_key);
    if (raw != null && raw.isNotEmpty) {
      try {
        final decoded = jsonDecode(raw);
        if (decoded is List) {
          for (final item in decoded) {
            if (item is Map<String, dynamic>) {
              _lists.add(StockList.fromJson(item));
            } else if (item is Map) {
              _lists.add(StockList.fromJson(Map<String, dynamic>.from(item)));
            }
          }
        }
      } catch (_) {
        _lists.clear();
      }
    }
    _ensureDefaults();
    _migrateLegacyRecent();
    if (_lists.every((l) => l.id != _currentId)) {
      _currentId = defaultFavoritesId;
    }
  }

  void _ensureDefaults() {
    if (!_lists.any((l) => l.id == defaultFavoritesId)) {
      _lists.insert(
        0,
        StockList(
          id: defaultFavoritesId,
          kind: PoolKind.favorites,
          name: '我的自选',
        ),
      );
    }
    if (!_lists.any((l) => l.id == recentListId)) {
      _lists.add(
        StockList(id: recentListId, kind: PoolKind.recent, name: '最近'),
      );
    }
  }

  /// 旧版 recentStocks 迁入「最近」。
  void _migrateLegacyRecent() {
    final legacy = _prefs.getStringList('recentStocks');
    if (legacy == null || legacy.isEmpty) return;
    final recent = _byId(recentListId);
    if (recent == null || recent.members.isNotEmpty) return;
    for (final item in legacy) {
      try {
        final s = Stock.fromJson(jsonDecode(item) as Map<String, dynamic>);
        if (recent.members.any((m) => m.symbol == s.symbol)) continue;
        recent.members.add(s);
        if (recent.members.length >= maxRecentMembers) break;
      } catch (_) {}
    }
    _persist();
  }

  void _persist() {
    _prefs.setString(
      _key,
      jsonEncode([for (final l in _lists) l.toJson()]),
    );
  }
}
