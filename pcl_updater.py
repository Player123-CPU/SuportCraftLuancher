# -*- coding: utf-8 -*-
"""Windows 原地更新器辅助逻辑。

为什么单独成模块：
- 批处理生成、断点标记、哈希比较和进程脱离都可以在不导入 PySide6 的情况下单测；
- 主程序只负责 UI 与下载，真正的“退出后覆盖”由独立脚本/计划任务完成。

注意：本模块只使用标准库，PyInstaller 会自动把它打进 onefile 产物。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

WINDOWS_TASK_NAME = "PCLDownloader-Update"

# Win32 进程创建标志。
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
DETACHED_PROCESS = 0x00000008
CREATE_NO_WINDOW = 0x08000000

# 等待主进程退出的最长时间（秒）。批处理内每秒轮询一次。
WAIT_EXIT_SECONDS = 120
# 文件被占用时的复制重试次数（约 90 秒）。
COPY_RETRIES = 90


def sha256_file(path: os.PathLike | str, chunk_size: int = 1024 * 1024) -> str:
    """计算文件 SHA256；文件不存在时抛出 FileNotFoundError。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            h.update(chunk)
    return h.hexdigest()


def write_pending_update(
    update_dir: os.PathLike | str,
    new_exe: os.PathLike | str,
    expected_sha256: str = "",
    new_version: str = "",
) -> Path:
    """写入“已下载但尚未完成替换”的断点标记。"""
    update_dir = Path(update_dir)
    update_dir.mkdir(parents=True, exist_ok=True)
    marker = update_dir / "update_pending.json"
    data = {
        "path": str(Path(new_exe).resolve()),
        "sha256": (expected_sha256 or "").strip().lower(),
        "version": str(new_version or "").strip(),
        "created_at": time.time(),
        "dismissed": False,
    }
    marker.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return marker


def read_pending_update(update_dir: os.PathLike | str) -> Optional[dict]:
    """读取断点标记；损坏或不存在时返回 None。"""
    marker = Path(update_dir) / "update_pending.json"
    if not marker.exists():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def clear_pending_update(update_dir: os.PathLike | str) -> None:
    marker = Path(update_dir) / "update_pending.json"
    try:
        marker.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def mark_pending_dismissed(update_dir: os.PathLike | str) -> None:
    """用户在启动恢复弹窗中选择“稍后”后，不再每次启动打扰。"""
    marker = Path(update_dir) / "update_pending.json"
    data = read_pending_update(update_dir)
    if data is None:
        return
    data["dismissed"] = True
    try:
        marker.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def files_identical(a: os.PathLike | str, b: os.PathLike | str) -> bool:
    """先比大小，再比哈希；用于判断当前 exe 是否已经是新包。"""
    pa, pb = Path(a), Path(b)
    if not pa.is_file() or not pb.is_file():
        return False
    try:
        if pa.stat().st_size != pb.stat().st_size:
            return False
        return sha256_file(pa) == sha256_file(pb)
    except OSError:
        return False


def _batch_path(path: os.PathLike | str) -> str:
    """批处理路径转义：Windows 路径里的 % 必须写成 %%。"""
    return str(Path(path).resolve()).replace("%", "%%")


