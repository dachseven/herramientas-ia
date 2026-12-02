@echo off
title 3D Mesh Repair Studio (Local)
cd /d "%~dp0"
echo Iniciando 3D Mesh Repair Studio en http://127.0.0.1:5050 ...
start "" http://127.0.0.1:5050
python app.py
pause
