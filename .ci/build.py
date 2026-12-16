# -*- coding: utf-8 -*-
"""在 src 目录中按该版本原有 build.yml 的等价参数构建当前平台产物，输出到 ../out。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def run(cmd, cwd=None):
    print("RUN:", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def main():
    platform = sys.argv[1].strip().lower()
    src = Path.cwd().resolve()
    out_dir = src.parent / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    yml = (src / ".github/workflows/build.yml").read_text(encoding="utf-8", errors="replace")
    has_qtmm = "--hidden-import PySide6.QtMultimedia" in yml
    has_llama = "--collect-all llama_cpp" in yml

    base = ["pyinstaller", "--noconfirm"]
    if platform == "windows":
        args = base + [
            "--onefile", "--windowed",
            "--icon", "SUCL.ico", "--name", "PCLDownloader",
            "--add-data", "SUCL.ico;.",
            "--add-data", "SUCL.png;.",
            "--hidden-import", "shiboken6",
            "--hidden-import", "nbtlib",
            "--hidden-import", "requests",
        ]
        if has_qtmm:
            args += ["--hidden-import", "PySide6.QtMultimedia",
                     "--collect-all", "PySide6.QtMultimedia"]
        if has_llama:
            args += ["--collect-all", "llama_cpp"]
        args += ["main.py"]
        run(args, cwd=src)
        out = src / "dist" / "PCLDownloader.exe"
        if not out.is_file() or out.stat().st_size < 10 * 1024 * 1024:
            raise SystemExit(f"build failed: {out}")
        shutil.copy2(out, out_dir / "PCLDownloader.exe")
        print("WINDOWS OK", (out_dir / "PCLDownloader.exe").stat().st_size)
    elif platform == "linux":
        args = base + [
            "--onefile", "--windowed",
            "--icon", "SUCL.png", "--name", "PCLDownloader-linux",
            "--add-data", "SUCL.png:.",
            "--add-data", "SUCL.ico:.",
            "--hidden-import", "shiboken6",
            "--hidden-import", "nbtlib",
            "--hidden-import", "requests",
        ]
        if has_qtmm:
            args += ["--hidden-import", "PySide6.QtMultimedia",
                     "--collect-all", "PySide6.QtMultimedia"]
        if has_llama:
            args += ["--collect-all", "llama_cpp"]
        args += ["main.py"]
        run(args, cwd=src)
        out = src / "dist" / "PCLDownloader-linux"
        if not out.is_file() or out.stat().st_size < 10 * 1024 * 1024:
            raise SystemExit(f"build failed: {out}")
        os.chmod(out, 0o755)
        shutil.copy2(out, out_dir / "PCLDownloader-linux")
        os.chmod(out_dir / "PCLDownloader-linux", 0o755)
        print("LINUX OK", (out_dir / "PCLDownloader-linux").stat().st_size)
    elif platform == "macos":
        args = base + [
            "--onedir", "--windowed",
            "--icon", "SUCL.icns", "--name", "PCLDownloader",
            "--add-data", "SUCL.png:.",
            "--add-data", "SUCL.ico:.",
            "--hidden-import", "shiboken6",
            "--hidden-import", "nbtlib",
            "--hidden-import", "requests",
        ]
        if has_qtmm:
            args += ["--hidden-import", "PySide6.QtMultimedia",
                     "--collect-all", "PySide6.QtMultimedia"]
        if has_llama:
            args += ["--collect-all", "llama_cpp"]
        args += ["main.py"]
        run(args, cwd=src)
        app = src / "dist" / "PCLDownloader.app"
        if not app.is_dir():
            raise SystemExit(f"build failed: {app}")
        zip_out = out_dir / "PCLDownloader-macos.zip"
        run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent",
             "PCLDownloader.app", str(zip_out)], cwd=src / "dist")
        if not zip_out.is_file() or zip_out.stat().st_size < 10 * 1024 * 1024:
            raise SystemExit(f"zip failed: {zip_out}")
        print("MACOS OK", zip_out.stat().st_size)
    else:
        raise SystemExit("unknown platform: " + platform)


if __name__ == "__main__":
    main()
