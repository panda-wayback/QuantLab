import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../models.dart';
import '../theme.dart';

/// 搜索框:输入代码或名称,停顿后出现候选;回车选中候选,没有候选时按代码直接查询。
class SearchBox extends StatefulWidget {
  const SearchBox({
    super.key,
    required this.search,
    required this.label,
    required this.onSelected,
    required this.onSubmitCode,
  });

  /// 按代码或名称搜索股票的函数。
  final Future<List<Stock>> Function(String keyword) search;

  /// 当前股票的显示文字(如「浦发银行 600000.SH」),变化时写入输入框。
  final String label;

  final ValueChanged<Stock> onSelected;
  final ValueChanged<String> onSubmitCode;

  @override
  State<SearchBox> createState() => _SearchBoxState();
}

class _SearchBoxState extends State<SearchBox> {
  static const debounce = Duration(milliseconds: 250);

  late final TextEditingController _controller = TextEditingController(
    text: widget.label,
  );
  final FocusNode _focus = FocusNode();
  final LayerLink _link = LayerLink();
  final OverlayPortalController _overlay = OverlayPortalController();

  Timer? _timer;
  int _token = 0;
  List<Stock>? _results; // null:没有候选面板
  int _highlight = 0;
  bool _userEdited = false; // 文字是否是用户输入(而非选中候选/外部切换时程序设置)的
  bool _searching = false;
  bool _submitting = false; // 回车后正在按名称补搜,失焦时不要关掉

  @override
  void initState() {
    super.initState();
    _focus.addListener(_onFocus);
  }

  @override
  void didUpdateWidget(SearchBox old) {
    super.didUpdateWidget(old);
    if (old.label != widget.label) {
      _controller.text = widget.label;
      _userEdited = false;
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    _focus.dispose();
    _controller.dispose();
    super.dispose();
  }

  void _onFocus() {
    if (_focus.hasFocus) {
      _controller.selection = TextSelection(
        baseOffset: 0,
        extentOffset: _controller.text.length,
      );
    } else if (!_submitting) {
      _close();
    }
  }

  void _close() {
    _token++;
    _timer?.cancel();
    _searching = false;
    if (_results != null) setState(() => _results = null);
    if (_overlay.isShowing) _overlay.hide();
  }

  /// 仅含 ASCII 字母数字与点 → 当作股票代码;含中文等则按名称搜索。
  bool _looksLikeCode(String text) =>
      RegExp(r'^[A-Za-z0-9.]+$').hasMatch(text.trim());

  void _onChanged(String text) {
    _userEdited = true;
    final keyword = text.trim();
    final token = ++_token;
    _timer?.cancel();
    if (keyword.isEmpty) {
      _close();
      return;
    }
    setState(() {
      _searching = true;
      _results = _results; // 保留旧候选直到新结果到达,避免闪「无匹配」
    });
    if (!_overlay.isShowing) _overlay.show();
    _timer = Timer(debounce, () => _runSearch(keyword, token));
  }

  Future<void> _runSearch(String keyword, int token) async {
    try {
      final found = await widget.search(keyword);
      if (!mounted || token != _token) return;
      setState(() {
        _results = found;
        _highlight = 0;
        _searching = false;
      });
      if (!_overlay.isShowing) _overlay.show();
    } catch (_) {
      if (!mounted || token != _token) return;
      _close();
    }
  }

  void _select(Stock stock) {
    _controller.text = '${stock.name} ${stock.symbol}';
    _userEdited = false;
    _close();
    _focus.unfocus();
    widget.onSelected(stock);
  }

  Future<void> _submit() async {
    final results = _results;
    if (results != null && results.isNotEmpty) {
      _select(results[_highlight.clamp(0, results.length - 1)]);
      return;
    }
    // 文字是选中候选或外部切换股票时程序设置的「名称 代码」展示文字,用户没有再编辑过:
    // 不当作新代码提交,避免把展示文字整段发给后端。
    if (!_userEdited) {
      _close();
      _focus.unfocus();
      return;
    }
    final text = _controller.text.trim();
    if (text.isEmpty) return;

    // 中文名等:必须先搜索再打开,绝不把名称当成 /stocks/{symbol}。
    // 候选未到就回车(库忙搜索慢)时也走这条。
    if (!_looksLikeCode(text)) {
      _timer?.cancel();
      final token = ++_token;
      _submitting = true;
      setState(() => _searching = true);
      if (!_overlay.isShowing) _overlay.show();
      try {
        final found = await widget.search(text);
        if (!mounted || token != _token) return;
        if (found.isEmpty) {
          setState(() {
            _results = const [];
            _highlight = 0;
            _searching = false;
          });
          return;
        }
        _select(found.first);
      } catch (_) {
        if (!mounted || token != _token) return;
        setState(() => _searching = false);
        _close();
      } finally {
        _submitting = false;
      }
      return;
    }

    _close();
    _focus.unfocus();
    widget.onSubmitCode(text);
  }

  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    if (event is KeyUpEvent) return KeyEventResult.ignored;
    final results = _results;
    final key = event.logicalKey;
    if (key == LogicalKeyboardKey.escape && results != null) {
      _close();
      return KeyEventResult.handled;
    }
    if (results != null && results.isNotEmpty) {
      if (key == LogicalKeyboardKey.arrowDown) {
        setState(() => _highlight = (_highlight + 1) % results.length);
        return KeyEventResult.handled;
      }
      if (key == LogicalKeyboardKey.arrowUp) {
        setState(
          () => _highlight = (_highlight - 1 + results.length) % results.length,
        );
        return KeyEventResult.handled;
      }
    }
    return KeyEventResult.ignored;
  }

