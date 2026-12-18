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


def _write_text_atomic(path: Path, text: str) -> None:
    """先写同目录临时文件再原子替换，避免写入中断留下半截 JSON 标记。"""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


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
    _write_text_atomic(
        marker, json.dumps(data, ensure_ascii=False, indent=2)
    )
    return marker


def read_pending_update(update_dir: os.PathLike | str) -> Optional[dict]:
    """读取断点标记；损坏或不存在时返回 None（损坏文件会被顺手清理）。"""
    marker = Path(update_dir) / "update_pending.json"
    if not marker.exists():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        # 原子写入下出现损坏说明文件确实异常，清理掉避免每次启动都读到坏标记。
        try:
            marker.unlink()
        except OSError:
            pass
        return None
    if not isinstance(data, dict):
        try:
            marker.unlink()
        except OSError:
            pass
        return None
    return data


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
        _write_text_atomic(
            marker, json.dumps(data, ensure_ascii=False, indent=2)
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


def _is_ascii_text(text: str) -> bool:
    try:
        str(text).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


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
    """生成 Windows 更新批处理（默认 ASCII；路径含非 ASCII 字符时切 UTF-8 代码页）。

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
    # 文件名同样需要转义 %，否则 ren "%CUR%" "%CURNAME%.old" 的目标会与
    # 清理/回滚使用的 "%CUR%.old" 不一致，导致旧版备份残留或无法回滚。
    cur_name = Path(current_exe).name.replace("%", "%%")
    update_dir_b = _batch_path(update_dir)
    log = _batch_path(Path(update_dir) / "apply_update.log")
    marker = _batch_path(marker_path) if marker_path else ""
    task_name = str(task_name).replace("%", "%%")
    pid_text = str(int(pid or 0))
    wait_seconds = max(10, int(wait_seconds))
    copy_retries = max(10, int(copy_retries))

    lines = [
        "@echo off",
        "setlocal DisableDelayedExpansion",
        "chcp 437 >nul",
    ]
    # 安装目录/用户名含中文等非 ASCII 字符时，437 代码页会把路径解析成乱码。
    # 在真正执行路径相关命令前切到 UTF-8 代码页（调用方需以 UTF-8 写入批处理）。
    if not all(_is_ascii_text(v) for v in (
            new, cur, cur_dir, cur_name, update_dir_b, log, marker, task_name)):
        lines.append("chcp 65001 >nul")
    lines += [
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

    注意：不能加 DETACHED_PROCESS。实测 Windows 下 cmd 在 DETACHED_PROCESS
    （无控制台）模式执行管道（如批处理里的 ``tasklist | findstr``）会永久挂起，
    更新脚本卡在等待循环里永远不会替换文件。CREATE_NO_WINDOW 已足够隐藏窗口，
    且保留了批处理可用的控制台与管道。
    """
    bat_path = Path(bat_path).resolve()
    if not bat_path.is_file():
        raise FileNotFoundError(str(bat_path))

    flags = CREATE_BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW
    # cmd /c 对含 & ^ ( ) % ! 等元字符的绝对路径会错误拆句，导致批处理根本
    # 没被执行；此时改用同目录相对文件名（cwd 已是批处理所在目录）。
    bat_str = str(bat_path)
    if any(ch in bat_str for ch in '&|<>^()%!",;='):
        cmd_args = ["cmd", "/c", bat_path.name]
    else:
        cmd_args = ["cmd", "/c", bat_str]
    try:
        subprocess.Popen(
            cmd_args,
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

    # 计划任务 /TR 里的 cmd /c 需要双层引号：路径含 & ^ ( ) 等元字符时，
    # 单层引号会被 cmd 剥掉导致拆句；""path"" 才能保证路径整体带引号执行。
    tr_value = f'cmd /c ""{bat_path}""'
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
