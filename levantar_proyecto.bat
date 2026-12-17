@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
set "MSYS_NO_PATHCONV=1"
set "CHERE_INVOKING=1"

echo ============================================================
echo   ISW-623 Grupo 10 - Distribucion Electrica (San Carlos)
echo   Lanzador de plataforma completa en Docker (Windows)
echo ============================================================
echo.

REM 1. Verificar Docker Desktop
docker info >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Docker no esta corriendo o no esta instalado.
    echo         Abre Docker Desktop (con >= 8 GB de RAM asignados) y vuelve a intentar.
    goto :fin_error
)

REM 2. Verificar Python en el host (requerido por bootstrap.sh para NiFi y Metabase)
set "PY_OK=0"
for %%P in (python3 python py) do (
    if "!PY_OK!"=="0" (
        %%P -c "import sys" >nul 2>&1
        if not errorlevel 1 set "PY_OK=1"
    )
)
if "!PY_OK!"=="0" (
    echo [ERROR] No se encontro Python 3 funcional en el host.
    echo         Instala Python 3 y asegurate de marcar Add Python to PATH.
    goto :fin_error
)

REM 3. Localizar Git Bash (evitar el stub system32\bash.exe si no hay WSL)
set "BASH_EXE="
for %%B in (
    "%ProgramFiles%\Git\bin\bash.exe"
    "%ProgramFiles%\Git\usr\bin\bash.exe"
    "%LocalAppData%\Programs\Git\bin\bash.exe"
    "%ProgramFiles(x86)%\Git\bin\bash.exe"
) do (
    if not defined BASH_EXE if exist "%%~B" set "BASH_EXE=%%~B"
)
if not defined BASH_EXE (
    for /f "delims=" %%B in ('where bash 2^>nul') do (
        if not defined BASH_EXE (
            "%%~B" -c "echo ok" >nul 2>&1
            if not errorlevel 1 set "BASH_EXE=%%~B"
        )
    )
)
if not defined BASH_EXE (
    echo [ERROR] No se encontro Git Bash ni WSL funcional.
    echo         Instala Git for Windows (https://git-scm.com/downloads/win).
    goto :fin_error
)
echo [OK] Bash encontrado: %BASH_EXE%

REM 4. Detectar si el proyecto ya tiene contenedores creados
set "HAY_CONT="
for /f "delims=" %%C in ('docker compose ps -a -q 2^>nul') do set "HAY_CONT=1"

if not defined HAY_CONT (
    echo [INFO] No hay contenedores previos. Se ejecutara el arranque completo desde cero.
    goto :arranque_desde_cero
)

echo [INFO] Se detectaron contenedores existentes de este proyecto.
echo        Nota: usar "down" borra los flujos de NiFi; repetir bootstrap.sh duplica raw/.
echo.
echo   [1] Reanudar contenedores existentes (docker compose start) [Recomendado]
echo   [2] Reiniciar TODO desde cero (down -v + up -d + bootstrap + MinIO + Redis)
echo   [3] Detener contenedores de forma segura (docker compose stop)
echo   [4] Salir
echo.
choice /c 1234 /n /m "Elige una opcion (1-4): "
if errorlevel 4 goto :fin_ok
if errorlevel 3 goto :detener
if errorlevel 2 goto :reinicio_limpio
if errorlevel 1 goto :reanudar

:reanudar
echo.
echo ==> Reanudando servicios existentes...
docker compose start
if errorlevel 1 goto :fin_error
goto :mostrar_accesos

:detener
echo.
echo ==> Deteniendo servicios (conservando datos y flujos de NiFi)...
docker compose stop
if errorlevel 1 goto :fin_error
goto :fin_ok

:reinicio_limpio
echo.
echo ==> Eliminando contenedores y volumenes previos (docker compose down -v)...
docker compose down -v
if errorlevel 1 goto :fin_error

:arranque_desde_cero
if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
        echo [OK] Archivo .env creado desde .env.example
    )
)

echo.
echo ==> Paso 1/4: Levantando los 10 servicios base (docker compose up -d)...
docker compose up -d
if errorlevel 1 goto :fin_error

echo.
echo ==> Paso 2/4: Ejecutando bootstrap.sh (aprox. 4 a 5 minutos)...
"%BASH_EXE%" -c "export PATH="/usr/bin:/bin:$PATH" MSYS_NO_PATHCONV=1; ./scripts/bootstrap.sh"
if errorlevel 1 goto :fin_error

echo.
echo ==> Paso 3/4: Aplicando politicas de acceso en MinIO (minio_seguridad.sh)...
"%BASH_EXE%" -c "export PATH="/usr/bin:/bin:$PATH" MSYS_NO_PATHCONV=1; bash scripts/minio_seguridad.sh"
if errorlevel 1 (
    echo [AVISO] minio_seguridad.sh reporto un error, pero el resto del stack sigue arriba.
)

echo.
echo ==> Paso 4/4: Poblando cache de ultima lectura en Redis (508 medidores)...
docker compose run --rm -T tools python generadores/cache_ultima_lectura.py --salir-si-vacio 15
if errorlevel 1 (
    echo [AVISO] No se pudo poblar Redis; puedes reintentarlo manualmente.
)

:mostrar_accesos
echo.
echo ============================================================
echo   ENTORNO LISTO - Accesos y credenciales
echo ============================================================
echo   NiFi     : https://localhost:8443/nifi    (admin / nifiPass12345)
echo   MinIO    : http://localhost:9001          (lakeadmin / lakepass123)
echo   Airflow  : http://localhost:8080          (admin / ver nota abajo)
echo   Metabase : http://localhost:3000          (admin@isw623.local / Isw623-grupo10)
echo   PG Fuente: localhost:5433                 (estudiante / isw623)
echo   PG DW    : localhost:5434                 (estudiante / isw623)
echo.
echo   Clave actual de Airflow:
docker compose exec -T airflow cat /opt/airflow/standalone_admin_password.txt 2>nul
echo.
echo   Estado de contenedores:
docker compose ps
goto :fin_ok

:fin_error
echo.
echo [FALLO] El proceso termino con errores. Revisa los mensajes anteriores.
pause
exit /b 1

:fin_ok
echo.
pause
exit /b 0
