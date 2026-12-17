# Lake y calidad

Contrato de la ingesta (NiFi → raw) y de la calidad (raw → curated / rejected). Implementa `calidad/`; los flujos de NiFi los crea `scripts/nifi_flujos.py`.

## 1. Bucket y rutas (convención del curso, Clase 5)

Bucket `datalake`:
```
raw/<carpeta>/dt=AAAA-MM-DD/<entidad>_<AAAAMMDD_HHMMSS>.<ext>     dt = fecha de INGESTA; nunca se modifica
rejected/<carpeta>/dt=AAAA-MM-DD/rechazados.parquet
curated/<entidad>/dt=AAAA-MM-DD/part.parquet                        dt = fecha de NEGOCIO
curated/_calidad/reporte_<AAAAMMDD_HHMMSS>.json
```

| Fuente | Carpeta raw | Formato | Entidad curated | `dt` en curated |
|---|---|---|---|---|
| PG `zonas` | `postgres_zonas` | `.json` (array) | `zonas` | `--corte` |
| PG `tarifas` | `postgres_tarifas` | `.json` | `tarifas` | `--corte` |
| PG `clientes` | `postgres_clientes` | `.json` | `clientes` | `--corte` |
| PG `medidores` | `postgres_medidores` | `.json` | `medidores` | `--corte` |
| PG `facturas` | `postgres_facturas` | `.json` | `facturas` | `fecha_emision` |
| Mongo `averias` | `mongo_averias` | `.json` | `averias` | fecha CR de `reportada_en` |
| CSV clima | `csv_clima` | `.csv` | `clima` | `fecha` |
| CSV tarifas | `csv_tarifas` | `.csv` | `tarifas_vigentes` | `--corte` |
| Kafka | `kafka_lecturas` | `.jsonl` (micro-lotes ≈ 1 000 eventos / 30 s) | `lecturas` | `fecha_cr` |

`--corte` por defecto = fecha de hoy. Los catálogos conservan el estado más reciente por clave (mayor `fecha_modificacion`).

## 2. Ingesta (NiFi)

- PG: `QueryDatabaseTableRecord`, *Maximum-value Column* = `fecha_modificacion`, escritor JSON. Prueba: 1ª corrida = todo; 2ª = 0 filas; tras `simular_cambios.py --n 100` = solo esas 100.
- Mongo: `GetMongo` (base `electrica`, colección `averias`). CSV: `ListFile` → `FetchFile`. Kafka: `ConsumeKafka` → `MergeContent` → `PutS3Object`.
- Los scripts de calidad leen con esquema tolerante (`read_json_auto`/`try_cast`) y aceptan `s3://` **o rutas locales** (desarrollo sin el stack).

## 3. Reglas de calidad (≥ 6 exigidas; hay 9)

Acción: **R** rechazar (va a `rejected` con motivo) · **C** corregir · **M** marcar (se conserva con `dq_marca`).

| ID | Entidad | Regla | Acción | Motivo / marca |
|---|---|---|---|---|
| RC-01 | lecturas | `kwh_intervalo` nulo o < 0, o `ts` nulo/no interpretable | R | `kwh_invalido`, `ts_invalido` |
| RC-02 | lecturas | duplicado por (`medidor_id`, `ts`): se conserva el primero por orden de llegada | R | `duplicado` |
| RC-03 | lecturas | `medidor_id` inexistente en `medidores` curated | R | `medidor_desconocido` |
| RC-04 | lecturas | `voltaje_v` fuera de [108, 132] o `kwh_intervalo` > 15 (este último solo en medidores `tipo = 'cliente'`; la cabecera suma muchos clientes) | M | `dq_marca = voltaje_fuera_rango` / `kwh_atipico` |
| RC-05 | clientes | `segmento`: trim, minúsculas, sin tildes, alias `resid`→`residencial`, `com`→`comercial`, `ind`→`industrial` | C | contador de corregidos |
| RC-06 | facturas | `kwh_facturados` < 0 o `fecha_vencimiento` < `fecha_emision` | R | `factura_inconsistente` |
| RC-07 | facturas | `monto_total_crc` ≠ `monto_energia_crc` + `cargo_fijo_crc` (tolerancia 0.01) | M | `dq_marca = monto_no_cuadra` |
| RC-08 | averías | `restablecida_en` < `reportada_en`, o `zona_id` nulo/inexistente | R | `averia_invalida` |
| RC-00 | todas | clave nula (o `tipo` de medidor / `numero_servicio` / `codigo` nulos): no se espera ninguna, debe dar 0 | R | `clave_nula`, … |
| RC-09 | clima | `temp_max_c` fuera de [5, 45] → R (`temp_fuera_rango`); duplicado (`fecha`,`zona_id`) → se conserva el último → R (`duplicado`) | R | — |

