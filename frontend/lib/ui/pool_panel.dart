import 'package:material_ui/material_ui.dart';

import '../models.dart';
import '../pool/pool_store.dart';
import '../theme.dart';
import 'widgets.dart';

/// 行情左侧列表工作台:树 + 当前列表成员。
class PoolPanel extends StatefulWidget {
  const PoolPanel({
    super.key,
    required this.store,
    required this.currentSymbol,
    required this.onOpenStock,
    this.onOverlay,
    this.width = 280,
  });

  final PoolStore store;
  final String? currentSymbol;
  final void Function(Stock stock) onOpenStock;

  /// 多选后点「叠加」;为空则不显示叠加按钮。
  final void Function(List<Stock> stocks)? onOverlay;

  final double width;

  @override
  State<PoolPanel> createState() => _PoolPanelState();
}

class _PoolPanelState extends State<PoolPanel> {
  final _selected = <String>{};
  final _filterCtrl = TextEditingController();
  bool _collapsed = false;

  @override
  void initState() {
    super.initState();
    widget.store.addListener(_onStore);
  }

  @override
  void dispose() {
    widget.store.removeListener(_onStore);
    _filterCtrl.dispose();
    super.dispose();
  }

  void _onStore() {
    if (mounted) setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    if (_collapsed) {
      return Panel(
        child: SizedBox(
          width: 40,
          child: Align(
            alignment: Alignment.topCenter,
            child: IconButton(
              key: const Key('poolExpand'),
              tooltip: '展开列表',
              onPressed: () => setState(() => _collapsed = false),
              icon: const Icon(
                Icons.chevron_right,
                color: AppColors.textSecondary,
              ),
            ),
          ),
        ),
      );
    }

    final store = widget.store;
    final current = store.currentList;

    return Panel(
      padding: EdgeInsets.zero,
      child: SizedBox(
        width: widget.width,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 8, 4, 4),
              child: Row(
                children: [
                  const Expanded(
                    child: Text(
                      '列表',
                      style: TextStyle(
                        fontSize: 13,
                        color: AppColors.textSecondary,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const Key('poolManage'),
                    tooltip: '管理',
                    onPressed: () => _openManage(context),
                    icon: const Icon(
                      Icons.settings_outlined,
                      size: 18,
                      color: AppColors.textSecondary,
                    ),
                  ),
                  IconButton(
                    key: const Key('poolCollapse'),
                    tooltip: '收起',
                    onPressed: () => setState(() => _collapsed = true),
                    icon: const Icon(
                      Icons.chevron_left,
                      color: AppColors.textSecondary,
                    ),
                  ),
                ],
              ),
            ),
            SizedBox(
              height: 140,
              child: ListView(
                padding: const EdgeInsets.symmetric(horizontal: 6),
                children: [
                  _section('收藏', store.listsOf(PoolKind.favorites)),
                  _section('分类', store.listsOf(PoolKind.category)),
                  _section('组合', store.listsOf(PoolKind.portfolio), badge: '回测'),
                  _section('系统', store.listsOf(PoolKind.recent)),
                ],
              ),
            ),
            const Divider(height: 1, color: AppColors.border),
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 8, 10, 4),
              child: Text(
                '${current?.name ?? ''} · ${current?.members.length ?? 0}',
                key: const Key('poolCurrentTitle'),
                style: const TextStyle(
                  fontSize: 12,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8),
              child: TextField(
                key: const Key('poolFilter'),
                controller: _filterCtrl,
                decoration: const InputDecoration(
                  hintText: '池内过滤',
                  isDense: true,
                  prefixIcon: Icon(Icons.search, size: 16),
                ),
                onChanged: store.setFilter,
              ),
            ),
            const SizedBox(height: 4),
            Expanded(
              child: store.visibleMembers.isEmpty
                  ? Center(
                      child: Text(
                        _emptyText(current),
                        key: const Key('poolEmpty'),
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          fontSize: 12,
                          color: AppColors.textSecondary,
                        ),
                      ),
                    )
                  : ListView(
                      padding: const EdgeInsets.only(bottom: 8),
                      children: [
                        for (final s in store.visibleMembers) _memberRow(s),
                      ],
                    ),
            ),
            if (_selected.isNotEmpty) _batchBar(),
          ],
        ),
      ),
    );
  }

  String _emptyText(StockList? current) {
    if (current == null) return '无列表';
    if (store.filter.trim().isNotEmpty) return '无匹配';
    if (current.kind == PoolKind.recent) {
      return '最近查看过的股票会出现在这里';
    }
    return '还没有股票\n搜索添加或从管理编辑成员';
  }

  PoolStore get store => widget.store;

  Widget _section(String title, List<StockList> lists, {String? badge}) {
    if (lists.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(6, 6, 6, 2),
          child: Row(
            children: [
              Text(
                title,
                style: const TextStyle(
                  fontSize: 11,
                  color: AppColors.textSecondary,
                ),
              ),
              if (badge != null) ...[
                const SizedBox(width: 6),
                Text(
                  badge,
                  style: const TextStyle(fontSize: 10, color: AppColors.accent),
                ),
              ],
            ],
          ),
        ),
        for (final l in lists) _treeItem(l),
      ],
    );
  }

  Widget _treeItem(StockList list) {
    final on = store.currentListId == list.id;
    return InkWell(
      key: Key('poolTree-${list.id}'),
      onTap: () {
        _selected.clear();
        store.selectList(list.id);
      },
      child: Container(
        margin: const EdgeInsets.symmetric(vertical: 1),
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        decoration: BoxDecoration(
          color: on ? AppColors.accent.withValues(alpha: 0.14) : null,
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          children: [
            Expanded(
              child: Text(
                list.name,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 13,
                  color: on ? AppColors.accent : AppColors.text,
                  fontWeight: on ? FontWeight.w600 : FontWeight.w400,
                ),
              ),
            ),
            Text(
              '${list.members.length}',
              style: numberStyle(size: 11, color: AppColors.textSecondary),
            ),
          ],
        ),
      ),
    );
  }

  Widget _memberRow(Stock s) {
    final active = widget.currentSymbol == s.symbol;
    final fav = store.favoriteSymbols.contains(s.symbol);
    final checked = _selected.contains(s.symbol);
    return InkWell(
      key: Key('poolRow-${s.symbol}'),
      onTap: () => widget.onOpenStock(s),
      child: Container(
        margin: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
        padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
        decoration: BoxDecoration(
          color: active ? AppColors.accent.withValues(alpha: 0.14) : null,
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          children: [
            SizedBox(
              width: 28,
              height: 28,
              child: Checkbox(
                key: Key('poolCheck-${s.symbol}'),
                value: checked,
                onChanged: (v) {
                  setState(() {
                    if (v == true) {
                      _selected.add(s.symbol);
                    } else {
                      _selected.remove(s.symbol);
                    }
                  });
                },
              ),
            ),
            IconButton(
              key: Key('poolStar-${s.symbol}'),
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
              icon: Icon(
                fav ? Icons.star : Icons.star_border,
                size: 16,
                color: fav ? AppColors.accent : AppColors.textSecondary,
              ),
              onPressed: () => store.toggleFavorite(s),
            ),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.name,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 13,
                      color: active ? AppColors.accent : AppColors.text,
                    ),
                  ),
                  Text(
                    s.symbol,
                    style: numberStyle(size: 11, color: AppColors.textSecondary),
                  ),
                ],
              ),
            ),
            Text(
              '—',
              style: numberStyle(size: 11, color: AppColors.textSecondary),
            ),
          ],
        ),
      ),
    );
  }

  Widget _batchBar() {
    final stocks = [
      for (final s in store.visibleMembers)
        if (_selected.contains(s.symbol)) s,
    ];
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
      decoration: const BoxDecoration(
        border: Border(top: BorderSide(color: AppColors.border)),
      ),
      child: Wrap(
        spacing: 6,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            '已选 ${stocks.length}',
            style: const TextStyle(fontSize: 12, color: AppColors.textSecondary),
          ),
          if (widget.onOverlay != null)
            TextButton(
              key: const Key('poolOverlay'),
              onPressed: () {
                widget.onOverlay!(stocks);
                setState(() => _selected.clear());
              },
              child: const Text('叠加'),
            ),
          TextButton(
            key: const Key('poolMoveIn'),
            onPressed: () => _moveSelected(stocks),
            child: const Text('移入'),
          ),
          TextButton(
            onPressed: () {
              for (final s in stocks) {
                store.toggleFavorite(s);
              }
              setState(() => _selected.clear());
            },
            child: const Text('★'),
          ),
        ],
      ),
    );
  }

  Future<void> _moveSelected(List<Stock> stocks) async {
    final targets = [
      for (final l in store.lists)
        if (l.kind != PoolKind.recent) l,
    ];
    if (targets.isEmpty || stocks.isEmpty) return;
    final id = await showDialog<String>(
      context: context,
      builder: (ctx) => SimpleDialog(
        title: const Text('移入列表'),
        children: [
          for (final l in targets)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(ctx, l.id),
              child: Text('${l.name}（${l.kind.name}）'),
            ),
        ],
      ),
    );
    if (id == null) return;
    for (final s in stocks) {
      store.addMember(id, s);
    }
    setState(() => _selected.clear());
  }

  Future<void> _openManage(BuildContext context) async {
    await showDialog<void>(
      context: context,
      builder: (ctx) => _ManageDialog(store: store),
    );
    if (mounted) setState(() {});
  }
}

