#!/usr/bin/env bash
# ============================================================
# PCL 资源下载器 - Linux / macOS 一键打包脚本
# 在已安装 Python 3.10+ 的 Linux 或 macOS 机器上运行：
#   chmod +x build_unix.sh && ./build_unix.sh
# 产物：dist/PCLDownloader（macOS 下为可执行文件，必要时再打包 .app/.dmg）
# ============================================================
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "[错误] 未检测到 python3，请先安装 Python 3.10+ 并加入 PATH。"
    exit 1
fi

echo "[1/2] 安装依赖..."
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

echo "[2/2] PyInstaller 打包..."
ICON="SUCL.png"
if [ ! -f "$ICON" ]; then
    ICON=""
fi

# macOS 与 Linux 的隐藏导入保持一致；图标仅在存在时传入
ICON_ARG=()
if [ -n "$ICON" ]; then
    ICON_ARG=(--icon "$ICON")
fi

python3 -m PyInstaller --noconfirm --onefile --windowed \
    "${ICON_ARG[@]}" \
    --name PCLDownloader \
    --add-data "SUCL.png:." \
    --add-data "SUCL.ico:." \
    --hidden-import shiboken6 \
    --hidden-import nbtlib \
    --hidden-import requests \
    main.py

echo
echo "[完成] 可执行文件位于：dist/PCLDownloader"
