@echo off
rem local_llm web frontend - production build served by "vite preview" on 127.0.0.1:5173
rem started by scheduled task "local_llm_frontend". Build first with rebuild_frontend.cmd.
rem If dist\index.html is missing (first run), build once before serving.
set "PATH=C:\Program Files\nodejs;%PATH%"
set "__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS=.ts.net"
cd /d "%USERPROFILE%\local_llm\web\frontend"
echo [%date% %time%] start (preview) >> "%USERPROFILE%\frontend.log"
if not exist dist\index.html call npm.cmd run build >> "%USERPROFILE%\frontend.log" 2>&1
call npm.cmd run preview -- --host 127.0.0.1 --port 5173 --strictPort >> "%USERPROFILE%\frontend.log" 2>&1
