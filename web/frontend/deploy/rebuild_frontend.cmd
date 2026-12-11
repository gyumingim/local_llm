@echo off
rem Rebuild the web frontend and restart the "local_llm_frontend" task (vite preview on 127.0.0.1:5173).
rem Builds into dist_new first: if the build fails, the running site is left untouched.
setlocal
set "PATH=C:\Program Files\nodejs;%PATH%"
set "FE=%USERPROFILE%\local_llm\web\frontend"
set "LOG=%USERPROFILE%\frontend_rebuild.log"
cd /d "%FE%" || exit /b 1
echo [%date% %time%] rebuild start >> "%LOG%"
if exist dist_new rd /s /q dist_new
call npm.cmd run build -- --outDir dist_new --emptyOutDir
if errorlevel 1 goto :fail
if not exist dist_new\index.html goto :fail

echo stopping frontend task...
schtasks /end /tn local_llm_frontend >nul 2>&1
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127.0.0.1:5173 .*LISTENING"') do taskkill /f /t /pid %%p >nul 2>&1
ping -n 3 127.0.0.1 >nul

if exist dist_old rd /s /q dist_old
if exist dist ren dist dist_old
ren dist_new dist
if errorlevel 1 goto :fail_swap

schtasks /run /tn local_llm_frontend >nul
echo waiting for 127.0.0.1:5173 ...
for /l %%i in (1,1,20) do (
  curl.exe -s -o nul -m 2 http://127.0.0.1:5173/ && goto :ok
  ping -n 2 127.0.0.1 >nul
)
rem the first /run can be ignored while the old instance is still stopping - try once more
schtasks /run /tn local_llm_frontend >nul
for /l %%i in (1,1,30) do (
  curl.exe -s -o nul -m 2 http://127.0.0.1:5173/ && goto :ok
  ping -n 2 127.0.0.1 >nul
)
echo [%date% %time%] rebuild: server did not answer >> "%LOG%"
echo FAILED: server did not answer on 127.0.0.1:5173 - see %LOG%
exit /b 2

:ok
echo [%date% %time%] rebuild ok >> "%LOG%"
echo OK: new build is live.
exit /b 0

:fail_swap
echo swap failed - restoring previous dist
if not exist dist if exist dist_old ren dist_old dist
schtasks /run /tn local_llm_frontend >nul
:fail
echo [%date% %time%] rebuild FAILED (site left on previous build) >> "%LOG%"
echo FAILED: build failed - the previous build is still being served.
exit /b 1
