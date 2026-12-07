# SuportCraftLuancher

PCL 风格 Minecraft 资源下载器（PySide6，Python 3.10+）。

## 功能
- MOD / 光影 / 材质包 / 整合包下载，兼容 PCL2 目录结构与版本隔离
- 存档管理、截图管理、版本管理
- 账号：离线登录 + 微软正版登录（设备码流程）
- 智能内存推荐、下载限速、主题与磨砂玻璃圆角界面
- 缺失 Java 运行时自动下载、启动器在线更新
- 跨平台：Windows / Linux / macOS

## 三个平台版本

| 平台 | 打包脚本 | 产物 | 说明 |
| --- | --- | --- | --- |
| Windows 10/11 | `build_windows.bat` | `dist\PCLDownloader.exe` | 见 `README_WINDOWS.md` |
| Linux（x86_64 / ARM64） | `build_linux.sh` | `dist/PCLDownloader-linux` | 见 `README_LINUX.md` |
| macOS（Intel / Apple Silicon） | `build_macos.sh` | `dist/PCLDownloader.app` | 见 `README_MACOS.md` |

## 从源码运行

```bash
pip install -r requirements.txt
python main.py
```

## GitHub Actions 构建

PySide6 / Python 应用**不能在 Linux 上交叉编译出 Windows EXE**：PyInstaller 不是交叉编译器，Qt 库、shiboken6 绑定、Python 运行时都是平台专属二进制。因此 `.github/workflows/build.yml` 在三个**原生 runner** 上分别打包：

| Job | Runner | 产物 artifact |
| --- | --- | --- |
| `windows` | `windows-latest` | `PCLDownloader-windows`（`.exe`） |
| `linux` | `ubuntu-latest` | `PCLDownloader-linux` |
| `macos` | `macos-latest` | `PCLDownloader-macos`（`.app`） |

推送 `main` 或在 Actions 页手动触发即可。**流水线跑通的前提**：仓库根目录已包含 `main.py` 与 `SUCL.ico` / `SUCL.png`。

## 目录

- `main.py` 主程序（三平台同源，各发行版仅锁定对应平台常量）
- `requirements.txt` Python 依赖
- `SUCL.ico` / `SUCL.png` 程序图标
- `build_windows.bat` / `build_linux.sh` / `build_macos.sh` 各平台打包脚本
- `README_WINDOWS.md` / `README_LINUX.md` / `README_MACOS.md` 分平台说明

## 当前源码入库状态

> 主程序 `main.py` 与图标二进制暂未通过当前在线连接器纳入仓库（连接器仅支持内联文本，无本地文件 / 二进制上传通道）。当前仓库已包含依赖清单、三平台打包脚本、分平台说明与三平台 CI 流水线。
>
> 补齐主程序与图标的可选方式：
> 1. 在本机配置勾选 `repo` 权限的 Personal Access Token 后用 `git push` 推送；
> 2. 在 GitHub 网页端 `Add file → Upload files` 上传 `main.py` 与图标；
> 3. 在已克隆仓库的设备上本机提交并推送。

## 已知限制

- 三版本均需在对应真实桌面复核：窗口磨砂 / 圆角、字体渲染、原生库（`.dll` / `.so` / `.dylib`）实际加载与游戏启动。
- macOS 分发前需 `codesign` 签名并按需公证；`.dmg` 未自动生成。
- Linux 分发包（`.AppImage` / `.deb`）需在对应系统另行打包。
