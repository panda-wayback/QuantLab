import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../models.dart';
import '../theme.dart';
import 'chart_math.dart';
import 'chart_prefs.dart';
import 'indicators.dart';

const upColor = AppColors.up; // 红涨
const downColor = AppColors.down; // 绿跌

Color barColor(Bar bar) => isUp(bar) ? upColor : downColor;

const overlayColors = [
  Color(0xFFF5A623),
  Color(0xFFB38BFF),
  Color(0xFF26C6DA),
  Color(0xFFFF7A59),
];

const maColors = [
  Color(0xFFE6C35C),
  Color(0xFF5B9BD5),
  Color(0xFFED7D31),
  Color(0xFF70AD47),
];

/// 叠加对比序列:与主图按时间对齐后画折线。
class OverlaySeries {
  const OverlaySeries({
    required this.label,
    required this.bars,
    required this.color,
  });

  final String label;
  final List<Bar> bars;
  final Color color;
}

/// 一次跳转请求:找到第一根不早于 [time] 的 K 线(没有则最后一根)。每次请求新建一个对象。
/// [centerCount] 为空:把它放在窗口最左端,宽度不变;
/// 不为空:把它放在窗口正中,窗口宽度为 [centerCount] 根。
class ViewJump {
  const ViewJump(this.time, {this.centerCount});

  final DateTime time;
  final int? centerCount;
}

/// 按跳转请求移动窗口;没有请求时原样返回。
TimeWindow _jumped(TimeWindow w, List<Bar> bars, ViewJump? jump) {
  if (jump == null || bars.isEmpty) return w;
  final i = bars.indexWhere((b) => !b.time.isBefore(jump.time));
  final center = jump.centerCount;
  if (center != null) {
    return w.centerOn(i < 0 ? bars.length - 1 : i, center * 1.0);
  }
  return w.jumpTo(i < 0 ? bars.length : i);
}

/// 蜡烛图 + 成交量柱。只画时间窗口内的 K 线,可拖动平移、缩放。
/// 悬停或点按某根时通过 [onHover] 通知(下标对应 [bars] 全部数据);窗口变化时通知 null。
class KlineChart extends StatefulWidget {
  const KlineChart({
    super.key,
    required this.bars,
    required this.minute,
    required this.hoverIndex,
    required this.onHover,
    this.generation = 0,
    this.canLoadOlder = false,
    this.onNeedOlder,
    this.olderFailed = false,
    this.pendingOlder = false,
    this.canLoadNewer = false,
    this.onNeedNewer,
    this.newerFailed = false,
    this.pendingNewer = false,
    this.jump,
    this.onWindow,
    this.selectedTime,
    this.onSelect,
    this.maPeriods = const [5, 10, 20],
    this.overlays = const [],
    this.subCharts = const [SubChartType.volume],
  });

  /// 主图均线周期;空列表表示不画均线。
  final List<int> maPeriods;

  /// 叠加品种(最多由上层限制 4 路)。
  final List<OverlaySeries> overlays;

  /// 附图行(从上到下);空则主图占满。
  final List<SubChartType> subCharts;

  /// 被点选的那一根的时间;图上用强调色竖线标出。点击某根时通过 [onSelect] 通知
  /// (点已选中的那一根通知 null)。
  final DateTime? selectedTime;
  final ValueChanged<DateTime?>? onSelect;

  /// 每次绘制时通知当前窗口正中那根的时间和窗口内的根数(只用来记录,不要在里面刷新界面)。
  final void Function(DateTime center, int count)? onWindow;

  /// 同一次完整加载的数据代号;代号变化表示换了数据,窗口回到默认位置。
  /// 代号不变而 [bars] 在前面多了若干根,表示向前补充了更早的数据,窗口内显示的 K 线保持不变;
  /// 在后面多了若干根,表示向后补充了更新的数据;
  /// 代号不变且根数不变(如只换了复权价格),窗口位置和宽度保持不变。
  final int generation;

  /// 新的(与上次不是同一个对象)跳转请求到来时,把窗口移到目标位置。
  final ViewJump? jump;

  /// 是否还可以向前补充;为 true 且窗口离最左端不足两个窗口时调用 [onNeedOlder]。
  /// 回调的参数 urgent 为 true 表示窗口已经拖得很近(不足半个窗口),或用户仍在往该方向拖;
  /// 为 false 是提前预加载,只应读本地、不应触发下载。
  /// [olderFailed] 为 true 时不自动重试,只在用户继续拖动时才重试。
  /// [pendingOlder] 为 true 表示最左端更早的数据正在下载,图的左边缘画出占位纹理。
  final bool canLoadOlder;
  final ValueChanged<bool>? onNeedOlder;
  final bool olderFailed;
  final bool pendingOlder;

