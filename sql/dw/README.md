# Data warehouse (PostgreSQL `dw`, esquema `dw`)

Estrella de 4 hechos y 4 dimensiones, cubo OLAP, vistas para Metabase, roles y huella de respaldo. Contratos: `docs/contrato_dw_y_cubo.md` y `docs/contrato_seguridad_y_retencion.md`.

| Archivo | Qué hace |
|---|---|
| `01_ddl.sql` | Esquema, dimensiones (`dim_tiempo`, `dim_zona`, `dim_cliente`, `dim_tarifa` SCD2) y hechos (`fact_consumo_hora`, `fact_energia_zona_hora`, `fact_factura`, `fact_averia`) |
| `02_cubo.sql` | `mv_cubo_consumo` (CUBE zona × segmento × tarifa × franja), `v_rollup_tiempo` (ROLLUP), vistas `v_pico_demanda`, `v_perdidas_zona_dia`, `v_clientes_atipicos`, `v_averias_zona`, `v_facturacion`, función `refrescar_cubo()` |
| `03_seguridad.sql` | Roles `rol_admin_dw`, `rol_etl`, `rol_analista`, `rol_bi`, `rol_auditor` y usuarios `u_etl`, `u_analista`, `u_bi`, `u_auditor` |
| `04_vistas_bi.sql` | `v_consumo_zona_hora`, `v_consumo_cliente_dia` y `v_facturacion_dia`: vistas con zona y fecha para que los filtros del dashboard apliquen a todas las tarjetas |
| `rollup_tiempo.sql` | Consulta de subtotales año > mes > día |
| `retencion.sql` | Purga por fecha de corte (simula por defecto) |
| `huella.sql` | Una línea por tabla: `tabla|filas|md5`. Para probar respaldos |
| `../fuente/02_seguridad_fuente.sql` | `v_clientes_enmascarado`, `rol_soporte`, `u_soporte` (base `fuente`) |

**Orden obligatorio: 01 → 02 → 03 → 04.** Si vuelves a ejecutar `02_cubo.sql` (recrea el cubo), vuelve a ejecutar `03_seguridad.sql` después. Todos son idempotentes.

## 1. Crear el esquema y los permisos (una vez, con el stack levantado)
```bash
docker compose exec -T postgres-dw psql -v ON_ERROR_STOP=1 -U estudiante -d dw < sql/dw/01_ddl.sql
docker compose exec -T postgres-dw psql -v ON_ERROR_STOP=1 -U estudiante -d dw < sql/dw/02_cubo.sql
docker compose exec -T postgres-dw psql -v ON_ERROR_STOP=1 -U estudiante -d dw < sql/dw/03_seguridad.sql
docker compose exec -T postgres-dw psql -v ON_ERROR_STOP=1 -U estudiante -d dw < sql/dw/04_vistas_bi.sql
docker compose exec -T postgres-fuente psql -v ON_ERROR_STOP=1 -U estudiante -d fuente < sql/fuente/02_seguridad_fuente.sql
```
Para que esto ocurra solo en `up` desde cero, móntalos en `/docker-entrypoint-initdb.d/` de `postgres-dw` (corren en orden alfabético, solo con el volumen vacío); `03` y `02_seguridad_fuente` pueden quedarse como paso manual.

## 2. Cargar curated → DW
**Con Airflow (lo normal):** http://localhost:8080 → DAG `dw_distribucion_electrica` → *Trigger*. O por línea de comandos:
```bash
docker compose exec airflow airflow dags test dw_distribucion_electrica 2026-12-01
```
**Sin Airflow** (útil para depurar; el servicio `tools` ya trae las bibliotecas):
```bash
docker compose run --rm tools python dags/dw_lib.py todo      # dimensiones, hechos, cuadre y cubo
docker compose run --rm tools python dags/dw_lib.py cuadre    # un solo paso: dimensiones | hechos | cuadre | cubo
```
Lee `DW_DSN`, `CURATED_GLOB` (o `CURATED_BASE`), `S3_ENDPOINT`, `S3_KEY`, `S3_SECRET`. Desde el host: `--curated-base datos/lake_prueba/curated --dsn "host=localhost port=5434 dbname=dw user=estudiante password=isw623"`.

- Los hechos se cargan con `INSERT … ON CONFLICT DO UPDATE` y se eliminan las filas que ya no están en curated: **ejecutarlo dos veces deja el DW idéntico** (se comprueba con `huella.sql`).
- `validar_cuadre` compara el DW contra curated (6 controles). Si alguno falla, la tarea falla y **el cubo no se refresca**.
- La imagen de Airflow necesita `httpfs` de DuckDB para leer `s3://`: viene en `Dockerfile.airflow` (reconstruye con `docker compose build airflow`).
- El DAG usa `estudiante` (dueño del DW en el compose del curso). También funciona con `u_etl` (mínimo privilegio): pon `DW_DSN: "host=postgres-dw dbname=dw user=u_etl password=etl_isw623"` para la demo de seguridad.

