@echo off
rem wmf - the short name of webmcp-forge.cmd (same arguments).
call "%~dp0webmcp-forge.cmd" %*
exit /b %ERRORLEVEL%
