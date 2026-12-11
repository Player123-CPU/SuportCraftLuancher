@echo off
chcp 65001 >nul
REM ============================================================
REM  PCL 资源下载器 - Windows 一键打包脚本
REM  在已安装 Python 3.10+ 的 Windows 机器上双击运行即可。
REM  产物：dist\PCLDownloader.exe
REM ============================================================

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python，请先安装 Python 3.10+ 并加入 PATH。
    pause
    exit /b 1
)

echo [1/2] 安装依赖...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 goto :fail

echo [2/2] PyInstaller 打包...
python -m PyInstaller --noconfirm --onefile --windowed ^
    --icon SUCL.ico --name PCLDownloader ^
    --add-data "SUCL.ico;." ^
    --add-data "SUCL.png;." ^
    --hidden-import shiboken6 ^
    --hidden-import nbtlib ^
    --hidden-import requests ^
    --hidden-import PySide6.QtMultimedia ^
    --collect-all PySide6.QtMultimedia ^
    main.py
if errorlevel 1 goto :fail

echo.
echo [完成] 可执行文件位于：dist\PCLDownloader.exe
pause
exit /b 0

:fail
echo.
echo [失败] 打包过程出错，请把上方报错反馈。
pause
exit /b 1
