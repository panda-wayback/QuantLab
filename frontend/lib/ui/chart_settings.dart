import 'package:material_ui/material_ui.dart';

import '../chart/chart_prefs.dart';
import '../theme.dart';

Future<void> openPeriodManager(
  BuildContext context,
  ChartPrefs prefs, {
  required VoidCallback onChanged,
}) async {
  await showDialog<void>(
    context: context,
    builder: (ctx) => _PeriodDialog(prefs: prefs, onChanged: onChanged),
  );
}

Future<void> openIndicatorManager(
  BuildContext context,
  ChartPrefs prefs, {
  required VoidCallback onChanged,
}) async {
  await showDialog<void>(
    context: context,
    builder: (ctx) => _IndicatorDialog(prefs: prefs, onChanged: onChanged),
  );
}

class _PeriodDialog extends StatefulWidget {
  const _PeriodDialog({required this.prefs, required this.onChanged});

  final ChartPrefs prefs;
  final VoidCallback onChanged;

  @override
  State<_PeriodDialog> createState() => _PeriodDialogState();
}

class _PeriodDialogState extends State<_PeriodDialog> {
  bool _addMinute = false;
  final _sizeCtrl = TextEditingController(text: '3');

  @override
  void dispose() {
    _sizeCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final prefs = widget.prefs;
    return AlertDialog(
      title: const Text('周期'),
      content: SizedBox(
        width: 420,
        height: 420,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              '显示在工具条上的周期(拖动手柄排序,至少保留一个勾选)',
              style: TextStyle(fontSize: 12, color: AppColors.textSecondary),
            ),
            const SizedBox(height: 8),
            Expanded(
              child: ReorderableListView.builder(
                buildDefaultDragHandles: false,
                itemCount: prefs.periods.length,
                onReorder: (oldIndex, newIndex) {
                  setState(() {
                    if (newIndex > oldIndex) newIndex -= 1;
                    final item = prefs.periods.removeAt(oldIndex);
                    prefs.periods.insert(newIndex, item);
                    prefs.save();
                    widget.onChanged();
                  });
                },
                itemBuilder: (context, index) {
                  final p = prefs.periods[index];
                  return CheckboxListTile(
                    key: ValueKey(p.id),
                    dense: true,
                    value: p.visible,
                    title: Text(p.label),
                    subtitle: Text(
                      p.isMinute
                          ? '分钟 · 根周期 ${p.size}'
                          : '日 · 根周期 ${p.size}',
                    ),
                    secondary: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        ReorderableDragStartListener(
                          index: index,
                          child: const Padding(
                            padding: EdgeInsets.only(right: 4),
                            child: Icon(Icons.drag_handle, size: 20),
                          ),
                        ),
                        IconButton(
                          icon: const Icon(Icons.delete_outline, size: 18),
                          onPressed: prefs.periods.length <= 1
                              ? null
                              : () {
                                  setState(() {
                                    prefs.periods
                                        .removeWhere((x) => x.id == p.id);
                                    if (prefs.selectedPeriodId == p.id) {
                                      prefs.selectedPeriodId =
                                          prefs.periods.first.id;
                                    }
                                    prefs.save();
                                    widget.onChanged();
                                  });
                                },
                        ),
                      ],
                    ),
                    onChanged: (v) {
                      final on = v ?? false;
                      if (!on &&
                          prefs.periods.where((x) => x.visible).length <= 1) {
                        return;
                      }
                      setState(() {
                        p.visible = on;
                        prefs.save();
                        widget.onChanged();
                      });
                    },
                  );
                },
              ),
            ),
            const Divider(),
            const Text('添加周期', style: TextStyle(fontWeight: FontWeight.w600)),
            Row(
              children: [
                ChoiceChip(
                  label: const Text('日K'),
                  selected: !_addMinute,
                  onSelected: (_) => setState(() => _addMinute = false),
                ),
                const SizedBox(width: 8),
                ChoiceChip(
                  label: const Text('分钟'),
                  selected: _addMinute,
                  onSelected: (_) => setState(() => _addMinute = true),
                ),
                const SizedBox(width: 12),
                SizedBox(
                  width: 72,
                  child: TextField(
                    controller: _sizeCtrl,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(labelText: '根周期'),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: () {
                    final n = int.tryParse(_sizeCtrl.text.trim()) ?? 0;
                    final max = _addMinute ? 240 : 60;
                    if (n < 1 || n > max) {
                      ScaffoldMessenger.of(context).showSnackBar(
                        SnackBar(content: Text('请填 1～$max')),
                      );
                      return;
                    }
                    setState(() {
                      prefs.periods.add(
                        PeriodSpec(
                          id: '${_addMinute ? 'm' : 'd'}-$n-${DateTime.now().millisecondsSinceEpoch}',
                          isMinute: _addMinute,
                          size: n,
                        ),
                      );
                      prefs.save();
                      widget.onChanged();
                    });
                  },
                  child: const Text('添加'),
                ),
              ],
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('关闭'),
        ),
      ],
    );
  }
}

class _IndicatorDialog extends StatefulWidget {
  const _IndicatorDialog({required this.prefs, required this.onChanged});

  final ChartPrefs prefs;
  final VoidCallback onChanged;

