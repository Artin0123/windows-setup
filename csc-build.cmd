@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

rem =============================================================================
rem  csc-build.cmd - drop a .cs onto this file to build an .exe next to it
rem
rem  Usage:
rem    1) Drag one or more .cs files onto this file
rem    2) Or on the command line: csc-build.cmd path\to\ffmpeg.cs [more.cs...]
rem    2b) In a terminal add /nopause first so it never waits for a key:
rem        csc-build.cmd /nopause ffmpeg.cs   (or set CSC_NOPAUSE=1)
rem    3) Optional first argument is the target type: exe | winexe | library
rem       e.g. csc-build.cmd winexe ffmpeg.cs viewexif.cs
rem
rem  Defaults:
rem    - Output goes next to the first .cs, named after it
rem    - winexe is chosen automatically when WinForms/WPF is detected, else exe
rem    - Common .NET FX 4.x assemblies are referenced; add your own via CSC_EXTRA
rem      set CSC_EXTRA=/r:C:\libs\Foo.dll
rem    - Define symbols: set CSC_DEFINE=MODE_TRANSFER
rem =============================================================================

rem Terminal / CI: pass /nopause as the first argument (or set CSC_NOPAUSE=1) to skip all pauses.
set "NOPAUSE=%CSC_NOPAUSE%"
if /i "%~1"=="/nopause" set "NOPAUSE=1" & shift /1

if "%~1"=="" (
  echo.
  echo 把 .cs 拖到「%~nx0」上，或：
  echo   %~nx0 [exe^|winexe^|library] file.cs [file2.cs ...]
  echo.
  if not defined NOPAUSE pause
  exit /b 1
)

rem --- Require 64-bit .NET Framework 4.x csc.exe ---
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" (
  echo [錯誤] 找不到 64 位元 csc.exe：%CSC%
  if not defined NOPAUSE pause
  exit /b 1
)

rem --- Optional target override ---
set "TARGET="
if /i "%~1"=="exe"     set "TARGET=exe"     & shift /1
if /i "%~1"=="winexe"  set "TARGET=winexe"  & shift /1
if /i "%~1"=="library" set "TARGET=library" & shift /1
if /i "%~1"=="dll"     set "TARGET=library" & shift /1

if "%~1"=="" (
  echo [錯誤] 沒有指定 .cs 檔。
  if not defined NOPAUSE pause
  exit /b 1
)

set "FIRST=%~1"
if not exist "%FIRST%" (
  echo [錯誤] 找不到：%FIRST%
  if not defined NOPAUSE pause
  exit /b 1
)

set "OUTDIR=%~dp1"
set "OUTBASE=%~n1"
if /i "%TARGET%"=="library" (
  set "OUTFILE=%OUTDIR%%OUTBASE%.dll"
) else (
  set "OUTFILE=%OUTDIR%%OUTBASE%.exe"
)

rem --- Collect all .cs; if no target given, guess winexe from content ---
set "SOURCES="
set "GUESS_WIN=0"
:collect
if "%~1"=="" goto collected
if /i not "%~x1"==".cs" (
  echo [略過] 不是 .cs：%~1
  shift /1
  goto collect
)
if not exist "%~1" (
  echo [錯誤] 找不到：%~1
  if not defined NOPAUSE pause
  exit /b 1
)
set "SOURCES=!SOURCES! "%~1""
if not defined TARGET (
  findstr /i /m /c:"System.Windows.Forms" /c:"System.Windows.Application" /c:"[STAThread]" "%~1" >nul 2>&1 && set "GUESS_WIN=1"
)
shift /1
goto collect

:collected
if not defined SOURCES (
  echo [錯誤] 沒有有效的 .cs 檔。
  if not defined NOPAUSE pause
  exit /b 1
)

if not defined TARGET (
  if "!GUESS_WIN!"=="1" (set "TARGET=winexe") else (set "TARGET=exe")
)

set "REFS=/r:System.dll /r:System.Core.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.Management.dll /r:System.Xml.dll /r:System.Data.dll"
set "DEFINES="
if defined CSC_DEFINE set "DEFINES=/define:%CSC_DEFINE%"

rem Variants: source lines like  "// csc-variant: NAME DEFINE"  build NAME.exe with /define:DEFINE
rem (one .cs -> several exes). Without such lines, a single exe is built as before.
rem NOTE: no labels / call :sub here - UTF-8 + chcp 65001 makes cmd mis-seek labels.
set "NVAR=0"
for /f "tokens=3,4" %%a in ('findstr /c:"// csc-variant:" "%FIRST%"') do (
  set /a NVAR+=1
  set "VO!NVAR!=%OUTDIR%%%a.exe"
  set "VD!NVAR!=/define:%%b"
)
if "!NVAR!"=="0" (
  set "NVAR=1"
  set "VO1=%OUTFILE%"
  set "VD1=%DEFINES%"
)