def build_windows_update_bat(
    *,
    new_exe: os.PathLike | str,
    current_exe: os.PathLike | str,
    update_dir: os.PathLike | str,
    pid: int = 0,
    marker_path: Optional[os.PathLike | str] = None,
    task_name: str = WINDOWS_TASK_NAME,
    wait_seconds: int = WAIT_EXIT_SECONDS,
    copy_retries: int = COPY_RETRIES,
) -> str:
    """生成纯 ASCII 的 Windows 更新批处理。

    设计要点：
    1. 不使用 ``taskkill /T``：更新脚本本身是主进程的子进程，/T 会把脚本一起杀掉；
       主程序点击更新后会自行 close，这里只轮询等待退出。
    2. 复制失败时先把旧 exe 改名（Windows 允许改名正在运行的 exe），再放新文件；
       改名后复制失败会把旧文件改回，避免启动器丢失。
    3. 成功后删除新包、断点标记和计划任务；失败时保留新包与标记，便于下次恢复。
    """
    new = _batch_path(new_exe)
    cur = _batch_path(current_exe)
    cur_dir = _batch_path(Path(current_exe).parent)
    cur_name = Path(current_exe).name
    update_dir_b = _batch_path(update_dir)
    log = _batch_path(Path(update_dir) / "apply_update.log")
    marker = _batch_path(marker_path) if marker_path else ""
    pid_text = str(int(pid or 0))
    wait_seconds = max(10, int(wait_seconds))
    copy_retries = max(10, int(copy_retries))

    lines = [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        "chcp 437 >nul",
        f'set "NEW={new}"',
        f'set "CUR={cur}"',
        f'set "CURDIR={cur_dir}"',
        f'set "CURNAME={cur_name}"',
        f'set "UPDATE_DIR={update_dir_b}"',
        f'set "LOG={log}"',
        f'set "MARKER={marker}"',
        f'set "TASKNAME={task_name}"',
        f'set "PID={pid_text}"',
        "echo [%time%] updater started >>\"%LOG%\"",
        "set /a waits=0",
        ":wait",
        "if \"%PID%\"==\"0\" goto copy",
        "tasklist /FI \"PID eq %PID%\" /NH 2>nul | findstr /R /C:\" %PID% \" >nul",
        "if errorlevel 1 goto copy",
        "set /a waits+=1",
        f"if %waits% geq {wait_seconds} goto copy",
        "ping 127.0.0.1 -n 2 >nul",
        "goto wait",
        ":copy",
        "echo [%time%] process exited or wait timeout, copying >>\"%LOG%\"",
        "set /a tries=0",
        ":trycopy",
        "copy /Y \"%NEW%\" \"%CUR%\" >nul 2>&1",
        "if not errorlevel 1 goto ok",
        "set /a tries+=1",
        f"if %tries% lss {copy_retries} (",
        "    ping 127.0.0.1 -n 2 >nul",
        "    goto trycopy",
        ")",
        "echo [%time%] direct copy failed, trying rename fallback >>\"%LOG%\"",
        "if exist \"%CUR%.old\" del /F /Q \"%CUR%.old\" >nul 2>&1",
        "ren \"%CUR%\" \"%CURNAME%.old\" >nul 2>&1",
        "if errorlevel 1 goto fail",
        "copy /Y \"%NEW%\" \"%CUR%\" >nul 2>&1",
        "if errorlevel 1 (",
        "    move /Y \"%CUR%.old\" \"%CUR%\" >nul 2>&1",
        "    goto fail",
        ")",
        ":ok",
        "echo [%time%] replace succeeded, starting new version >>\"%LOG%\"",
        "if exist \"%CUR%.old\" del /F /Q \"%CUR%.old\" >nul 2>&1",
        "if not \"%MARKER%\"==\"\" if exist \"%MARKER%\" del /F /Q \"%MARKER%\" >nul 2>&1",
        "del /F /Q \"%NEW%\" >nul 2>&1",
        "schtasks /Delete /TN \"%TASKNAME%\" /F >nul 2>&1",
        "start \"\" /D \"%CURDIR%\" \"%CUR%\"",
        "goto cleanup",
        ":fail",
        "echo [%time%] replace failed after retries; new package and marker kept >>\"%LOG%\"",
        "copy /Y \"%NEW%\" \"%CURDIR%\\PCLDownloader-new.exe\" >nul 2>&1",
        "schtasks /Delete /TN \"%TASKNAME%\" /F >nul 2>&1",
        "start \"\" /D \"%CURDIR%\" \"%CUR%\"",
        ":cleanup",
        "ping 127.0.0.1 -n 2 >nul",
        "del /F /Q \"%~f0\" >nul 2>&1",
        "endlocal",
        "exit /b 0",
    ]
    return "\r\n".join(lines) + "\r\n"


def launch_windows_updater(
    bat_path: os.PathLike | str,
    task_name: str = WINDOWS_TASK_NAME,
) -> str:
    """启动更新脚本，返回实际使用的脱离方式。

    优先 CREATE_BREAKAWAY_FROM_JOB：PyInstaller onefile 引导器可能把主进程放进
    作业对象，父进程退出时会连带杀掉普通子进程。若作业禁止 breakaway，
    再用当前用户的一次性计划任务启动，任务进程不属于启动器作业。
    """
    bat_path = Path(bat_path).resolve()
    if not bat_path.is_file():
        raise FileNotFoundError(str(bat_path))

    flags = (
        CREATE_BREAKAWAY_FROM_JOB
        | DETACHED_PROCESS
        | CREATE_NO_WINDOW
    )
    try:
        subprocess.Popen(
            ["cmd", "/c", str(bat_path)],
            cwd=str(bat_path.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
        return "breakaway"
    except OSError:
        pass

    # 计划任务兜底：先清理同名旧任务，再创建一次性任务并立即运行。
    no_window = CREATE_NO_WINDOW
    for args in (
        ["schtasks", "/End", "/TN", task_name],
        ["schtasks", "/Delete", "/TN", task_name, "/F"],
    ):
        try:
            subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=no_window,
                check=False,
            )
        except OSError:
            pass

    tr_value = f'cmd /c "{bat_path}"'
    subprocess.run(
        [
            "schtasks", "/Create",
            "/TN", task_name,
            "/TR", tr_value,
            "/SC", "ONCE",
            "/ST", "23:59",
            "/F",
            "/IT",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=no_window,
        check=True,
    )
    subprocess.run(
        ["schtasks", "/Run", "/TN", task_name],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=no_window,
        check=True,
    )
    return "scheduled-task"