Los conteos esperados por regla son los de `datos/verdad_terreno.json` (tolerancia 0): el reporte debe coincidir.

## 4. Formatos de salida

**Curated (Parquet, compresión snappy), esquemas mínimos:**

| Entidad | Columnas |
|---|---|
| `lecturas` | `lectura_id, medidor_id, ts_utc (TIMESTAMP), fecha_cr (DATE), hora_cr (SMALLINT), kwh_intervalo (DOUBLE), demanda_kw, voltaje_v, dq_marca (VARCHAR nullable)` |
| `clientes` | `cliente_id, cliente_pseudo, zona_id, segmento (normalizado), tarifa_id, estado, fecha_alta` — **sin** nombre, dirección ni número de servicio |
| `medidores` | `medidor_id, tipo, cliente_id, zona_id, activo` |
| `zonas`, `tarifas` | todas sus columnas |
| `tarifas_vigentes` | `tarifa_codigo, vigente_desde, vigente_hasta, cargo_fijo_crc, precio_kwh_crc` |
| `facturas` | todas sus columnas + `dq_marca` |
| `averias` | `averia_id, zona_id, reportada_en, restablecida_en, tipo, causa, severidad, clientes_afectados, duracion_min` |
| `clima` | `fecha, zona_id, temp_max_c, temp_min_c, lluvia_mm, humedad_pct` |

`cliente_pseudo = substr(sha256(numero_servicio || PSEUDO_SALT), 1, 16)`; `PSEUDO_SALT` por variable de entorno (default `isw623-g10-salt`).

**Rejected** (`rejected/<carpeta>/dt=<dt de la ingesta en raw>/rechazados.parquet`): `entidad, regla_id, motivo, registro_json` — sin marcas de tiempo de proceso (para que sea idempotente). En `clientes` el `registro_json` **omite** `nombre`, `direccion` y `numero_servicio` (los datos personales solo viven en la fuente y en raw).

**Reporte** (`curated/_calidad/reporte_<AAAAMMDD_HHMMSS>.{json,md}` y copia en `datos/reportes/`): por entidad `{raw, curated, rechazadas, versiones_anteriores, particiones, cuadre, huella_curated}` y por regla `{accion, afectados, motivos}`. `huella_*` = suma de `hash(fila)` del contenido; dos corridas sobre el mismo raw deben dar la misma huella (prueba de idempotencia). Cuadre: `raw = curated + rechazadas + versiones_anteriores`.

## 5. Idempotencia

- Cada ejecución lee **todo** raw de la entidad y reescribe las particiones `dt=` afectadas con nombre fijo `part.parquet` (sobrescritura determinista). Dos corridas seguidas dejan conteos y contenido idénticos.
- Raw puede acumular objetos repetidos (el nombre lleva timestamp, como pide el curso); la deduplicación ocurre en curated (RC-02, "último por clave" en catálogos).
- `calidad/limpiar_a_curated.py --raw <glob> --curated <ruta> --rejected <ruta> [--entidad <e>] [--s3-endpoint minio:9000] [--corte AAAA-MM-DD] [--memoria 1GB]` (la entidad se deduce de la carpeta del patrón); `calidad/ejecutar_calidad.py` corre todas en orden (zonas, tarifas, clientes, medidores, tarifas_vigentes, clima, averias, facturas, lecturas: `averias` necesita `zonas` y `lecturas` necesita `medidores`) y escribe el reporte. `simular_raw.py` y `verificar_calidad.py` prueban todo sin servicios. `calidad/README.md` lista el comando exacto por entidad.
- Lectura tolerante al formato de NiFi: fechas ISO o epoch ms, `{"$date": …}`, números como texto, arreglo JSON o NDJSON, columnas ausentes. El `.jsonl` y el `.json` de una misma carpeta se leen juntos.
- Curated y rejected de una entidad se **reconstruyen completos** en cada corrida (se borra el prefijo y se reescribe); raw nunca se toca.
