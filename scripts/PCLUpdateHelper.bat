@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 936 >nul
title PCLDownloader 一键更新 / 原地覆盖修复
set "LOG=%TEMP%\PCLUpdateHelper.log"
set "NEW=%TEMP%\PCLDownloader_new.exe"
set "GH=https://github.com/Player123-CPU/SuportCraftLuancher/releases/latest/download/PCLDownloader.exe"
set "M1=https://ghfast.top/"
set "M2=https://gh-proxy.com/"
set "M3=https://ghproxy.net/"

echo ============================================================
echo   PCLDownloader 一键更新 / 原地覆盖修复
echo   日志文件: %LOG%
echo ============================================================
echo [%date% %time%] PCLUpdateHelper start > "%LOG%"

REM ---------- 1. 定位当前 PCLDownloader.exe ----------
set "CUR="
if /I "%~1" NEQ "" set "CUR=%~1"
if not defined CUR if exist "%~dp0PCLDownloader.exe" set "CUR=%~dp0PCLDownloader.exe"
if not defined CUR (
  echo.
  echo 未在本脚本同目录找到 PCLDownloader.exe。
  echo 请把 PCLDownloader.exe 拖到本窗口后按回车，或粘贴它的完整路径：
  set /p "CUR=路径: "
)
if not defined CUR goto :noexe
set "CUR=%CUR:"=%"
if not exist "%CUR%" goto :noexe
for %%I in ("%CUR%") do (
  set "CURDIR=%%~dpI"
  set "CURNAME=%%~nxI"
)
echo 目标程序: %CUR%
echo [%date% %time%] CUR=%CUR% >> "%LOG%"

REM ---------- 2. 下载最新固定名版本（多镜像回退） ----------
echo.
echo 正在下载最新版 PCLDownloader.exe，请稍候...
if exist "%NEW%" del /F /Q "%NEW%" >nul 2>&1
call :dl "%M1%"
if not errorlevel 1 goto :gotnew
echo 线路1失败，尝试线路2...
call :dl "%M2%"
if not errorlevel 1 goto :gotnew
echo 线路2失败，尝试线路3...
call :dl "%M3%"
if not errorlevel 1 goto :gotnew
echo 线路3失败，尝试官方源...
call :dl ""
if not errorlevel 1 goto :gotnew
goto :dlfail

:gotnew
echo 下载完成，大小:
for %%F in ("%NEW%") do (
  echo   %%~zF 字节
  echo [%date% %time%] download ok size=%%~zF >> "%LOG%"
)

REM ---------- 3. 关闭正在运行的启动器（先优雅，后强制） ----------
echo.
echo 正在关闭正在运行的 PCLDownloader ...
taskkill /IM PCLDownloader.exe /T >nul 2>&1
set /a w=0
:waitproc
tasklist /FI "IMAGENAME eq PCLDownloader.exe" /NH 2>nul | find /I "PCLDownloader.exe" >nul
if errorlevel 1 goto :procgone
set /a w+=1
if %w% GEQ 15 goto :forcekill
ping 127.0.0.1 -n 2 >nul
goto :waitproc
:forcekill
echo 等待超时，强制结束进程...
taskkill /F /T /IM PCLDownloader.exe >nul 2>&1
ping 127.0.0.1 -n 3 >nul
:procgone
echo [%date% %time%] process gone >> "%LOG%"

REM ---------- 4. 备份并原地覆盖 ----------
echo.
echo 正在备份旧版本并覆盖...
if exist "%CUR%.bak" del /F /Q "%CUR%.bak" >nul 2>&1
copy /Y "%CUR%" "%CUR%.bak" >nul 2>&1
copy /Y "%NEW%" "%CUR%" >nul 2>&1
if not errorlevel 1 goto :copyok

echo 直接覆盖被占用或权限不足，尝试先改名旧文件...
if exist "%CUR%.old" del /F /Q "%CUR%.old" >nul 2>&1
ren "%CUR%" "%CURNAME%.old" >nul 2>&1
if errorlevel 1 goto :copyfail
copy /Y "%NEW%" "%CUR%" >nul 2>&1
if errorlevel 1 (
  ren "%CURNAME%.old" "%CURNAME%" >nul 2>&1
  goto :copyfail
)

:copyok
if exist "%CUR%.old" del /F /Q "%CUR%.old" >nul 2>&1
echo [%date% %time%] replace ok >> "%LOG%"
echo.
echo ============================================================
echo   覆盖成功，正在启动新版本...
echo ============================================================
start "" /D "%CURDIR%" "%CUR%"
del /F /Q "%NEW%" >nul 2>&1
echo.
echo 完成。旧版本备份为: %CUR%.bak
ping 127.0.0.1 -n 3 >nul
exit /b 0

:copyfail
echo [%date% %time%] COPY_FAIL >> "%LOG%"
echo.
echo ============================================================
echo   自动覆盖失败。可能原因：
echo   1. 杀毒软件/火绒正在占用或拦截，请暂时关闭后重试；
echo   2. 程序装在受保护目录，请右键本脚本“以管理员身份运行”；
echo   3. 仍有 PCLDownloader 进程未退出，请在任务管理器结束后重试。
echo.
echo   新版安装包已保留在:
echo   %NEW%
echo   可手动把它改名为 %CURNAME% 并覆盖到:
echo   %CURDIR%
echo ============================================================
explorer /select,"%NEW%"
pause
exit /b 1

:dlfail
echo [%date% %time%] DOWNLOAD_FAIL >> "%LOG%"
echo.
echo ============================================================
echo   下载失败（所有线路均不可用）。
echo   请用浏览器打开下载页手动下载固定名 PCLDownloader.exe：
echo   https://github.com/Player123-CPU/SuportCraftLuancher/releases/latest
echo   或使用加速前缀: https://ghfast.top/  + 上面的下载地址
echo ============================================================
pause
exit /b 1

:noexe
echo.
echo 未找到有效的 PCLDownloader.exe 路径。
echo 请把本脚本放到 PCLDownloader.exe 同一目录，或拖拽 exe 到本窗口。
echo [%date% %time%] NO_EXE >> "%LOG%"
pause
exit /b 1

REM ============ 下载子例程：%1=镜像前缀（空=官方） ============
:dl
set "PREFIX=%~1"
where curl >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try { Invoke-WebRequest -Uri ('%PREFIX%'+'%GH%') -OutFile $env:NEW -UseBasicParsing } catch { exit 1 }"
) else (
  curl -L --fail --retry 2 --connect-timeout 15 -o "%NEW%" "%PREFIX%%GH%"
)
if errorlevel 1 exit /b 1
if not exist "%NEW%" exit /b 1
for %%F in ("%NEW%") do if %%~zF LSS 1000000 exit /b 1
powershell -NoProfile -Command "try { $b=[IO.File]::ReadAllBytes($env:NEW)[0..1]; if($b[0]-ne77 -or $b[1]-ne90){ exit 1 } } catch { exit 1 }"
if errorlevel 1 exit /b 1
exit /b 0
