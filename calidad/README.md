# Calidad: raw → curated / rejected (entrega J2)

Scripts en DuckDB (≥ 6 reglas; hay 9), **idempotentes**, para rutas locales o `s3://`. Contrato y reglas:
[`docs/contrato_lake_y_calidad.md`](../docs/contrato_lake_y_calidad.md).

| Script | Qué hace |
|---|---|
| `limpiar_a_curated.py` | Una entidad: lee todo su raw, aplica las reglas y reescribe `curated/` y `rejected/` |
| `ejecutar_calidad.py` | **Todas** las entidades en el orden correcto + reporte (JSON y Markdown) |
| `simular_raw.py` | Simula en disco lo que deja NiFi, desde `datos/` (para desarrollar sin el stack) |
| `verificar_calidad.py` | Prueba de punta a punta: simula raw, corre la calidad **dos veces** y compara con `verdad_terreno.json` |

## Lo más corto (todo de una vez, contra MinIO)

```bash
docker compose build tools          # una vez (instala la extensión httpfs de DuckDB: después funciona sin internet)
docker compose run --rm tools python calidad/ejecutar_calidad.py
```
Por defecto usa `s3://datalake/{raw,curated,rejected}` y el endpoint `S3_ENDPOINT` (`minio:9000`). Imprime una línea por entidad
y escribe el reporte en `datos/reportes/` y en `s3://datalake/curated/_calidad/`.
**Ejecútalo dos veces:** `raw`, `curated` y `rechazadas` deben salir iguales (y el reporte, salvo la hora de ejecución). Esa es la prueba de idempotencia.

## Comando exacto por fuente (en este orden)

`averias` necesita `zonas` y `lecturas` necesita `medidores` ya en curated.

```bash
# 1. zonas
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/postgres_zonas/*/*.json' \
  --curated s3://datalake/curated/zonas --rejected s3://datalake/rejected/postgres_zonas --s3-endpoint minio:9000

# 2. tarifas
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/postgres_tarifas/*/*.json' \
  --curated s3://datalake/curated/tarifas --rejected s3://datalake/rejected/postgres_tarifas --s3-endpoint minio:9000

# 3. clientes
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/postgres_clientes/*/*.json' \
  --curated s3://datalake/curated/clientes --rejected s3://datalake/rejected/postgres_clientes --s3-endpoint minio:9000

# 4. medidores
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/postgres_medidores/*/*.json' \
  --curated s3://datalake/curated/medidores --rejected s3://datalake/rejected/postgres_medidores --s3-endpoint minio:9000

# 5. tarifas_vigentes
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/csv_tarifas/*/*.csv' \
  --curated s3://datalake/curated/tarifas_vigentes --rejected s3://datalake/rejected/csv_tarifas --s3-endpoint minio:9000

# 6. clima
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/csv_clima/*/*.csv' \
  --curated s3://datalake/curated/clima --rejected s3://datalake/rejected/csv_clima --s3-endpoint minio:9000

# 7. averias
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/mongo_averias/*/*.json' \
  --curated s3://datalake/curated/averias --rejected s3://datalake/rejected/mongo_averias --s3-endpoint minio:9000

# 8. facturas
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/postgres_facturas/*/*.json' \
  --curated s3://datalake/curated/facturas --rejected s3://datalake/rejected/postgres_facturas --s3-endpoint minio:9000

# 9. lecturas
docker compose run --rm tools python calidad/limpiar_a_curated.py \
  --raw 's3://datalake/raw/kafka_lecturas/*/*.jsonl' \
  --curated s3://datalake/curated/lecturas --rejected s3://datalake/rejected/kafka_lecturas --s3-endpoint minio:9000
```

Cada comando imprime `raw / curated / rechazadas` y, por regla, cuántas filas afectó. `--corte AAAA-MM-DD` fija el `dt=` de los catálogos
(por defecto, hoy).

## Reglas

| Regla | Entidad | Acción | Qué hace |
|---|---|:--:|---|
| RC-01 | lecturas | R | `kwh_intervalo` nulo o negativo, o `ts` inválido |
| RC-02 | lecturas | R | duplicado por (`medidor_id`, `ts`): se conserva el primero (por archivo) |
| RC-03 | lecturas | R | `medidor_id` que no existe en curated/medidores |
| RC-04 | lecturas | M | voltaje fuera de [108, 132] o `kwh_intervalo` > 15 en un medidor de cliente → `dq_marca` |
| RC-05 | clientes | C | `segmento` normalizado (minúsculas, sin espacios ni tildes, alias `resid`/`com`/`ind`); si no se reconoce, se rechaza |
| RC-06 | facturas | R | `kwh_facturados` < 0 o `fecha_vencimiento` < `fecha_emision` |
| RC-07 | facturas | M | `monto_total_crc` ≠ energía + cargo fijo (±0.01) → `dq_marca = monto_no_cuadra` |
| RC-08 | averías | R | `restablecida_en` < `reportada_en`, o `zona_id` nulo/inexistente |
| RC-09 | clima | R | `temp_max_c` fuera de [5, 45] o fila duplicada (`fecha`, `zona_id`; se conserva la última) |
| RC-00 | todas | R | clave nula (no esperado: debe dar 0) |

R = rechazar (va a `rejected/` con `regla_id`, `motivo` y el registro original), C = corregir, M = marcar y conservar.
Los catálogos de Postgres se leen **completos en cada ingesta**: gana la última versión por clave (`fecha_modificacion`); las anteriores
se cuentan como `versiones_anteriores` (no son errores). `curated/clientes` y `rejected/` **no** contienen nombre, dirección ni número de servicio.

## Resultado esperado con el generador completo (500 clientes, 30 días)

| Entidad | raw | curated | rechazadas |
|---|---:|---:|---:|
| zonas / tarifas / medidores / tarifas_vigentes | 8 / 3 / 508 / 6 | igual | 0 |
| clientes | 500 | 500 | 0 (25 segmentos corregidos) |
| clima | 242 | 238 | 4 |
| averias | 240 | 233 | 7 |
| facturas | 2 000 | 1 984 | 16 (+ 20 marcadas) |
| lecturas | 1 470 240 | 1 459 440 | 10 800 (2 880 + 720 + 7 200; 5 040 marcadas) |

El detalle exacto por regla está en `datos/verdad_terreno.json → esperado_calidad`. Si tus números difieren, o NiFi no dejó todo en raw
(compara `raw` con esos valores), o hay un defecto de formato: revisar el reporte.

## Formato del raw que se acepta

Se lee con tipos tolerantes: fechas como texto ISO **o** epoch en milisegundos, `{"$date": …}` de Mongo, números como texto, JSON en arreglo
o una línea por objeto, columnas ausentes o vacías. Se probó con las dos variantes de fechas (`simular_raw.py --fechas iso|epoch`).
Si NiFi escribe algo que no se entiende, el script falla con el mensaje de DuckDB: y el mensaje indica el archivo afectado.

## Sin el stack y verificación

```bash
python generadores/generar.py --escala mini --salida datos
python calidad/verificar_calidad.py              # simula raw, corre 2 veces, compara: debe terminar en TODO CUMPLE
python calidad/ejecutar_calidad.py --base datos/lake_prueba    # contra el raw simulado, rutas locales
```
Escala completa: ≈ 20 s y ≈ 1.1 GB de RAM pico (DuckDB limitado a 1 GB con `--memoria`).
