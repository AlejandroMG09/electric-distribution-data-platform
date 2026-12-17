#!/usr/bin/env bash
# pgbench con 1/4/8/16 clientes: consulta directa vs vista materializada. Agrega filas a benchmarks/resultados.csv (mismas columnas que medir.py).
# Ejecutar en el HOST, en la raíz del repo, con el stack levantado y SOLO lo necesario encendido:
#   bash benchmarks/pgbench.sh                 (DURACION=15 segundos por prueba; cámbialo con DURACION=30 bash ...)
# Variables para probar fuera del compose: PG_EXEC="docker exec -i mi_pg"  PG_CONT=mi_pg
set -u
cd "$(dirname "$0")/.."
DURACION="${DURACION:-15}"
PG_EXEC="${PG_EXEC:-docker compose exec -T postgres-dw}"
PG_CONT="${PG_CONT:-$(docker compose ps -q postgres-dw 2>/dev/null)}"
CSV="benchmarks/resultados.csv"
[ -f "$CSV" ] || echo "componente,motor,consulta,mediana_ms,memoria_mb,notas" > "$CSV"

mem_mb() {  # memoria del contenedor, como docker stats (MiB o GiB -> MB)
  docker stats --no-stream --format '{{.MemUsage}}' "$PG_CONT" 2>/dev/null | awk '{u=$1; v=u+0; if (u ~ /GiB/) v*=1024; if (u ~ /KiB/) v/=1024; printf "%.1f", v}'
}

for par in "directo:benchmarks/pgbench_cubo_directo.sql:postgresql_directo" "mv:benchmarks/pgbench_cubo_mv.sql:postgresql_vista_mat"; do
  IFS=: read -r _ archivo motor <<< "$par"
  $PG_EXEC sh -c 'cat > /tmp/consulta_bench.sql' < "$archivo"
  for c in 1 4 8 16; do
    salida=$($PG_EXEC pgbench -n -f /tmp/consulta_bench.sql -c "$c" -j "$c" -T "$DURACION" -U estudiante dw 2>&1)
    lat=$(echo "$salida" | awk '/latency average/ {print $4}')
    tps=$(echo "$salida" | awk '/^tps/ {print $3}')
    err=$(echo "$salida" | awk '/number of failed transactions/ {print $5}')
    if [ -z "$lat" ]; then echo "  pgbench falló ($motor, c=$c): $salida" | head -3; continue; fi
    mem=$(mem_mb)
    echo "  $motor  clientes=$c  latencia_media=${lat} ms  tps=$tps  memoria=${mem} MB"
    echo "A. Servir el cubo,${motor}_pgbench_c${c},kwh_por_zona_y_franja,${lat},${mem},\"pgbench ${DURACION} s; clientes=${c}; tps=${tps}; latencia MEDIA (pgbench no da mediana)\"" >> "$CSV"
  done
done
echo "Filas agregadas a $CSV"
