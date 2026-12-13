# -*- coding: utf-8 -*-
"""不依赖 PySide6 的静态校验：用 AST 检查改动点是否自洽。

PySide6 体积大、当前环境装不上，因此改为对源码做结构分析：
  - 新增符号（IconBatchLoader / _fetch_icon_bytes / resource_card_qss / 缓存变量）都已定义
  - 被引用的方法在类里确实存在
  - 没有残留对已删除符号（_space_breakdown）的调用
  - 线程名都已在 closeEvent 的收尾列表里登记
"""
import ast
import sys

SRC = "main.py"
src = open(SRC, encoding="utf-8").read()
tree = ast.parse(src)

FAILED = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        FAILED.append(name)


# 收集模块级定义
module_names = set()
for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        module_names.add(node.name)
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                module_names.add(t.id)
    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        module_names.add(node.target.id)

print("[A] 新增符号已定义")
for sym in ["_fetch_icon_bytes", "IconLoader", "IconBatchLoader", "SaveWorldScanThread",
            "resource_card_qss", "_RESOURCE_CARD_QSS_CACHE",
            "_ALIASES", "_JAVA_EXE_CACHE", "_find_java_executable_uncached"]:
    check(sym, sym in module_names)

print("[B] 已删除符号无残留引用")
# _space_breakdown 应完全消失
check("_space_breakdown 已移除", "_space_breakdown" not in src)
# _ALIAS_INDEX 应完全消失
check("_ALIAS_INDEX 已移除", "_ALIAS_INDEX" not in src)

print("[C] PCLDownloader 方法自洽")
main_cls = None
for node in tree.body:
    if isinstance(node, ast.ClassDef) and node.name == "PCLDownloader":
        main_cls = node
        break
check("找到 PCLDownloader", main_cls is not None)

methods = {n.name for n in main_cls.body if isinstance(n, ast.FunctionDef)}
for m in ["_start_version_size_scan", "_refresh_space_overview",
          "_on_icon_bytes", "_show_results", "_show_version_manager",
          "closeEvent", "_start_preload",
          "_save_stop_scan", "_save_refresh_worlds",
          "_save_on_worlds_scanned", "_save_on_worlds_failed", "_save_load_world"]:
    check(f"方法 {m}", m in methods)

# _space_breakdown 不应再是方法
check("_space_breakdown 不再是方法", "_space_breakdown" not in methods)

print("[D] 线程名已在 closeEvent 登记")
close_fn = next(n for n in main_cls.body
                if isinstance(n, ast.FunctionDef) and n.name == "closeEvent")
close_src = ast.get_source_segment(src, close_fn) or ""
for tname in ["icon_batch_thread", "ver_size_thread", "space_scan_thread",
              "_save_scan_thread"]:
    check(f"closeEvent 收尾 {tname}", tname in close_src)

print("[E] 结果页改用批量图标加载")
show_results = next(n for n in main_cls.body
                    if isinstance(n, ast.FunctionDef) and n.name == "_show_results")
sr_src = ast.get_source_segment(src, show_results) or ""
check("使用 IconBatchLoader", "IconBatchLoader" in sr_src)
check("不再逐卡 new IconLoader", "IconLoader(" not in sr_src)
check("用 icon_targets 定位回调", "icon_targets" in sr_src)

print("[F] 版本管理改为后台统计")
vm = next(n for n in main_cls.body
          if isinstance(n, ast.FunctionDef) and n.name == "_show_version_manager")
vm_src = ast.get_source_segment(src, vm) or ""
check("调用 _start_version_size_scan", "_start_version_size_scan" in vm_src)
check("主线程不再直接 dir_size", "dir_size(" not in vm_src)

print("[G] 设置页空间统计走后台")
rso = next(n for n in main_cls.body
           if isinstance(n, ast.FunctionDef) and n.name == "_refresh_space_overview")
rso_src = ast.get_source_segment(src, rso) or ""
check("创建扫描线程", "space_scan_thread" in rso_src)
check("主线程不再直接 dir_size", "dir_size(" not in rso_src.replace("dir_size(p)", ""))

print("[H] 关键函数存在且签名合理")
for fn_name, params in [
    ("_stream_download", {"url", "dest", "on_progress", "cancel_check", "low_speed_abort"}),
    ("_segment_download", {"url", "dest", "size", "on_progress", "cancel_check"}),
    ("fast_download", {"urls", "dest", "on_progress", "cancel_check", "size_hint"}),
    ("_remote_size", {"url", "headers", "timeout"}),
    ("dir_size", {"path"}),
    ("_rate_throttle", {"nbytes"}),
]:
    fn = next((n for n in tree.body
               if isinstance(n, ast.FunctionDef) and n.name == fn_name), None)
    check(f"{fn_name} 存在", fn is not None)
    if fn is not None:
        got = {a.arg for a in fn.args.args}
        check(f"{fn_name} 参数完整", params <= got, f"缺 {params - got}")

print("[I] AI 面板流式重绘已节流")


def _find_method(name):
    """在所有类里找同名方法（AI 面板不在 PCLDownloader 里）。"""
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
        for n in cls.body:
            if isinstance(n, ast.FunctionDef) and n.name == name:
                return n
    return None


for mname in ("_on_chunk", "_render_stream", "_flush_stream", "_bubble_html",
              "_stop_stream_timer"):
    check(f"方法 {mname}（全类）", _find_method(mname) is not None)

_on_chunk = _find_method("_on_chunk")
oc_src = ast.get_source_segment(src, _on_chunk) or "" if _on_chunk else ""
check("_on_chunk 不再直接 _render()", "_render()" not in oc_src)
check("_on_chunk 走 _render_stream", "_render_stream" in oc_src)
check("_on_chunk 用 list 累积", "_stream_parts" in oc_src)

_rs = _find_method("_render_stream")
# 只看函数体的代码语句（跳过 docstring），否则文档里描述"旧实现 setHtml"会被误判
rs_body = ""
if _rs is not None:
    for stmt in _rs.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue   # docstring
        rs_body += (ast.get_source_segment(src, stmt) or "") + "\n"
check("_render_stream 有节流定时器", "QTimer" in rs_body or "_STREAM" in rs_body)
check("_render_stream 不直接 setHtml", "setHtml" not in rs_body)

_fl = _find_method("_flush_stream")
fl_src = ast.get_source_segment(src, _fl) or "" if _fl else ""
check("_flush_stream 只重绘末尾气泡", "_bubble_html" in fl_src)

print("[J] 存档扫描已移出主线程")
for mname in ("_show_saves", "_save_refresh_worlds"):
    fn = next(n for n in main_cls.body
              if isinstance(n, ast.FunctionDef) and n.name == mname)
    body = ast.get_source_segment(src, fn) or ""
    check(f"{mname} 不再主线程 list_worlds", "list_worlds(" not in body)

_sw = next(n for n in main_cls.body
           if isinstance(n, ast.FunctionDef) and n.name == "_save_refresh_worlds")
sw_src = ast.get_source_segment(src, _sw) or ""
check("_save_refresh_worlds 创建后台线程", "SaveWorldScanThread" in sw_src)

print()
if FAILED:
    print(f"FAILED {len(FAILED)}:")
    for f in FAILED:
        print("  -", f)
    sys.exit(1)
print("ALL PASSED")
