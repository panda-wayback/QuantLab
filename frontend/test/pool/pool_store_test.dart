import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/models.dart';
import 'package:quantlab_frontend/pool/pool_store.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('空 prefs 有我的自选与最近;增删收藏与新建组合可持久化', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final pool = PoolStore(prefs);
    expect(pool.listsOf(PoolKind.favorites).single.name, '我的自选');
    expect(pool.listsOf(PoolKind.recent).single.id, recentListId);

    const a = Stock(symbol: '600000.SH', name: '浦发银行');
    pool.toggleFavorite(a);
    expect(pool.favoriteSymbols, contains('600000.SH'));
    pool.toggleFavorite(a);
    expect(pool.favoriteSymbols, isEmpty);

    pool.toggleFavorite(a);
    final g = pool.createList(PoolKind.portfolio, '价值池');
    pool.addMember(g.id, a);
    expect(g.members.single.symbol, '600000.SH');

    final pool2 = PoolStore(prefs);
    expect(
      pool2.listsOf(PoolKind.portfolio).any((l) => l.name == '价值池'),
      isTrue,
    );
    expect(pool2.favoriteSymbols, contains('600000.SH'));
  });

  test('最近最多 10 只;我的自选不可删', () async {
    SharedPreferences.setMockInitialValues({});
    final prefs = await SharedPreferences.getInstance();
    final pool = PoolStore(prefs);
    expect(pool.deleteList(defaultFavoritesId), isFalse);
    for (var i = 0; i < 12; i++) {
      pool.recordRecent(Stock(symbol: '60000$i.SH', name: 'T$i'));
    }
    expect(pool.listsOf(PoolKind.recent).single.members, hasLength(10));
  });

  test('旧版 recentStocks 迁入最近', () async {
    SharedPreferences.setMockInitialValues({
      'recentStocks': [
        '{"symbol":"000001.SZ","name":"平安银行"}',
      ],
    });
    final prefs = await SharedPreferences.getInstance();
    final pool = PoolStore(prefs);
    expect(
      pool.listsOf(PoolKind.recent).single.members.single.symbol,
      '000001.SZ',
    );
  });
}