  Widget _panel(BuildContext context) {
    final results = _results ?? const <Stock>[];
    return CompositedTransformFollower(
      link: _link,
      targetAnchor: Alignment.bottomLeft,
      offset: const Offset(0, 6),
      child: Align(
        alignment: Alignment.topLeft,
        child: TextFieldTapRegion(
          child: Container(
            key: const Key('suggestions'),
            width: 340,
            padding: const EdgeInsets.symmetric(vertical: 6),
            decoration: BoxDecoration(
              color: AppColors.panelRaised,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AppColors.border),
              boxShadow: const [
                BoxShadow(
                  color: Color(0x66000000),
                  blurRadius: 18,
                  offset: Offset(0, 6),
                ),
              ],
            ),
            child: _searching && results.isEmpty
                ? const Padding(
                    padding: EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                    child: Text(
                      '搜索中…',
                      key: Key('searchLoading'),
                      style: TextStyle(color: AppColors.textSecondary),
                    ),
                  )
                : results.isEmpty
                    ? const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                        child: Text(
                          '无匹配股票',
                          style: TextStyle(color: AppColors.textSecondary),
                        ),
                      )
                    : Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          for (var i = 0; i < results.length; i++)
                            _item(results[i], i == _highlight),
                        ],
                      ),
          ),
        ),
      ),
    );
  }

  Widget _item(Stock s, bool active) {
    return MouseRegion(
      cursor: SystemMouseCursors.click,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () => _select(s),
        child: Container(
          color: active ? AppColors.accent.withValues(alpha: 0.18) : null,
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  s.name,
                  style: const TextStyle(color: AppColors.text, fontSize: 14),
                ),
              ),
              Text(
                s.symbol,
                style: numberStyle(color: AppColors.textSecondary),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return OverlayPortal(
      controller: _overlay,
      overlayChildBuilder: _panel,
      child: CompositedTransformTarget(
        link: _link,
        child: Focus(
          onKeyEvent: _onKey,
          child: TextField(
            key: const Key('searchField'),
            controller: _controller,
            focusNode: _focus,
            style: const TextStyle(fontSize: 14),
            decoration: const InputDecoration(
              hintText: '搜索股票代码或名称',
              prefixIcon: Icon(
                Icons.search,
                size: 18,
                color: AppColors.textSecondary,
              ),
              prefixIconConstraints: BoxConstraints(minWidth: 38),
            ),
            onChanged: _onChanged,
            onSubmitted: (_) {
              _submit();
            },
          ),
        ),
      ),
    );
  }
}
