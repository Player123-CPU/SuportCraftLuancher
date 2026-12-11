#!/usr/bin/env bash
# ============================================================
# PCL 资源下载器 - Linux 版一键打包脚本
# 在已安装 Python 3.10+ 的 Linux 机器上运行：
#   chmod +x build_linux.sh && ./build_linux.sh
# 产物：dist/PCLDownloader-linux（onefile 可执行文件）
# 可选：再用 AppImage 工具链打包 .AppImage，或用 dpkg 打 .deb。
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
ICON_ARG=()
if [ -f "$ICON" ]; then
    ICON_ARG=(--icon "$ICON")
fi

python3 -m PyInstaller --noconfirm --onefile --windowed \
    "${ICON_ARG[@]}" \
    --name PCLDownloader-linux \
    --hidden-import shiboken6 \
    --hidden-import nbtlib \
    --hidden-import requests \
    --hidden-import PySide6.QtMultimedia \
    --collect-all PySide6.QtMultimedia \
    main.py

echo
echo "[3/3] 打包 tar.gz 与 SHA256 校验和..."
PKG="dist/PCLDownloader-linux"
mv dist/PCLDownloader-linux dist/PCLDownloader.bin
mkdir -p "$PKG"
mv dist/PCLDownloader.bin "$PKG/PCLDownloader"
[ -f README_LINUX.md ] && cp README_LINUX.md "$PKG/README.md" || true
[ -f SUCL.png ] && cp SUCL.png "$PKG/" || true
chmod +x "$PKG/PCLDownloader"
tar -C dist -czf dist/PCLDownloader-linux.tar.gz PCLDownloader-linux
( cd dist && sha256sum PCLDownloader-linux PCLDownloader-linux.tar.gz > SHA256SUMS.txt )

echo
echo "[完成] 可执行文件：dist/PCLDownloader-linux"
echo "[完成] 分发包：dist/PCLDownloader-linux.tar.gz"
echo "[完成] 校验和：dist/SHA256SUMS.txt"
