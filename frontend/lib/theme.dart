import 'package:material_ui/material_ui.dart';

/// 深色专业配色,见 docs/client/kline-chart 的视觉规范。
class AppColors {
  static const background = Color(0xFF0B0E14);
  static const panel = Color(0xFF11151C);
  static const panelRaised = Color(0xFF1A212B);
  static const border = Color(0xFF1F2630);
  static const text = Color(0xFFE6EAF0);
  static const textSecondary = Color(0xFF8A94A6);
  static const accent = Color(0xFF4C8DFF);
  static const up = Color(0xFFF6465D); // 涨(红)
  static const down = Color(0xFF0ECB81); // 跌(绿)
  static const grid = Color(0xFF1A212B);
  static const crosshair = Color(0xFF5C677A);
  static const tag = Color(0xFF2A3342);
}

/// 等宽数字,价格与数量对齐不抖动。
const tabularFigures = [FontFeature.tabularFigures()];

TextStyle numberStyle({
  double size = 12,
  Color color = AppColors.text,
  FontWeight? weight,
}) => TextStyle(
  fontSize: size,
  color: color,
  fontWeight: weight,
  fontFeatures: tabularFigures,
);

ThemeData buildTheme() {
  const scheme = ColorScheme.dark(
    primary: AppColors.accent,
    surface: AppColors.panel,
    onSurface: AppColors.text,
    onSurfaceVariant: AppColors.textSecondary,
    outlineVariant: AppColors.grid,
    error: AppColors.up,
  );
  return ThemeData(
    useMaterial3: true,
    brightness: Brightness.dark,
    colorScheme: scheme,
    scaffoldBackgroundColor: AppColors.background,
    dividerColor: AppColors.border,
    dialogTheme: DialogThemeData(
      backgroundColor: AppColors.panel,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      isDense: true,
      filled: true,
      fillColor: AppColors.panelRaised,
      hintStyle: const TextStyle(color: AppColors.textSecondary),
      contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: BorderSide.none,
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(8),
        borderSide: const BorderSide(color: AppColors.accent, width: 1.2),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AppColors.accent,
        foregroundColor: Colors.white,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: AppColors.textSecondary),
    ),
  );
}
