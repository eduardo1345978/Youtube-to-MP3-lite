@echo off
chcp 65001 >nul
title YouTube na MP3 - instalacia
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo  Python nie je nainstalovany!
    echo  Stiahni ho z https://www.python.org/downloads/
    echo  a pri instalacii ZASKRTNI "Add python.exe to PATH".
    pause
    exit /b
)
echo  === Instalujem potrebne kniznice ===
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install --upgrade "yt-dlp[default]"
echo.
echo  Hotovo! Mozes spustit  2 - Spusti.bat  alebo si vyrobit instalator cez  3 - Vyrob aplikaciu.bat
pause
