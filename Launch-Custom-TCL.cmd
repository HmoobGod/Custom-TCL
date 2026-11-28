@echo off
cd /d "%~dp0"
py -3 tcl_gui.py
if errorlevel 1 pause
