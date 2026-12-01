@REM ----------------------------------------------------------------------------
@REM Minimal script-only Maven Wrapper for Windows.
@REM Reads .mvn\wrapper\maven-wrapper.properties, downloads the pinned Maven
@REM distribution (https only) and runs it.
@REM ----------------------------------------------------------------------------
@echo off
setlocal EnableExtensions

set "BASE_DIR=%~dp0"
set "PROPS=%BASE_DIR%.mvn\wrapper\maven-wrapper.properties"
set "DIST_URL="
if exist "%PROPS%" (
  for /f "usebackq tokens=1,* delims==" %%A in ("%PROPS%") do (
    if "%%A"=="distributionUrl" set "DIST_URL=%%B"
  )
)
if "%DIST_URL%"=="" set "DIST_URL=https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.9.11/apache-maven-3.9.11-bin.zip"
if /i not "%DIST_URL:~0,8%"=="https://" (
  echo mvnw.cmd: distributionUrl must start with https:// 1>&2
  exit /b 1
)

for %%F in ("%DIST_URL%") do set "ZIP_NAME=%%~nxF"
set "DIST_NAME=%ZIP_NAME:-bin.zip=%"
if defined MAVEN_USER_HOME (set "USER_HOME=%MAVEN_USER_HOME%") else (set "USER_HOME=%USERPROFILE%\.m2")
set "TARGET=%USER_HOME%\wrapper\dists\%DIST_NAME%"
set "MVN_CMD=%TARGET%\%DIST_NAME%\bin\mvn.cmd"

if not exist "%MVN_CMD%" (
  if not exist "%TARGET%" mkdir "%TARGET%"
  echo mvnw.cmd: downloading %DIST_URL% 1>&2
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $zip=Join-Path '%TARGET%' 'dist.zip'; Invoke-WebRequest -UseBasicParsing -Uri '%DIST_URL%' -OutFile $zip; Expand-Archive -Force -Path $zip -DestinationPath '%TARGET%'; Remove-Item $zip"
  if errorlevel 1 (
    echo mvnw.cmd: download failed 1>&2
    exit /b 1
  )
)

"%MVN_CMD%" %*
exit /b %ERRORLEVEL%
