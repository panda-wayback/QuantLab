import 'package:flutter_test/flutter_test.dart';
import 'package:quantlab_frontend/models.dart';

void main() {
  test('API 地址规范化', () {
    expect(
      normalizeBaseUrl(' http://127.0.0.1:8000/ '),
      'http://127.0.0.1:8000',
    );
    expect(normalizeBaseUrl('127.0.0.1:8000'), 'http://127.0.0.1:8000');
    expect(normalizeBaseUrl('  '), '');
  });
}
