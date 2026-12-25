@echo off
rem Jewelry app - build and install on this PC (fresh install).
rem Installs to D:\<app> (or C:\<app> if there is no D: drive), creates a desktop shortcut and starts the program.
call "%~dp0build\build_windows.bat" --install %*