class _ManageDialog extends StatefulWidget {
  const _ManageDialog({required this.store});

  final PoolStore store;

  @override
  State<_ManageDialog> createState() => _ManageDialogState();
}

class _ManageDialogState extends State<_ManageDialog>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 3, vsync: this);

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('列表管理'),
      content: SizedBox(
        width: 420,
        height: 360,
        child: Column(
          children: [
            TabBar(
              controller: _tabs,
              tabs: const [
                Tab(text: '收藏组'),
                Tab(text: '分类'),
                Tab(text: '组合'),
              ],
            ),
            Expanded(
              child: TabBarView(
                controller: _tabs,
                children: [
                  _tab(PoolKind.favorites, '新建收藏组'),
                  _tab(PoolKind.category, '新建分类'),
                  _tab(PoolKind.portfolio, '新建组合'),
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

  Widget _tab(PoolKind kind, String createLabel) {
    final store = widget.store;
    final lists = store.listsOf(kind);
    return Column(
      children: [
        Expanded(
          child: ListView(
            children: [
              for (final l in lists)
                ListTile(
                  title: Text(l.name),
                  subtitle: Text('${l.members.length} 只'),
                  trailing: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      TextButton(
                        onPressed: () {
                          store.selectList(l.id);
                          Navigator.pop(context);
                        },
                        child: const Text('打开'),
                      ),
                      TextButton(
                        onPressed: () => _editMembers(l),
                        child: const Text('成员'),
                      ),
                      if (l.id != defaultFavoritesId)
                        TextButton(
                          onPressed: () {
                            store.deleteList(l.id);
                            setState(() {});
                          },
                          child: const Text('删除'),
                        ),
                    ],
                  ),
                ),
            ],
          ),
        ),
        Align(
          alignment: Alignment.centerRight,
          child: TextButton(
            key: Key('poolCreate-$kind'),
            onPressed: () async {
              final name = await _askName(createLabel);
              if (name == null || name.isEmpty) return;
              store.createList(kind, name);
              setState(() {});
            },
            child: Text('+ $createLabel'),
          ),
        ),
      ],
    );
  }

  Future<String?> _askName(String title) {
    final c = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: TextField(
          controller: c,
          autofocus: true,
          decoration: const InputDecoration(hintText: '名称'),
          onSubmitted: (v) => Navigator.pop(ctx, v),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, c.text),
            child: const Text('确定'),
          ),
        ],
      ),
    );
  }

  Future<void> _editMembers(StockList list) async {
    final store = widget.store;
    final addCtrl = TextEditingController();
    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) {
          final live = store.lists.firstWhere((l) => l.id == list.id);
          return AlertDialog(
            title: Text('编辑「${live.name}」'),
            content: SizedBox(
              width: 360,
              height: 320,
              child: Column(
                children: [
                  TextField(
                    controller: addCtrl,
                    decoration: const InputDecoration(
                      hintText: '代码 名称(空格分隔) 回车添加',
                    ),
                    onSubmitted: (raw) {
                      final parts = raw.trim().split(RegExp(r'\s+'));
                      if (parts.isEmpty || parts.first.isEmpty) return;
                      final symbol = parts.first.toUpperCase();
                      final name = parts.length > 1
                          ? parts.sublist(1).join(' ')
                          : symbol;
                      store.addMember(
                        live.id,
                        Stock(symbol: symbol, name: name),
                      );
                      addCtrl.clear();
                      setLocal(() {});
                    },
                  ),
                  const SizedBox(height: 8),
                  Expanded(
                    child: ListView(
                      children: [
                        for (final s in live.members)
                          ListTile(
                            dense: true,
                            title: Text('${s.name}  ${s.symbol}'),
                            trailing: IconButton(
                              icon: const Icon(Icons.close, size: 16),
                              onPressed: () {
                                store.removeMember(live.id, s.symbol);
                                setLocal(() {});
                              },
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            actions: [
              FilledButton(
                onPressed: () => Navigator.pop(ctx),
                child: const Text('完成'),
              ),
            ],
          );
        },
      ),
    );
  }
}
