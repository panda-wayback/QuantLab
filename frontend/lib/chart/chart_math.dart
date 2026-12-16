import '../models.dart';

/// 收盘价不低于开盘价为上涨(红),否则为下跌(绿);平盘按上涨处理。
bool isUp(Bar bar) => bar.close >= bar.open;

/// 相对前一根收盘价的涨跌幅(%);第一根没有前一根,返回 null。
double? changePct(List<Bar> bars, int index) {
  if (index <= 0 || index >= bars.length) return null;
  final prev = bars[index - 1].close;
  if (prev == 0) return null;
  return (bars[index].close - prev) / prev * 100;
}

String formatChange(double? pct) {
  if (pct == null) return '--';
  final sign = pct > 0 ? '+' : '';
  return '$sign${pct.toStringAsFixed(2)}%';
}

/// 成交量简写:不足一万显示整数,万为 1 位小数,亿为 2 位小数。
String formatVolume(double v) {
  if (v >= 1e8) return '${(v / 1e8).toStringAsFixed(2)}亿';
  if (v >= 1e4) return '${(v / 1e4).toStringAsFixed(1)}万';
  return v.round().toString();
}

String _two(int n) => n.toString().padLeft(2, '0');

String formatBarTime(DateTime t, {required bool minute}) {
  final date = '${t.year}-${_two(t.month)}-${_two(t.day)}';
  return minute ? '$date ${_two(t.hour)}:${_two(t.minute)}' : date;
}

/// 时间刻度的个数:每个刻度至少占 [tickMinWidth] 像素,首尾各一个,范围 2~8(不超过 K 线数)。
const tickMinWidth = 110.0;

int timeTickCount(double plotWidth, int barCount) {
  final n = (plotWidth / tickMinWidth).floor().clamp(2, 8);
  return n < barCount ? n : barCount;
}

/// 时间刻度文字,两行:日期,以及(分钟 K 才有的)时间。
List<String> timeTickLines(DateTime t, {required bool minute}) {
  return formatBarTime(t, minute: minute).split(' ');
}

/// 图表布局:把价格、附图区映射到屏幕坐标。
class ChartLayout {
  ChartLayout({
    required this.width,
    required this.height,
    required this.bars,
    this.minute = false,
    this.subPanelCount = 1,
  }) {
    var lo = double.infinity;
    var hi = -double.infinity;
    var vol = 0.0;
    for (final b in bars) {
      if (b.low < lo) lo = b.low;
      if (b.high > hi) hi = b.high;
      if (b.volume > vol) vol = b.volume;
    }
    if (bars.isEmpty) {
      lo = 0;
      hi = 1;
    }
    var pad = (hi - lo) * 0.04;
    if (pad == 0) pad = hi.abs() * 0.01 + 0.01;
    minPrice = lo - pad;
    maxPrice = hi + pad;
    maxVolume = vol > 0 ? vol : 1;
  }

  static const left = 8.0;
  static const right = 64.0;
  static const top = 8.0;
  static const bottomDaily = 24.0;
  static const bottomMinute = 38.0;
  static const gap = 6.0;

  /// 分钟 K 的时间刻度多一行。
  final bool minute;
  double get bottom => minute ? bottomMinute : bottomDaily;

  /// 附图行数;0 表示主图占满。
  final int subPanelCount;

  final double width;
  final double height;
  final List<Bar> bars;

  late final double minPrice;
  late final double maxPrice;
  late final double maxVolume;

  static double plotWidthOf(double width) =>
      (width - left - right).clamp(1.0, double.infinity);

  double get plotWidth => plotWidthOf(width);
  double get plotHeight =>
      (height - top - bottom).clamp(2.0, double.infinity);

  double get _priceFrac {
    if (subPanelCount <= 0) return 1.0;
    if (subPanelCount == 1) return 0.72;
    if (subPanelCount == 2) return 0.58;
    return 0.50;
  }

  double get priceHeight =>
      (plotHeight * _priceFrac).clamp(40.0, plotHeight);
  double get priceTop => top;
  double get priceBottom => top + priceHeight;

  double get _subsTop => priceBottom + (subPanelCount > 0 ? gap : 0);
  double get _subsHeight =>
      (plotHeight - priceHeight - (subPanelCount > 0 ? gap : 0))
          .clamp(0.0, plotHeight);

  double get volumeTop => subPanelTop(0);
  double get volumeBottom => subPanelBottom(0);

  double subPanelTop(int index) {
    if (subPanelCount <= 0) return priceBottom;
    final h = _subsHeight / subPanelCount;
    return _subsTop + index * h;
  }

  double subPanelBottom(int index) {
    if (subPanelCount <= 0) return priceBottom;
    final h = _subsHeight / subPanelCount;
    return _subsTop + (index + 1) * h - (index < subPanelCount - 1 ? gap : 0);
  }

