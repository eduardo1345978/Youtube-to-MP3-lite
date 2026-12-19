@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo  Aktualizujem yt-dlp (YouTube sa casto meni)...
python -m pip install --upgrade --quiet "yt-dlp[default]" >nul 2>nul
start "" pythonw "youtube_na_mp3.pyw"
