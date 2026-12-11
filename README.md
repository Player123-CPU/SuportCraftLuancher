# PCL 资源下载器

PCL 风格的 Minecraft 资源下载器，支持 MOD / 光影 / 材质包 / 整合包下载，兼容 PCL2 目录结构与版本隔离。

## 自动构建（推荐）

本仓库配置了 GitHub Actions，三平台产物自动构建，无需本地环境。

### 获取 Windows EXE（最常用）

1. 把代码 push 到 GitHub 仓库的 `main` 分支
2. 打开仓库的 **Actions** 标签页
3. 左侧点 **build-cross-platform**，右侧点 **Run workflow**（或等 push 自动触发）
4. 等 `Windows EXE` 这个 job 变成绿色 ✅
5. 点进这次运行，页面底部 **Artifacts** 区域下载 `PCLDownloader-windows`
6. 解压得到 `PCLDownloader.exe`，双击运行

### 发正式版本

打 tag 会自动创建 Release 并附上三平台产物：

```bash
git tag v1.26.7
git push origin v1.26.7
```

## 本地构建

### Windows

双击 `build_windows.bat`，或在命令行运行：

```cmd
python -m pip install -r requirements.txt
pyinstaller --noconfirm --onefile --windowed --icon SUCL.ico --name PCLDownloader --add-data "SUCL.ico;." --add-data "SUCL.png;." --hidden-import shiboken6 --hidden-import nbtlib --hidden-import requests main.py
```

产物：`dist\PCLDownloader.exe`

### Linux

```bash
chmod +x build_linux.sh && ./build_linux.sh
```

产物：`dist/PCLDownloader-linux/PCLDownloader` 与 `dist/PCLDownloader-linux.tar.gz`（详见 `README_LINUX.md`）。

### macOS

```bash
chmod +x build_macos.sh && ./build_macos.sh
```

产物：`dist/PCLDownloader.app` 与 `dist/PCLDownloader-macos.zip`（详见 `README_MACOS.md`）。

## 为什么不能在 Linux 上编出 Windows EXE

PyInstaller **不是交叉编译器**。它把「当前系统的 Python 解释器 + 依赖库」打包成可执行文件：

- `PySide6-Essentials` 里是 Qt 的平台专属二进制（`.dll` / `.so` / `.dylib`）
- `shiboken6` 是 C++ 绑定扩展，编译产物与平台强绑定
- Python 运行时本身也分平台

在 Linux 上跑 PyInstaller，只会产出 Linux ELF 文件，不可能变成 Windows PE 格式的 `.exe`。这不是配置问题，是工具链的物理边界。

所以正确做法是：**每个平台在各自的原生环境构建**，也就是本仓库 workflow 的做法。

## 依赖

- Python 3.12（3.9-3.13 均兼容）
- PySide6-Essentials 6.8.1
- requests >= 2.31.0
- nbtlib >= 2.0.4
- pyinstaller >= 6.0
