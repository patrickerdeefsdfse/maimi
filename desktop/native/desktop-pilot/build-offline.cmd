@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Run in a VS 2022 x64 Native Tools prompt with a Windows SDK installed.
rem Usage: build-offline.cmd "C:\temp\pilot-new"
rem Reference toolset: MSVC 19.44.35213. No download, signing, installation or launch.
if "%~1"=="" (
  echo Usage: build-offline.cmd ^<new-output-directory^>
  exit /b 2
)
if /i not "%VSCMD_ARG_TGT_ARCH%"=="x64" (
  echo Use the VS 2022 x64 Native Tools command prompt.
  exit /b 2
)
set "OUT=%~f1"
if exist "%OUT%" (
  echo Choose a new output directory. Existing files will not be replaced.
  exit /b 2
)
mkdir "%OUT%" || exit /b 1
pushd "%OUT%" || exit /b 1
set "TEMP=%CD%"
set "TMP=%CD%"
cl.exe /std:c++20 /utf-8 /O2 /W4 /EHsc /MT /GS /guard:cf /Brepro /c /Fo"pilot_engine.obj" "%~dp0pilot_engine.cpp"
if errorlevel 1 goto failed
link.exe /NOLOGO /Brepro /DYNAMICBASE /NXCOMPAT /HIGHENTROPYVA /OPT:REF /OPT:ICF /INCREMENTAL:NO /GUARD:CF /OUT:"maimi-pilot-engine.exe" "pilot_engine.obj"
if errorlevel 1 goto failed
"%SystemRoot%\System32\certutil.exe" -hashfile "maimi-pilot-engine.exe" SHA256
if errorlevel 1 goto failed
popd
exit /b 0

:failed
popd
exit /b 1
