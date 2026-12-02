@echo off
title SKP Technical Repair Studio (Local)
cd /d "%~dp0\skp_studio"
echo Iniciando SKP Technical Repair Studio en http://127.0.0.1:5051 ...
start "" http://127.0.0.1:5051
python app.py
pause