  @override
  State<_IndicatorDialog> createState() => _IndicatorDialogState();
}

class _IndicatorDialogState extends State<_IndicatorDialog>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 2, vsync: this);

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final prefs = widget.prefs;
    return AlertDialog(
      title: const Text('指标'),
      content: SizedBox(
        width: 420,
        height: 440,
        child: Column(
          children: [
            TabBar(
              controller: _tabs,
              tabs: const [
                Tab(text: '主图'),
                Tab(text: '附图'),
              ],
            ),
            Expanded(
              child: TabBarView(
                controller: _tabs,
                children: [
                  _mainTab(prefs),
                  _subTab(prefs),
                ],
              ),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('关闭'),
        ),
      ],
    );
  }

  Widget _mainTab(ChartPrefs prefs) {
    return ListView(
      children: [
        SwitchListTile(
          title: const Text('启用均线'),
          value: prefs.maEnabled,
          onChanged: (v) {
            setState(() {
              prefs.maEnabled = v;
              prefs.save();
              widget.onChanged();
            });
          },
        ),
        for (final m in prefs.mas)
          ListTile(
            key: Key('maRow-${m.id}'),
            title: Text('MA${m.period}'),
            subtitle: const Text('点「改」设置周期 2～500'),
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextButton(
                  onPressed: () async {
                    final c = TextEditingController(text: '${m.period}');
                    final n = await showDialog<int>(
                      context: context,
                      builder: (dctx) => AlertDialog(
                        title: const Text('均线周期'),
                        content: TextField(
                          controller: c,
                          autofocus: true,
                          keyboardType: TextInputType.number,
                          onSubmitted: (t) =>
                              Navigator.pop(dctx, int.tryParse(t.trim())),
                        ),
                        actions: [
                          TextButton(
                            onPressed: () => Navigator.pop(dctx),
                            child: const Text('取消'),
                          ),
                          FilledButton(
                            onPressed: () => Navigator.pop(
                              dctx,
                              int.tryParse(c.text.trim()),
                            ),
                            child: const Text('确定'),
                          ),
                        ],
                      ),
                    );
                    if (n == null || n < 2 || n > 500) return;
                    setState(() {
                      m.period = n;
                      prefs.save();
                      widget.onChanged();
                    });
                  },
                  child: const Text('改'),
                ),
                IconButton(
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () {
                    setState(() {
                      prefs.mas.removeWhere((x) => x.id == m.id);
                      prefs.save();
                      widget.onChanged();
                    });
                  },
                ),
              ],
            ),
          ),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(
            key: const Key('addMa'),
            onPressed: () {
              setState(() {
                prefs.mas.add(
                  MaSpec(
                    id: 'ma-${DateTime.now().millisecondsSinceEpoch}',
                    period: 60,
                  ),
                );
                prefs.save();
                widget.onChanged();
              });
            },
            child: const Text('+ 添加均线'),
          ),
        ),
      ],
    );
  }

  Widget _subTab(ChartPrefs prefs) {
    return ListView(
      children: [
        for (var i = 0; i < prefs.subCharts.length; i++)
          ListTile(
            title: Text('${i + 1}. ${prefs.subCharts[i].label}'),
            trailing: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                IconButton(
                  icon: const Icon(Icons.arrow_upward, size: 18),
                  onPressed: i == 0
                      ? null
                      : () {
                          setState(() {
                            final item = prefs.subCharts.removeAt(i);
                            prefs.subCharts.insert(i - 1, item);
                            prefs.save();
                            widget.onChanged();
                          });
                        },
                ),
                IconButton(
                  icon: const Icon(Icons.arrow_downward, size: 18),
                  onPressed: i >= prefs.subCharts.length - 1
                      ? null
                      : () {
                          setState(() {
                            final item = prefs.subCharts.removeAt(i);
                            prefs.subCharts.insert(i + 1, item);
                            prefs.save();
                            widget.onChanged();
                          });
                        },
                ),
                IconButton(
                  icon: const Icon(Icons.close, size: 18),
                  onPressed: () {
                    setState(() {
                      prefs.subCharts.removeAt(i);
                      prefs.save();
                      widget.onChanged();
                    });
                  },
                ),
              ],
            ),
          ),
        if (prefs.subCharts.length < 4)
          PopupMenuButton<SubChartType>(
            key: const Key('addSubChart'),
            onSelected: (t) {
              if (prefs.subCharts.any((s) => s.type == t)) return;
              setState(() {
                prefs.subCharts.add(
                  SubChartSpec(
                    id: '${t.name}-${DateTime.now().millisecondsSinceEpoch}',
                    type: t,
                  ),
                );
                prefs.save();
                widget.onChanged();
              });
            },
            itemBuilder: (ctx) => [
              for (final t in SubChartType.values)
                PopupMenuItem(
                  value: t,
                  enabled: !prefs.subCharts.any((s) => s.type == t),
                  child: Text(t == SubChartType.volume ? '成交量 VOL' : 'MACD'),
                ),
            ],
            child: const Padding(
              padding: EdgeInsets.all(12),
              child: Text('+ 添加附图'),
            ),
          ),
      ],
    );
  }
}
