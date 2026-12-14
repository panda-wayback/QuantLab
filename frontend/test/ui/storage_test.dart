import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/models.dart';
import 'package:quantlab_frontend/ui/storage.dart';

Stock s(int i) => Stock(symbol: '60100$i.SH', name: '股票$i');

void main() {
  test('最近查看:新的放最前,按代码去重', () {
    var list = <Stock>[];
    list = pushRecent(list, s(1));
    list = pushRecent(list, s(2));
    list = pushRecent(list, s(1));
    expect(list.map((e) => e.name), ['股票1', '股票2']);
  });

  test('最近查看:最多 10 只,丢弃最旧', () {
    var list = <Stock>[];
    for (var i = 0; i < 12; i++) {
      list = pushRecent(list, s(i));
    }
    expect(list, hasLength(10));
    expect(list.first.name, '股票11');
    expect(list.last.name, '股票2');
  });
}
