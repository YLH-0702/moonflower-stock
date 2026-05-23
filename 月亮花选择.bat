@echo off
title 月亮花选择 v0.5.1
setlocal enabledelayedexpansion
cd /d "%~dp0"
cls
echo =========================================
echo       月亮花选择 v0.5.1
echo =========================================
echo.
echo   1. 选股扫描 (全市场，约1-3分钟)
echo   2. 诊断 (逐关统计通过率)
echo   3. 止盈检查 (检查持仓触发条件)
echo   4. 回测 (历史策略表现评估)
echo   5. GUI 图形界面
echo   6. 复盘 (输入代码全面分析)
echo   7. 追踪检查 (关注列表告警)
echo   8. Web 界面 (浏览器运行)
echo   9. 安装依赖
echo   0. 退出
echo.
set /p choice=请选择 [0-9]:

if "%choice%"=="1" (cd /d "%~dp0core" && python _run_now.py && pause)
if "%choice%"=="2" (cd /d "%~dp0core" && python diagnose.py && pause)
if "%choice%"=="3" (cd /d "%~dp0core" && python run_example.py && pause)
if "%choice%"=="4" (cd /d "%~dp0core" && python backtest.py && pause)
if "%choice%"=="5" (cd /d "%~dp0core" && python gui_app.py && pause)
if "%choice%"=="6" (cd /d "%~dp0core" && set /p stock_code=输入股票代码: && python stock_review.py !stock_code! && pause)
if "%choice%"=="7" (cd /d "%~dp0core" && python stock_tracker.py && pause)
if "%choice%"=="8" (cd /d "%~dp0web" && start http://127.0.0.1:5000 && python web_app.py && pause)
if "%choice%"=="9" (pip install akshare pandas numpy flask && pause)
if "%choice%"=="0" exit
