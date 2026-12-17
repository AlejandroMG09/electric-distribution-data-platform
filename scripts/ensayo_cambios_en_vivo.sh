#!/usr/bin/env bash
# Ensayo de los 3 cambios en vivo que puede pedir el docente en la defensa (regla de calidad, granularidad, rol).
# Cada cambio se hace, se demuestra, se cronometra y se REVIERTE (el repo y el DW quedan como estaban).
# Uso (stack arriba y bootstrap hecho):  bash scripts/ensayo_cambios_en_vivo.sh
set -uo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
PSQL="docker compose exec -T postgres-dw psql -U estudiante -d dw -At"
t() { local s=$SECONDS; "$@"; echo "   [tiempo: $((SECONDS - s)) s]"; }
marcas() { docker compose run --rm -T tools python -I - <<'PY'
import duckdb, os
c = duckdb.connect(); c.execute("INSTALL httpfs; LOAD httpfs")
c.execute("SET s3_endpoint='minio:9000'; SET s3_use_ssl=false; SET s3_url_style='path'; SET s3_access_key_id='lakeadmin'; SET s3_secret_access_key='lakepass123'")
print("   lecturas con dq_marca:", c.execute("SELECT count(*) FROM read_parquet('s3://datalake/curated/lecturas/*/*.parquet') WHERE dq_marca IS NOT NULL").fetchone()[0])
PY
}
INICIO=$SECONDS

echo "== Cambio 1 · REGLA DE CALIDAD: bajar el umbral de kwh atípico de 15 a 1 kWh (RC-04)"
echo " antes:"; marcas
sed -i "s/AND kwh > 15 THEN/AND kwh > 1 THEN/" calidad/limpiar_a_curated.py
t docker compose run --rm -T tools python calidad/ejecutar_calidad.py --entidades lecturas 2>&1 | grep -E "lecturas +raw"
echo " después:"; marcas
echo " revirtiendo..."
sed -i "s/AND kwh > 1 THEN/AND kwh > 15 THEN/" calidad/limpiar_a_curated.py
docker compose run --rm -T tools python calidad/ejecutar_calidad.py --entidades lecturas 2>&1 | grep -E "lecturas +raw"; marcas

echo; echo "== Cambio 2 · GRANULARIDAD: del consumo por cliente-hora al consumo por zona-día"
t $PSQL <<'SQL'
CREATE OR REPLACE VIEW dw.v_consumo_zona_dia AS
SELECT z.nombre AS zona, t.fecha_cr, SUM(f.kwh)::NUMERIC(14,3) AS kwh, COUNT(DISTINCT f.cliente_key) AS clientes
FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key) JOIN dw.dim_zona z USING (zona_key)
GROUP BY z.nombre, t.fecha_cr;
SELECT 'filas a granularidad zona-dia: ' || count(*) || ' (antes, cliente-hora: ' || (SELECT count(*) FROM dw.fact_consumo_hora) || ')' FROM dw.v_consumo_zona_dia;
SELECT 'cuadre: ' || round(sum(kwh),3) || ' kWh = total del hecho' FROM dw.v_consumo_zona_dia;
SQL
$PSQL -c "DROP VIEW dw.v_consumo_zona_dia"

echo; echo "== Cambio 3 · ROL: crear rol_demo (mínimo privilegio) que solo ve el cubo"
t $PSQL <<'SQL'
CREATE ROLE rol_demo LOGIN PASSWORD 'demo_isw623';
GRANT CONNECT ON DATABASE dw TO rol_demo;
GRANT USAGE ON SCHEMA dw TO rol_demo;
GRANT SELECT ON dw.mv_cubo_consumo TO rol_demo;
SQL
echo "   con rol_demo → cubo:"; docker compose exec -T -e PGPASSWORD=demo_isw623 postgres-dw psql -h localhost -U rol_demo -d dw -At -c "SELECT count(*) FROM dw.mv_cubo_consumo"
echo "   con rol_demo → tabla de hechos (debe fallar):"; docker compose exec -T -e PGPASSWORD=demo_isw623 postgres-dw psql -h localhost -U rol_demo -d dw -At -c "SELECT count(*) FROM dw.fact_consumo_hora" 2>&1 | head -1
$PSQL -c "REVOKE ALL ON dw.mv_cubo_consumo FROM rol_demo" -c "REVOKE ALL ON SCHEMA dw FROM rol_demo" -c "REVOKE ALL ON DATABASE dw FROM rol_demo" -c "DROP ROLE rol_demo" >/dev/null
git diff --quiet calidad/ && echo && echo "repo sin cambios pendientes en calidad/"
echo "Ensayo completo en $((SECONDS - INICIO)) s"
