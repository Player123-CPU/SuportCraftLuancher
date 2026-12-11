#!/usr/bin/env bash
# ============================================================
# PCL 资源下载器 - macOS 版一键打包脚本
# 在已安装 Python 3.10+ 的 macOS 机器上运行：
#   chmod +x build_macos.sh && ./build_macos.sh
# 产物：dist/PCLDownloader.app（应用包）
# 说明：
#   - 首次在非本机分发前需 codesign 签名；公开发布还需公证（notarize）。
#   - 如需单文件可执行，把下面 --onedir 改为 --onefile，产物为 dist/PCLDownloader。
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

echo "[2/2] PyInstaller 打包（.app）..."
# macOS .app 只接受 .icns 作为图标；优先用 icns，缺失时回退 png（需 Pillow 自动转换）
ICON="SUCL.icns"
[ -f "$ICON" ] || ICON="SUCL.png"
ICON_ARG=()
if [ -f "$ICON" ]; then
    ICON_ARG=(--icon "$ICON")
fi

python3 -m PyInstaller --noconfirm --onedir --windowed \
    "${ICON_ARG[@]}" \
    --name PCLDownloader \
    --hidden-import shiboken6 \
    --hidden-import nbtlib \
    --hidden-import requests \
    --hidden-import PySide6.QtMultimedia \
    --collect-all PySide6.QtMultimedia \
    main.py

echo
echo "[3/3] 打包 zip 与 SHA256 校验和..."
cd dist
ditto -c -k --sequesterRsrc --keepParent PCLDownloader.app PCLDownloader-macos.zip
shasum -a 256 PCLDownloader-macos.zip > SHA256SUMS.txt
cd ..

echo
echo "[完成] 应用包位于：dist/PCLDownloader.app"
echo "[完成] 压缩包：dist/PCLDownloader-macos.zip"
echo "[完成] 校验和：dist/SHA256SUMS.txt"
echo "[提示] 分发给其他 Mac 前，请执行 codesign 签名并按需公证；"
echo "       未签名时用户首次打开需右键「打开」或在隐私与安全性中允许。"
