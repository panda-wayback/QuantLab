import '../models.dart';

/// 数据源分钟 K 最早的年份;日 K 最早的年份。
const minuteHistoryStartYear = 2020;
const dailyHistoryStartYear = 2005;

/// 每次加载或补充一段的天数:分钟 K 约 2 个月,日 K 1 年。
int extendDays(Period p) => p.isMinute ? 60 : 365;

/// 以某个时间为中心加载时,前后各取的天数:分钟 K 1 个月,日 K 6 个月。
int centerHalfDays(Period p) => p.isMinute ? 30 : 183;

/// 数据源最早可查看的日期:数据源起点与上市日中较晚的一个。
DateTime sourceFloor(Period p, Stock? stock) {
  final start = DateTime(
    p.isMinute ? minuteHistoryStartYear : dailyHistoryStartYear,
    1,
    1,
  );
  final listed = stock?.listDate;
  if (listed == null) return start;
  final day = DateTime(listed.year, listed.month, listed.day);
  return day.isAfter(start) ? day : start;
}
