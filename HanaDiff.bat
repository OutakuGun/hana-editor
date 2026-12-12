@echo off
rem Drop two files onto this file (or pass two paths) to compare them.
start "" pythonw "%~dp0main.py" --diff %1 %2
