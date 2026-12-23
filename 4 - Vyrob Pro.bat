@echo off
chcp 65001 >nul
title YouTube na MP3 Pro - vyrabam aplikaciu
cd /d "%~dp0"
echo  === 1/3 Kniznice ===
python -m pip install --quiet -r requirements.txt
python -m pip install --upgrade --quiet "yt-dlp[default]"
if errorlevel 1 ( echo Chyba pri instalacii. & pause & exit /b )
for /f "delims=" %%i in ('python -c "import deno;print(deno.find_deno_bin())"') do set DENO=%%i

echo  === 2/3 Balim Pro (trva par minut) ===
rem Pro pouziva jadro obycajnej verzie - ako .py ho PyInstaller najde a pribali
copy /y youtube_na_mp3.pyw youtube_na_mp3.py >nul
python -m PyInstaller --noconfirm --clean --windowed --onedir --noupx ^
  --name "YouTube na MP3 Pro" ^
  --icon "ikona_pro.ico" ^
  --version-file "verzia_pro.txt" ^
  --paths . ^
  --hidden-import youtube_na_mp3 ^
  --add-data "ikona_pro.ico;." ^
  --add-binary "%DENO%;." ^
  --collect-all yt_dlp ^
  --collect-all yt_dlp_ejs ^
  --collect-all imageio_ffmpeg ^
  --exclude-module pygame ^
  youtube_na_mp3_pro.pyw
if errorlevel 1 ( echo Balenie zlyhalo. & pause & exit /b )
del youtube_na_mp3.py

echo  === 3/3 Instalator ===
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe
if "%ISCC%"=="" (
    echo  Inno Setup nie je - program je hotovy v  dist\YouTube na MP3 Pro
    pause & exit /b
)
"%ISCC%" /Q instalator_pro.iss
echo.
echo  HOTOVO!  "YouTube na MP3 Pro - Instalator.exe"
pause
