# PCL 资源下载器 1.26.7 — macOS 版

面向 macOS（Intel x86_64 / Apple Silicon arm64）的独立发行版本。源码内平台常量已锁定为 macOS，仅走 macOS 代码路径。

## 目录内容

| 文件 | 说明 |
| --- | --- |
| `main.py` | 启动器主程序（平台锁定 macOS） |
| `requirements.txt` | Python 依赖 |
| `SUCL.png` | 程序图标 |
| `build_macos.sh` | 一键 PyInstaller 打包脚本（产出 `.app`） |

## 从源码运行

```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

> Apple Silicon 上如用 Homebrew Python，注意 Qt 与架构一致性；必要时在终端用 `arch -arm64` 启动。

## 打包应用包

```bash
chmod +x build_macos.sh
./build_macos.sh
```

产物：`dist/PCLDownloader.app`。如需单文件可执行，把脚本中 `--onedir` 改为 `--onefile`。

## 路径与运行时约定

- 配置目录：`~/Library/Application Support/PCLDownloader`。
- 内置 JRE 走 Adoptium API，按本机 os/arch 拉取 macOS tar.gz（Intel 取 x64，Apple Silicon 取 aarch64）。
- 原生库后缀为 `.dylib`，natives 目录为 `natives-osx`。
- Java 搜索覆盖 `/Library/Java/JavaVirtualMachines`、Homebrew Cellar 等 macOS 布局。

## 已知限制

- **签名 / 公证**：脚本只完成打包；分发给其他 Mac 前需 `codesign` 签名，公开发布还需 Apple 公证（notarize），本轮未实现。
- **`.dmg` 安装包**：未自动生成，需在签名后用磁盘工具或 `hdiutil` 制作。
- 未在真实 macOS 桌面运行验证；字体渲染、窗口磨砂、natives 实际加载、Apple Silicon 兼容性需真机复核。
- 运行中的二进制不能原地覆盖，自动更新仅下载到更新目录并提示手动替换。
