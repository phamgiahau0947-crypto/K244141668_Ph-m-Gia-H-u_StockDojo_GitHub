@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title StockDojo

if not exist ".venv\Scripts\python.exe" (
    echo Chưa cài đặt. Bấm đúp CAI_DAT.cmd trước, đợi báo CÀI ĐẶT HOÀN THÀNH rồi mới chạy file này.
    echo.
    pause
    exit /b 1
)

echo Đang mở StockDojo tại http://localhost:8501 - trình duyệt sẽ tự mở.
echo Giữ cửa sổ này trong lúc dùng ứng dụng. Đóng cửa sổ này là tắt ứng dụng.
echo.
".venv\Scripts\python.exe" -m streamlit run "src\app\main.py"
pause