  /// 兼容旧名:第一附图区高度相关。
  double get volumeHeight =>
      (volumeBottom - volumeTop).clamp(1.0, plotHeight);

  /// 每根 K 线占用的宽度。
  double get slot => bars.isEmpty ? 0 : plotWidth / bars.length;

  double xCenter(int i) => left + slot * (i + 0.5);

  double priceY(double price) =>
      priceTop + (maxPrice - price) / (maxPrice - minPrice) * priceHeight;

  /// 屏幕纵坐标对应的价格(priceY 的反函数)。
  double priceAt(double y) =>
      maxPrice - (y - priceTop) / priceHeight * (maxPrice - minPrice);

  double volumeY(double volume) =>
      volumeBottom - volume / maxVolume * volumeHeight;

  double subY(int panel, double value, double minV, double maxV) {
    final top = subPanelTop(panel);
    final bot = subPanelBottom(panel);
    final span = (maxV - minV).abs() < 1e-12 ? 1.0 : (maxV - minV);
    return top + (maxV - value) / span * (bot - top);
  }

  /// 横坐标对应的最近一根 K 线;在绘图区之外返回 null。
  int? indexAt(double dx) {
    if (bars.isEmpty) return null;
    if (dx < left || dx > left + plotWidth) return null;
    final i = ((dx - left) / slot).floor();
    return i.clamp(0, bars.length - 1);
  }
}

/// 时间窗口:从全部 total 根里看哪一段。start 是窗口左端的位置,count 是窗口内的根数,
/// 二者都允许小数,这样拖动和缩放可以平滑进行;显示时四舍五入到整根。
class TimeWindow {
  const TimeWindow._(this.total, this.start, this.count);

  static const defaultCount = 120;
  static const minCount = 20;

  /// 默认窗口:最近 [defaultCount] 根,最右一根贴着右边。
  factory TimeWindow.initial(int total) {
    final c = total < defaultCount ? total : defaultCount;
    return TimeWindow._(total, (total - c).toDouble(), c.toDouble());
  }

  final int total;
  final double start;
  final double count;

  double get _minVisible => (total < minCount ? total : minCount).toDouble();

  /// 预加载距离:两个窗口(且不少于 20 根)。
  double get _preload => count * 2 > minCount ? count * 2 : minCount.toDouble();

  /// 窗口左端离已加载数据的最左端不足两个窗口时,需要提前向前补充。
  bool get nearStart => from < _preload;

  /// 窗口右端离已加载数据的最右端不足两个窗口时,需要提前向后补充。
  bool get nearEnd => total - (start + count) < _preload;

  /// 窗口左端已经很近(不足半个窗口且不足 20 根):再不补数据就要拖到头了。
  bool get urgentStart =>
      from < (count / 2 > minCount ? count / 2 : minCount.toDouble());

  /// 窗口右端已经很近,同上。
  bool get urgentEnd =>
      total - (start + count) <
      (count / 2 > minCount ? count / 2 : minCount.toDouble());

  /// 在最前面补充了 [n] 根更早的数据:窗口内显示的 K 线保持不变。
  TimeWindow prepend(int n) => TimeWindow._(total + n, start + n, count);

  /// 总根数变为 [n](末尾数据有增减):窗口位置和宽度尽量不变。
  TimeWindow withTotal(int n) =>
      TimeWindow._(n, start, count)._make(start, count);

  /// 把第 [index] 根放在窗口正中,窗口宽度改为 [count] 根;靠近两端时贴着该端。
  TimeWindow centerOn(int index, double count) =>
      _make(index + 0.5 - count / 2, count);

  /// 把窗口左端移到第 [index] 根,宽度不变;不够一个窗口时贴着最右端。
  TimeWindow jumpTo(int index) => _make(index.toDouble(), count);

  /// 窗口内第一根的下标(含)。
  int get from => start.round().clamp(0, total).toInt();

  /// 窗口内最后一根的下标 + 1(不含)。
  int get to => (start + count).round().clamp(from, total).toInt();

  TimeWindow _make(double s, double c) {
    final cc = c.clamp(_minVisible, total.toDouble());
    final ss = s.clamp(0.0, total - cc);
    return TimeWindow._(total, ss, cc);
  }

  /// 平移 [bars] 根;正数看更晚的数据,负数看更早的数据。
  TimeWindow pan(double bars) => _make(start + bars, count);

  /// 缩放:[factor] 大于 1 为放大(根数变少),小于 1 为缩小。
  /// [anchor] 为窗口内的位置(0 为最左,1 为最右),缩放前后该位置对应的 K 线不变。
  TimeWindow zoom(double factor, double anchor) {
    final a = anchor.clamp(0.0, 1.0);
    final newCount = (count / factor).clamp(_minVisible, total.toDouble());
    final anchorIndex = start + a * count;
    return _make(anchorIndex - a * newCount, newCount);
  }
}
