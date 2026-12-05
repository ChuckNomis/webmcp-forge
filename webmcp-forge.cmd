@echo off
rem webmcp-forge - runs webmcp-forge.ps1 next to this file with -ExecutionPolicy Bypass (only for this run; no setting is changed).
rem Use it from cmd or PowerShell:  webmcp-forge scan https://example.com --site-id x
where powershell >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0webmcp-forge.ps1" %*
) else (
    pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0webmcp-forge.ps1" %*
)
exit /b %ERRORLEVEL%
