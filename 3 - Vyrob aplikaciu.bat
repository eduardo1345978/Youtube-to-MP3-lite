@echo off
chcp 65001 >nul
title YouTube na MP3 - vyrabam aplikaciu
cd /d "%~dp0"
echo  === 1/4 Aktualizujem kniznice a PyInstaller ===
python -m pip install --quiet -r requirements.txt
python -m pip install --upgrade --quiet "yt-dlp[default]"
if errorlevel 1 ( echo Chyba pri instalacii. & pause & exit /b )

rem cesta k deno.exe, ktory treba pribalit vedla programu
for /f "delims=" %%i in ('python -c "import deno;print(deno.find_deno_bin())"') do set DENO=%%i

echo  === 2/4 Balim program (trva par minut) ===
rem --onedir   = priecinok namiesto 1 samorozbalovacieho .exe (antivirusy ho menej podozrievaju, startuje rychlo)
rem --noupx    = nekomprimovat (komprimovane .exe vyzeraju pre antivirusy podozrivo)
rem --version-file = autor, popis a verzia vo Vlastnostiach suboru
python -m PyInstaller --noconfirm --clean --windowed --onedir --noupx ^
  --name "YouTube na MP3" ^
  --icon "ikona.ico" ^
  --version-file "verzia.txt" ^
  --add-data "ikona.ico;." ^
  --add-binary "%DENO%;." ^
  --collect-all yt_dlp ^
  --collect-all yt_dlp_ejs ^
  --collect-all imageio_ffmpeg ^
  --collect-all pygame ^
  --collect-all tkinterdnd2 ^
  youtube_na_mp3.pyw
if errorlevel 1 ( echo Balenie zlyhalo. & pause & exit /b )

echo  === 3/4 Hladam Inno Setup (na vyrobu instalatora) ===
set ISCC=
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe
if "%ISCC%"=="" (
    echo  Inno Setup nie je nainstalovany, instalujem cez winget...
    winget install -e --id JRSoftware.InnoSetup --scope user --accept-package-agreements --accept-source-agreements
    if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe
    if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
)

echo  === 4/4 Vyrabam instalator ===
if "%ISCC%"=="" (
    echo  Inno Setup sa nepodarilo najst. Program je aj tak hotovy v priecinku:
    echo     dist\YouTube na MP3
    echo  Cely tento priecinok mozes skopirovat dedkovi a spustit "YouTube na MP3.exe".
    pause
    exit /b
)
"%ISCC%" /Q instalator.iss
if errorlevel 1 ( echo Instalator sa nepodarilo vyrobit. & pause & exit /b )

echo.
echo  HOTOVO!  Vedla tohto suboru je  "YouTube na MP3 - Instalator.exe"
echo  Ten skopiruj dedkovi a spusti. Nainstaluje sa ako normalny program
echo  (ponuka Start, ikona na ploche, da sa odinstalovat v Nastaveniach).
pause
