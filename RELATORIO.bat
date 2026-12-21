@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Runs the self-test (every probe, read-only) and then builds the report bundle for Claude
rem (volt_data\reports\VOLT_relatorio_*.zip), without opening the interface. One UAC prompt.
call "%~dp0VOLT.bat" --report --selftest --launcher RELATORIO.bat %*
exit /b %ERRORLEVEL%
