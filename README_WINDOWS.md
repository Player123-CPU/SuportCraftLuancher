# PCL 资源下载器 1.26.7 — Windows 版

面向 Windows 10 / 11（x86_64 / ARM64）的独立发行版本。源码内平台常量已锁定为 Windows，仅走 Windows 代码路径。

## 目录内容

| 文件 | 说明 |
| --- | --- |
| `main.py` | 启动器主程序（平台锁定 Windows） |
| `requirements.txt` | Python 依赖 |
| `SUCL.ico` | Windows 程序图标 |
| `SUCL.png` | 备用图标 |
| `build_windows.bat` | 一键 PyInstaller 打包脚本 |

## 从源码运行

```bat
python -m pip install -r requirements.txt
python main.py
```

## 打包 EXE

双击 `build_windows.bat`，或在命令行执行：

```bat
python -m PyInstaller --noconfirm --onefile --windowed --icon SUCL.ico --name PCLDownloader --hidden-import shiboken6 --hidden-import nbtlib --hidden-import requests main.py
```

产物：`dist\PCLDownloader.exe`。

## 已知限制

- 自动下载的内置 JRE 为 Temurin 25 Windows 包；ARM64 Windows 需在实机确认对应 JRE 与 natives。
- 窗口磨砂通透度、圆角裁切、字体渲染需在真实 Windows 桌面复核。