  /// 向后补充更新的数据,规则同上(窗口接近最右端)。
  final bool canLoadNewer;
  final ValueChanged<bool>? onNeedNewer;
  final bool newerFailed;
  final bool pendingNewer;

  final List<Bar> bars;
  final bool minute;
  final int? hoverIndex;
  final ValueChanged<int?> onHover;

  @override
  State<KlineChart> createState() => _KlineChartState();
}

class _KlineChartState extends State<KlineChart> {
  final FocusNode _focus = FocusNode(debugLabel: 'kline');
  late TimeWindow _vp = _jumped(
    TimeWindow.initial(widget.bars.length),
    widget.bars,
    widget.jump,
  );
  double _lastScale = 1;
  Offset? _pointer;
  int? _tapIndex;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _maybeLoad());
  }

  @override
  void didUpdateWidget(KlineChart old) {
    super.didUpdateWidget(old);
    final barsChanged = !identical(old.bars, widget.bars);
    if (barsChanged) {
      if (widget.generation != old.generation) {
        _vp = TimeWindow.initial(widget.bars.length);
      } else {
        // 旧数据的第一根在新数据里的位置 = 在前面补充的根数
        final oldFirst = old.bars.isEmpty ? null : old.bars.first.time;
        final front = oldFirst == null
            ? -1
            : widget.bars.indexWhere((b) => b.time == oldFirst);
        _vp = (front > 0 ? _vp.prepend(front) : _vp).withTotal(
          widget.bars.length,
        );
      }
    }
    if (widget.jump != null && !identical(widget.jump, old.jump)) {
      _vp = _jumped(_vp, widget.bars, widget.jump);
    }
    if (barsChanged ||
        !identical(old.jump, widget.jump) ||
        (!old.canLoadOlder && widget.canLoadOlder) ||
        (!old.canLoadNewer && widget.canLoadNewer)) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _maybeLoad());
    }
  }

  /// 窗口接近最左(右)端且还有更早(更新)的数据时,请求补充。
  /// 补充失败后只在用户继续拖动([user] 为 true)时才重试。
  void _maybeLoad({bool user = false}) {
    if (!mounted) return;
    if (widget.canLoadOlder && _vp.nearStart && (user || !widget.olderFailed)) {
      widget.onNeedOlder?.call(_vp.urgentStart);
    }
    if (widget.canLoadNewer && _vp.nearEnd && (user || !widget.newerFailed)) {
      widget.onNeedNewer?.call(_vp.urgentEnd);
    }
  }

  @override
  void dispose() {
    _focus.dispose();
    super.dispose();
  }

  void _change(TimeWindow next) {
    if (next.start != _vp.start || next.count != _vp.count) {
      setState(() => _vp = next);
      widget.onHover(null);
    }
    _maybeLoad(user: true); // 已在最左(右)端继续拖时,也用来重试
  }

  double _anchor(double dx) =>
      ((dx - ChartLayout.left) / (ChartLayout.plotWidthOf(_width))).clamp(
        0.0,
        1.0,
      );

  double _width = 1;

  double get _barsPerPixel => _vp.count / ChartLayout.plotWidthOf(_width);

  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    if (event is KeyUpEvent) return KeyEventResult.ignored;
    final key = event.logicalKey;
    final step = _vp.count / 20 < 1 ? 1.0 : _vp.count / 20;
    if (key == LogicalKeyboardKey.arrowLeft) {
      _change(_vp.pan(-step));
    } else if (key == LogicalKeyboardKey.arrowRight) {
      _change(_vp.pan(step));
    } else if (key == LogicalKeyboardKey.arrowUp) {
      _change(_vp.zoom(1.25, 0.5));
    } else if (key == LogicalKeyboardKey.arrowDown) {
      _change(_vp.zoom(1 / 1.25, 0.5));
    } else {
      return KeyEventResult.ignored;
    }
    return KeyEventResult.handled;
  }

  void _onSignal(PointerSignalEvent e) {
    if (e is! PointerScrollEvent) return;
    GestureBinding.instance.pointerSignalResolver.register(e, (event) {
      final s = event as PointerScrollEvent;
      if (s.scrollDelta.dx.abs() > s.scrollDelta.dy.abs()) {
        _change(_vp.pan(s.scrollDelta.dx * _barsPerPixel));
      } else {
        _change(
          _vp.zoom(
            math.exp(-s.scrollDelta.dy / 300),
            _anchor(s.localPosition.dx),
          ),
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        _width = constraints.maxWidth;
        final from = _vp.from;
        final to = _vp.to;
        if (to > from) {
          widget.onWindow?.call(
            widget.bars[(from + to - 1) ~/ 2].time,
            to - from,
          );
        }
        final layout = ChartLayout(
          width: constraints.maxWidth,
          height: constraints.maxHeight,
          bars: widget.bars.sublist(from, to),
          minute: widget.minute,
          subPanelCount: widget.subCharts.length,
        );
        int? global(int? local) => local == null ? null : from + local;
        final h = widget.hoverIndex;
        final localHover = (h != null && h >= from && h < to) ? h - from : null;
        int? localSelected;
        final sel = widget.selectedTime;
        if (sel != null) {
          for (var i = from; i < to; i++) {
            if (widget.bars[i].time == sel) localSelected = i - from;
          }
        }
        return Focus(
          focusNode: _focus,
          onKeyEvent: _onKey,
          child: Listener(
            onPointerSignal: _onSignal,
            onPointerPanZoomStart: (_) => _lastScale = 1,
            onPointerPanZoomUpdate: (e) {
              // 横向双指滑动交给下面的拖动手势;这里只处理捏合和纵向滑动。
              if (e.scale != _lastScale) {
                _change(
                  _vp.zoom(e.scale / _lastScale, _anchor(e.localPosition.dx)),
                );
                _lastScale = e.scale;
              } else if (e.panDelta.dy.abs() > e.panDelta.dx.abs()) {
                _change(
                  _vp.zoom(
                    math.exp(-e.panDelta.dy / 300),
                    _anchor(e.localPosition.dx),
                  ),
                );
              }
            },
            child: MouseRegion(
              onHover: (e) {
                setState(() => _pointer = e.localPosition);
                widget.onHover(global(layout.indexAt(e.localPosition.dx)));
              },
              onExit: (_) {
                setState(() => _pointer = null);
                widget.onHover(null);
              },
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTapDown: (d) {
                  _focus.requestFocus();
                  _tapIndex = global(layout.indexAt(d.localPosition.dx));
                  widget.onHover(_tapIndex);
                },
                onTap: () {
                  final i = _tapIndex;
                  if (i == null || i >= widget.bars.length) return;
                  final t = widget.bars[i].time;
                  widget.onSelect?.call(t == widget.selectedTime ? null : t);
                },
                onHorizontalDragStart: (_) {
                  _focus.requestFocus();
                  widget.onHover(null);
                },
                // 向右拖看更早的数据,所以平移量取负
                onHorizontalDragUpdate: (d) =>
                    _change(_vp.pan(-d.delta.dx * _barsPerPixel)),
                child: CustomPaint(
                  size: Size(constraints.maxWidth, constraints.maxHeight),
                  painter: _KlinePainter(
                    layout: layout,
                    allBars: widget.bars,
                    from: from,
                    to: to,
                    minute: widget.minute,
                    hoverIndex: localHover,
                    selectedIndex: localSelected,
                    pendingLeft: widget.pendingOlder && from == 0,
                    pendingRight:
                        widget.pendingNewer && to == widget.bars.length,
                    pointer: _pointer,
                    lastBar: widget.bars.isEmpty ? null : widget.bars.last,
                    maPeriods: widget.maPeriods,
                    overlays: widget.overlays,
                    subCharts: widget.subCharts,
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

class _KlinePainter extends CustomPainter {
  _KlinePainter({
    required this.layout,
    required this.allBars,
    required this.from,
    required this.to,
    required this.minute,
    required this.hoverIndex,
    required this.selectedIndex,
    required this.pendingLeft,
    required this.pendingRight,
    required this.pointer,
    required this.lastBar,
    required this.maPeriods,
    required this.overlays,
    required this.subCharts,
  });

  final ChartLayout layout;
  final List<Bar> allBars;
  final int from;
  final int to;
  final bool minute;
  final int? hoverIndex;
  final int? selectedIndex;
  final bool pendingLeft; // 窗口贴着最左端且更早的数据正在下载
  final bool pendingRight;
  final Offset? pointer;
  final Bar? lastBar;
  final List<int> maPeriods;
  final List<OverlaySeries> overlays;
  final List<SubChartType> subCharts;

  TextPainter _tp(
    String text, {
    Color color = AppColors.textSecondary,
    double size = 11,
  }) {
    return TextPainter(
      text: TextSpan(
        text: text,
        style: numberStyle(size: size, color: color),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
  }

  void _label(
    Canvas canvas,
    String text,
    Offset at, {
    bool alignRight = false,
    bool centered = false,
    double? maxRight,
  }) {
    final tp = _tp(text);
    var dx = at.dx;
    if (alignRight) dx -= tp.width;
    if (centered) dx -= tp.width / 2;
    if (maxRight != null) dx = dx.clamp(2.0, maxRight - tp.width).toDouble();
    tp.paint(canvas, Offset(dx, at.dy - tp.height / 2));
  }

  /// 带底色的小标签,中心在 ([cx], [cy])。
  void _tag(
    Canvas canvas,
    String text,
    double cx,
    double cy,
    Color bg, {
    Color fg = AppColors.text,
  }) {
    final tp = _tp(text, color: fg);
    final rect = RRect.fromRectAndRadius(
      Rect.fromCenter(
        center: Offset(cx, cy),
        width: tp.width + 12,
        height: tp.height + 6,
      ),
      const Radius.circular(4),
    );
    canvas.drawRRect(rect, Paint()..color = bg);
    tp.paint(canvas, Offset(cx - tp.width / 2, cy - tp.height / 2));
  }

  static const _hatchWidth = 36.0;

  void _hatch(Canvas canvas, double x, ChartLayout layout, double bottom) {
    final rect = Rect.fromLTRB(
      x,
      layout.priceTop,
      x + _hatchWidth,
      bottom,
    );
    canvas.save();
    canvas.clipRect(rect);
    final paint = Paint()
      ..color = AppColors.textSecondary.withValues(alpha: 0.25)
      ..strokeWidth = 1;
    for (var dx = -rect.height; dx < rect.width; dx += 8) {
      canvas.drawLine(
        Offset(rect.left + dx, rect.bottom),
        Offset(rect.left + dx + rect.height, rect.top),
        paint,
      );
    }
    canvas.restore();
  }

  void _dashed(Canvas canvas, Offset a, Offset b, Paint paint) {
    const dash = 4.0, gap = 3.0;
    var x = a.dx;
    while (x < b.dx) {
      final end = x + dash > b.dx ? b.dx : x + dash;
      canvas.drawLine(Offset(x, a.dy), Offset(end, a.dy), paint);
      x += dash + gap;
    }
  }

  @override
  void paint(Canvas canvas, Size size) {
    final bars = layout.bars;
    if (bars.isEmpty) return;
    final left = ChartLayout.left;
    final plotRight = left + layout.plotWidth;
    final tagX = plotRight + (ChartLayout.right - 4) / 2 + 2;
    final grid = Paint()
      ..color = AppColors.grid
      ..strokeWidth = 1;

    // 价格刻度:5 条横线
    const lines = 5;
    for (var i = 0; i < lines; i++) {
      final price =
          layout.maxPrice -
          (layout.maxPrice - layout.minPrice) * i / (lines - 1);
      final y = layout.priceY(price);
      canvas.drawLine(Offset(left, y), Offset(plotRight, y), grid);
      _label(canvas, price.toStringAsFixed(2), Offset(plotRight + 8, y));
    }
    final chartBottom = subCharts.isEmpty
        ? layout.priceBottom
        : layout.subPanelBottom(subCharts.length - 1);
    for (var p = 0; p < subCharts.length; p++) {
      canvas.drawLine(
        Offset(left, layout.subPanelTop(p)),
        Offset(plotRight, layout.subPanelTop(p)),
        grid,
      );
      canvas.drawLine(
        Offset(left, layout.subPanelBottom(p)),
        Offset(plotRight, layout.subPanelBottom(p)),
        grid,
      );
    }

    // 时间刻度:平均分布,首尾各一个,日期一行、时间一行
    final ticks = timeTickCount(layout.plotWidth, bars.length);
    for (var k = 0; k < ticks; k++) {
      final i = ticks == 1 ? 0 : (bars.length - 1) * k ~/ (ticks - 1);
      final lines = timeTickLines(bars[i].time, minute: minute);
      for (var row = 0; row < lines.length; row++) {
        _label(
          canvas,
          lines[row],
          Offset(layout.xCenter(i), chartBottom + 14 + row * 14),
          centered: true,
          maxRight: size.width - 2,
        );
      }
    }

    // 正在下载的一侧:边缘画斜纹占位
    if (pendingLeft) _hatch(canvas, left, layout, chartBottom);
    if (pendingRight) {
      _hatch(canvas, plotRight - _hatchWidth, layout, chartBottom);
    }

    // 蜡烛
    final bodyWidth = (layout.slot * 0.7).clamp(1.0, 24.0);
    for (var i = 0; i < bars.length; i++) {
      final b = bars[i];
      final x = layout.xCenter(i);
      final color = barColor(b);
      final paint = Paint()
        ..color = color
        ..strokeWidth = 1;
      canvas.drawLine(
        Offset(x, layout.priceY(b.high)),
        Offset(x, layout.priceY(b.low)),
        paint,
      );
      final top = layout.priceY(b.close > b.open ? b.close : b.open);
      var bottom = layout.priceY(b.close > b.open ? b.open : b.close);
      if (bottom - top < 1) bottom = top + 1;
      canvas.drawRect(
        Rect.fromLTRB(x - bodyWidth / 2, top, x + bodyWidth / 2, bottom),
        paint,
      );
    }

    // 均线(按全量计算再取窗口)
    for (var p = 0; p < maPeriods.length; p++) {
      final series = sma(allBars, maPeriods[p]);
      final path = Path();
      var started = false;
      final paint = Paint()
        ..color = maColors[p % maColors.length]
        ..strokeWidth = 1.1
        ..style = PaintingStyle.stroke
        ..isAntiAlias = true;
      for (var i = 0; i < bars.length; i++) {
        final v = series[from + i];
        if (v == null) continue;
        final pt = Offset(layout.xCenter(i), layout.priceY(v));
        if (!started) {
          path.moveTo(pt.dx, pt.dy);
          started = true;
        } else {
          path.lineTo(pt.dx, pt.dy);
        }
      }
      if (started) canvas.drawPath(path, paint);
    }

    // 叠加:按时间对齐,首根收盘对齐到主图首根(同屏可比)
    for (final ov in overlays) {
      if (ov.bars.isEmpty || bars.isEmpty) continue;
      final byTime = <int, double>{};
      for (final b in ov.bars) {
        byTime[b.time.millisecondsSinceEpoch] = b.close;
      }
      double? baseMain;
      double? baseOv;
      final path = Path();
      var started = false;
      for (var i = 0; i < bars.length; i++) {
        final ovClose = byTime[bars[i].time.millisecondsSinceEpoch];
        if (ovClose == null) continue;
        baseMain ??= bars[i].close;
        baseOv ??= ovClose;
        if (baseOv == 0) continue;
        final aligned = baseMain * (ovClose / baseOv);
        final pt = Offset(layout.xCenter(i), layout.priceY(aligned));
        if (!started) {
          path.moveTo(pt.dx, pt.dy);
          started = true;
        } else {
          path.lineTo(pt.dx, pt.dy);
        }
      }
      if (started) {
        canvas.drawPath(
          path,
          Paint()
            ..color = ov.color
            ..strokeWidth = 1.2
            ..style = PaintingStyle.stroke
            ..isAntiAlias = true,
        );
      }
    }

    // 多行附图
    for (var panel = 0; panel < subCharts.length; panel++) {
      final kind = subCharts[panel];
      final top = layout.subPanelTop(panel);
      final bot = layout.subPanelBottom(panel);
      _label(canvas, kind == SubChartType.volume ? 'VOL' : 'MACD', Offset(left + 2, top + 8));
      if (kind == SubChartType.volume) {
        final maxV = layout.maxVolume;
        for (var i = 0; i < bars.length; i++) {
          final b = bars[i];
          final x = layout.xCenter(i);
          final y = layout.subY(panel, b.volume, 0, maxV);
          canvas.drawRect(
            Rect.fromLTRB(x - bodyWidth / 2, y, x + bodyWidth / 2, bot),
            Paint()..color = barColor(b).withValues(alpha: 0.55),
          );
        }
      } else {
        final pts = macd(allBars);
        var lo = 0.0, hi = 0.0;
        var any = false;
        for (var i = from; i < to && i < pts.length; i++) {
          for (final v in [pts[i].hist, pts[i].dif, pts[i].dea]) {
            if (v == null) continue;
            if (!any) {
              lo = hi = v;
              any = true;
            } else {
              if (v < lo) lo = v;
              if (v > hi) hi = v;
            }
          }
        }
        if (!any) {
          lo = -1;
          hi = 1;
        }
        if (lo == hi) {
          lo -= 1;
          hi += 1;
        }
        for (var i = 0; i < bars.length; i++) {
          final gi = from + i;
          if (gi >= pts.length) break;
          final h = pts[gi].hist;
          if (h == null) continue;
          final x = layout.xCenter(i);
          final y0 = layout.subY(panel, 0, lo, hi);
          final y1 = layout.subY(panel, h, lo, hi);
          canvas.drawRect(
            Rect.fromLTRB(
              x - bodyWidth / 2,
              math.min(y0, y1),
              x + bodyWidth / 2,
              math.max(y0, y1),
            ),
            Paint()
              ..color = (h >= 0 ? upColor : downColor).withValues(alpha: 0.55),
          );
        }
        Path lineOf(double? Function(MacdPoint p) pick, Color color) {
          final path = Path();
          var started = false;
          for (var i = 0; i < bars.length; i++) {
            final gi = from + i;
            if (gi >= pts.length) break;
            final v = pick(pts[gi]);
            if (v == null) continue;
            final pt = Offset(layout.xCenter(i), layout.subY(panel, v, lo, hi));
            if (!started) {
              path.moveTo(pt.dx, pt.dy);
              started = true;
            } else {
              path.lineTo(pt.dx, pt.dy);
            }
          }
          return path;
        }

        canvas.drawPath(
          lineOf((p) => p.dif, const Color(0xFFE6C35C)),
          Paint()
            ..color = const Color(0xFFE6C35C)
            ..strokeWidth = 1
            ..style = PaintingStyle.stroke,
        );
        canvas.drawPath(
          lineOf((p) => p.dea, const Color(0xFF5B9BD5)),
          Paint()
            ..color = const Color(0xFF5B9BD5)
            ..strokeWidth = 1
            ..style = PaintingStyle.stroke,
        );
      }
    }

    // 最新价:虚线 + 右侧标签(在当前窗口价格范围内才画)
    final last = lastBar;
    if (last != null &&
        last.close >= layout.minPrice &&
        last.close <= layout.maxPrice) {
      final y = layout.priceY(last.close);
      final color = barColor(last);
      _dashed(
        canvas,
        Offset(left, y),
        Offset(plotRight, y),
        Paint()
          ..color = color.withValues(alpha: 0.7)
          ..strokeWidth = 1,
      );
      _tag(
        canvas,
        last.close.toStringAsFixed(2),
        tagX,
        y,
        color,
        fg: Colors.white,
      );
    }

    // 点选的那一根:强调色竖线,顶部显示时间
    final sel = selectedIndex;
    if (sel != null && sel >= 0 && sel < bars.length) {
      final x = layout.xCenter(sel);
      canvas.drawLine(
        Offset(x, layout.priceTop),
        Offset(x, chartBottom),
        Paint()
          ..color = AppColors.accent
          ..strokeWidth = 1.2,
      );
      _tag(
        canvas,
        formatBarTime(bars[sel].time, minute: minute),
        x.clamp(left + 44, plotRight - 44).toDouble(),
        layout.priceTop + 10,
        AppColors.accent,
        fg: Colors.white,
      );
    }

    // 悬停:十字线与价格、时间标签
    final h = hoverIndex;
    if (h != null && h >= 0 && h < bars.length) {
      final x = layout.xCenter(h);
      final cross = Paint()
        ..color = AppColors.crosshair
        ..strokeWidth = 1;
      canvas.drawLine(
        Offset(x, layout.priceTop),
        Offset(x, chartBottom),
        cross,
      );
      final py = pointer?.dy;
      final inPrice =
          py != null && py >= layout.priceTop && py <= layout.priceBottom;
      final y = inPrice ? py : layout.priceY(bars[h].close);
      _dashed(canvas, Offset(left, y), Offset(plotRight, y), cross);
      _tag(
        canvas,
        layout.priceAt(y).toStringAsFixed(2),
        tagX,
        y,
        AppColors.tag,
      );
      final tx = x.clamp(left + 44, plotRight - 44).toDouble();
      _tag(
        canvas,
        formatBarTime(bars[h].time, minute: minute),
        tx,
        chartBottom + 14,
        AppColors.tag,
      );
    }
  }

  @override
  bool shouldRepaint(_KlinePainter old) => true;
}
