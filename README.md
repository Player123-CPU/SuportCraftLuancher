# SuportCraftLuancher

PCL 风格 Minecraft 资源下载器（PySide6）。

## 功能
- MOD / 光影 / 材质包 / 整合包下载，兼容 PCL2 目录结构与版本隔离
- 存档管理、截图管理、版本管理
- 账号：离线登录 + 微软正版登录
- 智能内存推荐、下载限速、主题与磨砂玻璃圆角界面
- 缺失 Java 运行时自动下载、启动器在线更新

## 运行

```
pip install -r requirements.txt
python main.py
```

## 打包（Windows）

安装依赖后用 PyInstaller 打包为单文件 EXE（图标 SUCL.ico，console=False）。

## 目录

- `main.py` 主程序
- `requirements.txt` Python 依赖
- `SUCL.ico` / `SUCL.png` 程序图标

> 主程序源码与图标随 Windows 打包 / 本机 git 推送流程一并纳入仓库。
