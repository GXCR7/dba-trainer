@echo off
chcp 65001 >nul
rem DBA 慢查询诊疗台 —— Windows 本地启动（等价于 python run.py）
cd /d "%~dp0"

echo [1/2] 检查依赖 ...
python -c "import fastapi, uvicorn" 2>nul
if errorlevel 1 (
  echo     依赖缺失，正在安装 requirements.txt ...
  python -m pip install -r requirements.txt
)

echo [2/2] 启动服务（Ctrl+C 停止）...
python run.py
pause
