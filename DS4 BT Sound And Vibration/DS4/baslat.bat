@echo off
setlocal
cd /d "%~dp0"
rem Arama sirasinda eksik surumler kendiliginden indirilmesin
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "LOG=%~dp0kurulum_log.txt"
set "VPY=.venv\Scripts\python.exe"

if not exist "requirements.txt" goto nozip
if not exist ".venv\.ok" goto setup
"%VPY%" -c "import numpy, soxr, hid, pyaudiowpatch, tkinter" >nul 2>nul && goto run

:setup
echo Python araniyor...
echo Kurulum kaydi > "%LOG%"
set "PY="
for %%V in (3.12 3.13 3.11 3.14) do call :try py -%%V
call :try py -3
call :try python
call :try python3
for %%V in (312 313 311 314) do call :try "%LocalAppData%\Programs\Python\Python%%V\python.exe"
for %%V in (312 313 311 314) do call :try "%ProgramFiles%\Python%%V\python.exe"
for /d %%D in ("%LocalAppData%\Python\pythoncore-*") do call :try "%%D\python.exe"
if not defined PY goto nopython

echo Bulunan Python: %PY%
echo Kullanilan: %PY% >> "%LOG%"
if exist ".venv" rmdir /s /q ".venv"
echo Sanal ortam olusturuluyor...
%PY% -m venv .venv >> "%LOG%" 2>&1 || goto fail
if not exist "%VPY%" goto fail
echo Paketler indiriliyor, birkac dakika surebilir...
"%VPY%" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt >> "%LOG%" 2>&1 || goto fail
"%VPY%" -c "import numpy, soxr, hid, pyaudiowpatch, tkinter" >> "%LOG%" 2>&1 || goto fail
echo ok> ".venv\.ok"

:run
start "" ".venv\Scripts\pythonw.exe" ds4_hoparlor.py
exit /b 0

rem Uygun Python: calisiyor, 3.11 - 3.14 arasi, 64 bit (3.15 icin hidapi paketi yok)
:try
if defined PY exit /b 0
rem "||" kullan: yeni Python yoneticisi eksi hata kodu dondurebiliyor ve
rem "if errorlevel 1" bunu basari sayiyor.
%* -c "import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 14) and sys.maxsize > 2**32 else 1)" >nul 2>nul || exit /b 0
set PY=%*
exit /b 0

:nozip
echo requirements.txt bulunamadi.
echo Zip dosyasinin icinden calistirma: once zip'e sag tikla, "Tumunu ayikla" de.
pause
exit /b 1

:nopython
echo.
echo Uygun Python bulunamadi. Gereken: 64 bit Python 3.11 - 3.14.
echo 3.15 henuz desteklenmiyor. Komut Istemi'ne sunu yazip tekrar dene:
echo     py install 3.14
echo Bilgisayarda gorulen Python surumleri:
echo --- py -0p
py -0p
echo --- where python
where python
echo --- python
python -c "import sys; print(sys.version); print(sys.executable)"
echo.
echo Bu pencerenin ekran goruntusunu gonder.
pause
exit /b 1

:fail
echo.
echo Kurulum basarisiz. Hata kaydinin son satirlari:
echo ------------------------------------------------
powershell -NoProfile -Command "Get-Content -LiteralPath $env:LOG -Tail 20"
echo ------------------------------------------------
echo Tam kayit: kurulum_log.txt
echo Bu pencerenin ekran goruntusunu veya kurulum_log.txt dosyasini gonder.
pause
exit /b 1
