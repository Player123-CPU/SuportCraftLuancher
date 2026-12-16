# -*- coding: utf-8 -*-
"""Windows 自动更新器纯逻辑测试（不依赖 PySide6，也不真正执行 cmd）。"""
import json
import sys
import tempfile
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pcl_updater as up

FAILED = []


def check(name, cond, extra=""):
    print(("  PASS  " if cond else "  FAIL  ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        FAILED.append(name)


with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    cur = root / "Program Files" / "PCL Downloader" / "PCLDownloader.exe"
    new = root / "update" / "PCLDownloader_new.exe"
    cur.parent.mkdir(parents=True)
    new.parent.mkdir(parents=True)
    cur.write_bytes(b"old")
    new.write_bytes(b"new")
    marker = root / "update" / "update_pending.json"

    print("[1] 批处理生成")
    bat = up.build_windows_update_bat(
        new_exe=new,
        current_exe=cur,
        update_dir=new.parent,
        pid=12345,
        marker_path=marker,
    )
    check("包含等待 PID 逻辑", 'tasklist /FI "PID eq %PID%"' in bat and 'set "PID=12345"' in bat)
    check("包含复制重试", ":trycopy" in bat and "copy /Y" in bat)
    check("包含改名兜底", "ren " in bat and ".old" in bat)
    check("成功后删除断点标记", 'del /F /Q "%MARKER%"' in bat)
    check("失败保留新包", "PCLDownloader-new.exe" in bat)
    check("不使用 taskkill /T 自杀", "taskkill" not in bat.lower())
    check("使用 ASCII 代码页", "chcp 437" in bat)
    check("CRLF 行尾", "\r\n" in bat)

    weird = root / "100% 目录"
    weird.mkdir()
    weird_exe = weird / "PCLDownloader.exe"
    weird_exe.write_bytes(b"x")
    bat2 = up.build_windows_update_bat(
        new_exe=new, current_exe=weird_exe, update_dir=new.parent, pid=1
    )
    check("路径中的百分号被转义", "100%% 目录" in bat2)

    print("[2] 断点标记")
    written = up.write_pending_update(
        new.parent, new, "a" * 64, "1.35.1"
    )
    check("标记文件存在", written == marker and marker.exists())
    data = up.read_pending_update(new.parent)
    check("标记可读取", data and data["version"] == "1.35.1")
    check("初始未 dismissed", data["dismissed"] is False)

    up.mark_pending_dismissed(new.parent)
    data = up.read_pending_update(new.parent)
    check("可标记为稍后", data["dismissed"] is True)

    up.clear_pending_update(new.parent)
    check("可清除标记", up.read_pending_update(new.parent) is None)

    print("[3] 文件一致性")
    check("不同内容不一致", up.files_identical(cur, new) is False)
    same = root / "same.exe"
    same.write_bytes(new.read_bytes())
    check("相同内容一致", up.files_identical(new, same) is True)
    check("缺失文件不一致", up.files_identical(cur, root / "missing.exe") is False)

    print("[4] 脱离失败时走计划任务")
    bat_path = new.parent / "apply_update.bat"
    bat_path.write_text(bat, encoding="ascii")

    old_popen = up.subprocess.Popen
    old_run = up.subprocess.run
    calls = []

    def fail_popen(*args, **kwargs):
        raise OSError("job breakaway denied")

    def fake_run(args, **kwargs):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    up.subprocess.Popen = fail_popen
    up.subprocess.run = fake_run
    try:
        mode = up.launch_windows_updater(
            new.parent / "apply_update.bat", task_name="Test-PCL-Update"
        )
        check("返回计划任务模式", mode == "scheduled-task", mode)
        flat = [" ".join(c) for c in calls]
        check("创建一次性任务", any("/Create" in c and "Test-PCL-Update" in c for c in flat))
        check("立即运行任务", any("/Run" in c and "Test-PCL-Update" in c for c in flat))
        check("任务包含 bat 路径", any("apply_update.bat" in c for c in flat))
    finally:
        up.subprocess.Popen = old_popen
        up.subprocess.run = old_run

print()
if FAILED:
    print(f"FAILED {len(FAILED)}:")
    for name in FAILED:
        print("  -", name)
    sys.exit(1)
print("ALL PASSED")
