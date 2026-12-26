@echo off
title Copiador SD
cd /d "%~dp0"
python copiador_web.py
if errorlevel 1 pause