## 3. Verificar
```bash
docker compose run --rm tools python scripts/verificar_dw.py --datos datos --dsn "host=postgres-dw dbname=dw user=estudiante password=isw623"
docker compose run --rm tools python scripts/probar_seguridad.py --host postgres-dw --host-fuente postgres-fuente --puerto-dw 5432 --puerto-fuente 5432
```
`verificar_dw.py` compara con `datos/verdad_terreno.json` (necesita la carpeta `datos/` generada en J1): conteos, SCD2, medidas aditivas/no aditivas, y las tres preguntas del caso (picos 18–21 h, Pital desde 15-oct y Pocosol con pérdida > 10 %, los 10 clientes atípicos sin falsos positivos). `probar_seguridad.py` es la demostración de roles para la defensa.

## 4. Respaldo con huella
`huella.sql` imprime `tabla|filas|md5` por tabla, ordenado, sin depender del orden físico. Úsalo **antes** del `pg_dump` y **después** de restaurar en `dw_restaurada`; los dos archivos deben ser idénticos. Se probó el ciclo `pg_dump -Fc` → `pg_restore` (3.3 MB en la escala completa) con huella idéntica en las 9 relaciones.
```bash
export MSYS_NO_PATHCONV=1   # solo afecta a Git Bash en Windows
DW="docker compose exec -T postgres-dw"
# Data warehouse: huella -> respaldo -> checksum -> restauración en una base nueva -> huella
$DW psql -U estudiante -d dw -At < sql/dw/huella.sql > respaldo/huella_antes.txt
$DW pg_dump -U estudiante -d dw -Fc -f /tmp/dw.dump
docker compose cp postgres-dw:/tmp/dw.dump respaldo/dw.dump
(cd respaldo && sha256sum dw.dump > dw.dump.sha256 && sha256sum -c dw.dump.sha256)
$DW createdb -U estudiante dw_restaurada
$DW pg_restore -U estudiante -d dw_restaurada /tmp/dw.dump
$DW psql -U estudiante -d dw_restaurada -At < sql/dw/huella.sql > respaldo/huella_despues.txt
diff respaldo/huella_antes.txt respaldo/huella_despues.txt && echo "HUELLAS IDENTICAS"
$DW dropdb -U estudiante dw_restaurada

# MongoDB (averías): respaldo -> checksum -> restauración en otra base -> conteo (deben ser 240)
docker compose exec -T mongo mongodump --db electrica --gzip --archive=/tmp/averias.gz
docker compose cp mongo:/tmp/averias.gz respaldo/averias.gz
(cd respaldo && sha256sum averias.gz > averias.gz.sha256 && sha256sum -c averias.gz.sha256)
docker compose exec -T mongo mongorestore --gzip --archive=/tmp/averias.gz --nsFrom='electrica.*' --nsTo='electrica_restaurada.*'
docker compose exec -T mongo mongosh --quiet --eval 'db.getSiblingDB("electrica_restaurada").averias.countDocuments()'
docker compose exec -T mongo mongosh --quiet --eval 'db.getSiblingDB("electrica_restaurada").dropDatabase()'
```

## 5. Retención
```bash
docker compose exec -T postgres-dw psql -U estudiante -d dw -v corte=2026-10-15 < sql/dw/retencion.sql                    # simula
docker compose exec -T postgres-dw psql -U estudiante -d dw -v corte=2026-10-15 -v aplicar=true < sql/dw/retencion.sql    # aplica
```
Tras aplicar, recarga con el DAG para dejar el DW completo otra vez (si el curated sigue teniendo los datos).

## 6. Modelo en una mirada
- **Grano:** consumo = cliente × hora (hora de Costa Rica, UTC−6; `dim_tiempo` guarda también la hora UTC). Energía por zona = zona × hora. Factura = factura. Avería = avería.
- `kwh` es aditiva; `demanda_max_kw` **no**: se agrega con `MAX` (y la "demanda coincidente" de `v_pico_demanda` suma clientes solo dentro de la **misma** hora). El `MAX` excluye lecturas marcadas `kwh_atipico` (picos reales de RC-04, ya sumados en `kwh`), para que no dominen el máximo.
- `dim_tarifa` es SCD2: hechos de periodos distintos apuntan a la vigencia correcta (la factura, a la vigente al inicio de su `periodo`).
- `dim_cliente` no tiene datos personales: la clave natural es `cliente_pseudo`.
- Cubo: `nivel` = `GROUPING(zona, segmento, tarifa, franja)`; 0 = detalle, 15 = total general. Refresco concurrente (índice único).

## 7. Notas
- Si `dw_lib.py` falla con *"Falta el esquema del DW"*: aplica los pasos de §1.
- Si falla con *"No encuentro curated de 'X'"*: corre antes la calidad (`calidad/ejecutar_calidad.py`, ver `calidad/README.md`).
- Para limitar RAM, DuckDB y PostgreSQL se usan por lotes en una sola conexión; la carga completa (360 mil filas de consumo) tarda unos 15 s y cabe sin problema en el límite de 2 GB de `airflow`.