for /l %%i in (1,1,!NVAR!) do (
  rem Icon per output: if a matching .svg and repo-root svg2ico.cs exist and .ico is missing or older
  rem than either .svg or svg2ico.cs, auto-regenerate .ico so stale local icons are never embedded.
  rem Otherwise a same-named .ico next to the output wins; if none and the source contains "--make-ico",
  rem build a temp exe with the same defines, let it draw the .ico, and embed it.
  set "ICONOPT="
  set "TMPICO="
  set "TMPEXE="
  for %%p in ("!VO%%i!") do set "VBASE=%%~dpnp"
  if /i not "%TARGET%"=="library" if exist "!VBASE!.svg" if exist "%~dp0svg2ico.cs" (
    set "NEED_ICO=0"
    if not exist "!VBASE!.ico" set "NEED_ICO=1"
    if "!NEED_ICO!"=="0" (
      xcopy /L /D /Y "!VBASE!.svg" "!VBASE!.ico" 2>nul | findstr /i /c:".svg" >nul && set "NEED_ICO=1"
    )
    if "!NEED_ICO!"=="0" (
      xcopy /L /D /Y "%~dp0svg2ico.cs" "!VBASE!.ico" 2>nul | findstr /i /c:"svg2ico.cs" >nul && set "NEED_ICO=1"
    )
    if "!NEED_ICO!"=="1" (
      set "NEED_SVG2ICO=0"
      if not exist "%~dp0svg2ico.exe" set "NEED_SVG2ICO=1"
      if "!NEED_SVG2ICO!"=="0" (
        xcopy /L /D /Y "%~dp0svg2ico.cs" "%~dp0svg2ico.exe" 2>nul | findstr /i /c:"svg2ico.cs" >nul && set "NEED_SVG2ICO=1"
      )
      if "!NEED_SVG2ICO!"=="1" (
        "%CSC%" /nologo /utf8output /codepage:65001 /platform:x64 /optimize+ /target:exe /out:"%~dp0svg2ico.exe" /r:System.dll /r:System.Drawing.dll /r:System.Xml.dll "%~dp0svg2ico.cs"
      )
      if exist "%~dp0svg2ico.exe" (
        "%~dp0svg2ico.exe" "!VBASE!.svg" "!VBASE!.ico"
      )
    )
  )
  if exist "!VBASE!.ico" (
    set ICONOPT="/win32icon:!VBASE!.ico"
  ) else if /i not "%TARGET%"=="library" (
    findstr /m /c:"--make-ico" "%FIRST%" >nul 2>&1 && (
      set "TMPEXE=%TEMP%\csc_icogen_!RANDOM!.exe"
      set "TMPICO=%TEMP%\csc_icogen_!RANDOM!.ico"
      "%CSC%" /nologo /utf8output /codepage:65001 /platform:x64 /target:winexe /out:"!TMPEXE!" %REFS% !VD%%i! %CSC_EXTRA% %SOURCES% >nul 2>&1
      if exist "!TMPEXE!" (
        start "" /wait "!TMPEXE!" --make-ico "!TMPICO!"
        del /q "!TMPEXE!" >nul 2>&1
      )
      if exist "!TMPICO!" set ICONOPT="/win32icon:!TMPICO!"
    )
  )

  echo.
  echo === build ===
  echo   csc    : %CSC%
  echo   target : %TARGET%
  echo   out    : !VO%%i!
  if defined ICONOPT echo   icon   : !ICONOPT!
  if defined VD%%i echo   define : !VD%%i!
  if defined CSC_EXTRA echo   extra  : %CSC_EXTRA%
  echo.
  "%CSC%" /nologo /utf8output /codepage:65001 /platform:x64 /optimize+ /target:%TARGET% /out:"!VO%%i!" !ICONOPT! %REFS% !VD%%i! %CSC_EXTRA% %SOURCES%
  set "ERR=!ERRORLEVEL!"
  if defined TMPICO del /q "!TMPICO!" >nul 2>&1
  if not "!ERR!"=="0" (
    echo [FAILED]
    if not defined NOPAUSE pause
    exit /b 1
  )
  echo [OK] !VO%%i!
)

echo.
if not defined NOPAUSE pause
exit /b 0
