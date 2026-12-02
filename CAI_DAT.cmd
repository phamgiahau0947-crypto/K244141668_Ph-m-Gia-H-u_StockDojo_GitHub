@echo off
chcp 65001 >nul
setlocal
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
title StockDojo - Cai dat

echo ==================================================
echo   StockDojo - CÀI ĐẶT (chỉ cần chạy một lần)
echo ==================================================
echo.

if exist ".venv\Scripts\python.exe" goto have_venv

rem Tìm Python 3.11 trở lên: ưu tiên trình khởi chạy "py", sau đó tới "python".
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul && set "PY=python"
if not defined PY goto no_python

echo [1/3] Tạo môi trường Python riêng cho dự án (thư mục .venv)...
%PY% -m venv .venv
if errorlevel 1 goto fail

:have_venv
echo [2/3] Cài thư viện theo requirements.txt (lần đầu mất vài phút, cần Internet)...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail

echo.
echo [3/3] Kiểm tra thư viện đã cài...
".venv\Scripts\python.exe" -c "import streamlit, pandas, altair, websockets, ssi_sdk, dotenv"
if errorlevel 1 goto fail

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo Đã tạo file .env từ .env.example - điền khóa SSI vào đây nếu có.
)

echo.
echo ==================================================
echo   CÀI ĐẶT HOÀN THÀNH
echo ==================================================
echo Bước tiếp theo:
echo   1. Nếu có khóa SSI FastConnect Data: mở file .env, điền SSI_API_KEY và SSI_API_SECRET.
echo      Không có khóa vẫn dùng được tab Phát lại với dữ liệu mẫu.
echo   2. Bấm đúp CHAY_APP.cmd để mở ứng dụng.
echo.
pause
exit /b 0

:no_python
echo.
echo ==================================================
echo   CÀI ĐẶT THẤT BẠI: không tìm thấy Python 3.11 trở lên
echo ==================================================
echo Tải Python tại https://www.python.org/downloads/
echo Khi cài, tích ô "Add python.exe to PATH", rồi bấm đúp lại CAI_DAT.cmd.
echo.
pause
exit /b 1

:fail
echo.
echo ==================================================
echo   CÀI ĐẶT THẤT BẠI
echo ==================================================
echo Xem thông báo lỗi phía trên. Thường do mất Internet khi tải thư viện:
echo kiểm tra kết nối rồi bấm đúp lại CAI_DAT.cmd. Nếu vẫn lỗi, xóa thư mục .venv rồi chạy lại.
echo.
pause
exit /b 1
