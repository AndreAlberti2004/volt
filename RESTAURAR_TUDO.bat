@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Reverts EVERYTHING VOLT changed (journal), GPU offsets included, without opening the interface.
call "%~dp0VOLT.bat" --restore-all --launcher RESTAURAR_TUDO.bat %*
exit /b %ERRORLEVEL%
