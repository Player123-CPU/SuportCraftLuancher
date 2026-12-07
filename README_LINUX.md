# PCL 资源下载器 1.26.7 — Linux 版

面向 Linux（x86_64 / ARM64，如 Ubuntu、Debian、Fedora）的独立发行版本。源码内平台常量已锁定为 Linux，仅走 Linux 代码路径。

## 目录内容

| 文件 | 说明 |
| --- | --- |
| `main.py` | 启动器主程序（平台锁定 Linux） |
| `requirements.txt` | Python 依赖 |
| `SUCL.png` | 程序图标 |
| `build_linux.sh` | 一键 PyInstaller 打包脚本 |

## 从源码运行

```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

> 部分发行版需先安装 Qt 运行库与基础依赖（如 `libxcb`、`libgl1` 等），按报错补齐即可。

## 打包可执行文件

```bash
chmod +x build_linux.sh
./build_linux.sh
```

产物：`dist/PCLDownloader-linux`（onefile 可执行文件）。如需分发包，可再用 AppImage 工具链打包 `.AppImage`，或用 `dpkg` 制作 `.deb`。

## 路径与运行时约定

- 配置目录：`$XDG_CONFIG_HOME/PCLDownloader`（回退 `~/.config/PCLDownloader`）。
- 内置 JRE 走 Adoptium API，按本机 os/arch 拉取 Linux tar.gz，解压后自动补可执行位。
- 原生库后缀为 `.so`，natives 目录为 `natives-linux`。
- 游戏进程以独立会话（`start_new_session`）启动，不携带 Windows 控制台标志。

## 已知限制

- 未在真实 Linux 桌面运行验证；字体渲染、窗口磨砂、natives 实际加载需真机复核。
- ARM64 Linux 的 JRE 与对应 MC natives 需联网真机确认。
- 运行中的二进制不能原地覆盖，自动更新仅下载到更新目录并提示手动替换。
