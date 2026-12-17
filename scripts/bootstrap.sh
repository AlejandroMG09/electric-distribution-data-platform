#!/usr/bin/env bash
# bootstrap.sh — se ejecuta DESPUÉS de `docker compose up -d`. Deja el entorno listo y con datos:
# fuentes → NiFi → raw → calidad → DW (DAG de Airflow) → dashboard de Metabase.
# Es repetible: correrlo dos veces no rompe nada (todo es idempotente). Necesita Python 3 en el host (solo biblioteca estándar).
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
PY=""
for c in python3 python py; do command -v "$c" >/dev/null 2>&1 && "$c" -c "import sys" >/dev/null 2>&1 && { PY="$c"; break; }; done
[ -n "$PY" ] || { echo "ERROR: se necesita Python 3 en el host (solo biblioteca estándar)" >&2; exit 1; }
INICIO=$SECONDS
paso() { echo; echo "==> $* [+$((SECONDS - INICIO)) s]"; }
esperar() {   # esperar <descripción> <comando...>
  local d="$1"; shift
  for _ in $(seq 1 100); do "$@" >/dev/null 2>&1 && return 0; sleep 3; done
  echo "ERROR: no respondió a tiempo: $d" >&2; exit 1
}
mc() { docker compose run --rm -T --entrypoint mc minio-init "$@" 2>/dev/null; }
DW="docker compose exec -T postgres-dw psql -q -v ON_ERROR_STOP=1 -U estudiante -d dw"

paso "1/9 Carpetas locales"
mkdir -p datos/entrada respaldo entregas

paso "2/9 Esperando servicios base"
esperar "postgres-fuente" docker compose exec -T postgres-fuente pg_isready -U estudiante -d fuente
esperar "postgres-dw"     docker compose exec -T postgres-dw pg_isready -U estudiante -d dw
esperar "kafka"           docker compose exec -T kafka /opt/kafka/bin/kafka-broker-api-versions.sh --bootstrap-server localhost:9092
esperar "minio"           curl -sf http://localhost:9000/minio/health/live
esperar "nifi"            curl -skf https://localhost:8443/nifi/
esperar "metabase"        curl -sf http://localhost:3000/api/health
esperar "airflow"         curl -sf http://localhost:8080/health

paso "3/9 Tópico de Kafka (lecturas_medidores)"
docker compose exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9092 \
  --create --if-not-exists --topic lecturas_medidores --partitions 1 --replication-factor 1 2>&1 | grep -v WARNING || true

paso "4/9 Datos sintéticos y carga de las fuentes (PostgreSQL, MongoDB, CSV)"
docker compose build tools >/dev/null
docker compose run --rm -T tools python generadores/generar.py --escala completa | tail -2
docker compose run --rm -T tools python generadores/cargar_fuentes.py | tail -8

paso "5/9 Esquema del DW, cubo, vistas del dashboard y seguridad"
for f in 01_ddl 02_cubo 03_seguridad 04_vistas_bi; do $DW < sql/dw/$f.sql 2>&1 | grep -v NOTICE || true; done
docker compose exec -T postgres-fuente psql -q -v ON_ERROR_STOP=1 -U estudiante -d fuente < sql/fuente/02_seguridad_fuente.sql

paso "6/9 Flujos de NiFi (PostgreSQL×5, MongoDB, CSV, Kafka) → raw en MinIO"
$PY scripts/nifi_flujos.py --iniciar --exportar
docker compose run --rm -T tools python generadores/productor_kafka.py --modo historico --eventos-por-seg 20000 | tail -1
echo "esperando que NiFi termine de escribir raw/ ..."
for _ in $(seq 1 100); do
  n=$(mc ls -r lake/datalake/raw/kafka_lecturas | grep -c '\.jsonl' || true)
  [ "${n:-0}" -ge 1471 ] && break; sleep 5
done
echo "micro-lotes de Kafka en raw: $n"

paso "7/9 Calidad: raw → curated / rejected"
docker compose run --rm -T tools python calidad/ejecutar_calidad.py | tail -12

paso "8/9 DAG de Airflow (dimensiones → hechos → cuadre → cubo)"
docker compose exec -T airflow airflow dags unpause dw_distribucion_electrica >/dev/null 2>&1 || true
docker compose exec -T airflow airflow dags test dw_distribucion_electrica 2026-12-01 2>&1 | grep -E "\[OK\]|FALLA|state=(success|failed)" | sed -E 's/.*(\[OK\].*)/\1/; s/.*(state=[a-z]+).*/DAG: \1/'
docker compose exec -T postgres-dw psql -U estudiante -d dw -At < sql/dw/huella.sql

paso "9/9 Dashboard de Metabase"
$PY metabase/crear_dashboard.py setup admin@isw623.local Isw623-grupo10 | tail -1
$PY metabase/crear_dashboard.py exportar admin@isw623.local Isw623-grupo10 | tail -1

echo; echo "Bootstrap terminado en $((SECONDS - INICIO)) s."
