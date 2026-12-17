# Data warehouse, cubo y orquestación

Contrato de `sql/dw/` y `dags/`. Base `dw`, esquema `dw`, en `postgres-dw`.

## 1. Modelo estrella

Granularidades explícitas y claves sustitutas (`SERIAL`) en dimensiones; las claves naturales son `UNIQUE`. Hechos con PK compuesta para que la carga sea `INSERT … ON CONFLICT DO UPDATE`.

### Dimensiones
| Tabla | Clave sustituta | Clave natural (UNIQUE) | Atributos |
|---|---|---|---|
| `dim_tiempo` (grano **hora**, hora de Costa Rica) | `tiempo_key INT` = `AAAAMMDDHH` | `ts_hora_cr` | `ts_hora_utc, fecha_cr, anio, mes, dia, hora_cr, dia_semana (ISO 1–7), nombre_dia, es_fin_semana, franja (madrugada 0–5 / mañana 6–11 / tarde 12–17 / noche 18–23), es_hora_punta (18–20)` |
| `dim_zona` | `zona_key` | `zona_id` | `nombre, canton` |
| `dim_cliente` (**sin PII**) | `cliente_key` | `cliente_pseudo` | `segmento, estado` |
| `dim_tarifa` (**SCD tipo 2** por vigencia) | `tarifa_key` | (`tarifa_codigo`, `vigente_desde`) | `nombre, segmento_objetivo, cargo_fijo_crc, precio_kwh_crc, vigente_hasta (NULL = vigente)` |

`dim_tiempo` se puebla con **todas** las horas entre la menor y la mayor fecha de lecturas, facturas y averías. Hechos de grano diario (facturas) usan la **hora 00** de ese día; se documenta en el informe.

### Hechos
| Hecho | Grano | FKs | Medidas | Atributos degenerados |
|---|---|---|---|---|
| `fact_consumo_hora` | cliente × hora | `tiempo_key, cliente_key, zona_key, tarifa_key` | `kwh` (aditiva), `demanda_max_kw` (**no aditiva**), `lecturas_n`, `lecturas_marcadas_n` (aditivas) | — |
| `fact_energia_zona_hora` | zona × hora | `tiempo_key, zona_key` | `kwh_entregados` (medidor de cabecera), `kwh_clientes`, `kwh_perdida = entregados − clientes` (aditivas), `demanda_max_cabecera_kw` (no aditiva) | — |
| `fact_factura` | factura | `tiempo_key` (emisión), `cliente_key, zona_key, tarifa_key` | `kwh_facturados, monto_energia_crc, cargo_fijo_crc, monto_total_crc` (aditivas) | `factura_id, periodo, estado, dq_marca` |
| `fact_averia` | avería | `tiempo_key` (hora de `reportada_en`), `zona_key` | `averias` (=1), `clientes_afectados`, `duracion_min` (aditivas; NULL si sigue abierta) | `averia_id, tipo, causa, severidad` |

PK: `(tiempo_key, cliente_key)`, `(tiempo_key, zona_key)`, `factura_id`, `averia_id`.

### Tratamiento de medidas (rúbrica: "aditivas bien tratadas")
- **Aditivas**: `kwh`, montos, `averias`, `clientes_afectados`, `duracion_min`, `kwh_perdida` → `SUM`.
- **No aditiva**: `demanda_max_kw` → `MAX` al agrupar por cualquier eje; solo se suma entre clientes **de la misma hora** (demanda coincidente de una zona/sistema). Nunca se suma entre horas.
- **Derivadas** (no se almacenan; viven en vistas): `% pérdida = 100 × SUM(perdida)/SUM(entregados)`, promedios, conteos distintos.

## 2. Carga (idempotente)

Orden: `dim_tiempo, dim_zona, dim_tarifa, dim_cliente` → `fact_*`. DuckDB lee curated (`s3://` o local) y escribe en PostgreSQL con `INSERT … ON CONFLICT (clave natural / PK) DO UPDATE`. Ejecutar dos veces no cambia conteos ni sumas.

- `fact_consumo_hora`: agrupa `lecturas` curated (solo medidores `tipo = 'cliente'`) por `fecha_cr, hora_cr, cliente`: `kwh = SUM(kwh_intervalo)`, `demanda_max_kw = MAX(demanda_kw)`, `lecturas_n = COUNT(*)`, `lecturas_marcadas_n = COUNT(dq_marca)`. `tarifa_key` = vigencia que contiene la fecha para la tarifa del cliente.
- `fact_energia_zona_hora`: `kwh_entregados` de lecturas de cabecera; `kwh_clientes` = suma de `fact_consumo_hora` de la zona en esa hora.
- `fact_factura` y `fact_averia` desde curated `facturas` y `averias`.

## 3. Validación de cuadre (`validar_cuadre`, falla la tarea si algo no cuadra)

| # | Control | Tolerancia |
|---|---|---|
| 1 | `SUM(fact_consumo_hora.kwh)` = `SUM(kwh_intervalo)` de curated `lecturas` de medidores de cliente | 0.001 kWh |
| 2 | `SUM(fact_consumo_hora.lecturas_n)` = `COUNT(*)` de esas lecturas | 0 |
| 3 | `SUM(fact_energia_zona_hora.kwh_entregados)` = `SUM(kwh_intervalo)` de curated `lecturas` de cabecera | 0.001 kWh |
| 4 | `SUM(fact_factura.monto_total_crc)` = `SUM(monto_total_crc)` de curated `facturas` | 0.01 |
| 5 | `COUNT(fact_averia)` = `COUNT(*)` de curated `averias` | 0 |
| 6 | `COUNT(fact_factura)` = `COUNT(*)` de curated `facturas` | 0 |

## 4. Cubo y vistas analíticas

- **`dw.mv_cubo_consumo`** (vista materializada): `GROUP BY CUBE (zona, segmento, tarifa, franja)` sobre `fact_consumo_hora` con `SUM(kwh)`, `MAX(demanda_max_kw)`, `SUM(lecturas_n)` y `GROUPING(...) AS nivel`; las dimensiones se muestran con `COALESCE(x, '(todas)')`; índice único sobre las 4 columnas (permite `REFRESH … CONCURRENTLY`). Verificación: la fila de nivel total = `SUM(kwh)` del hecho.
- **`ROLLUP`**: consulta `sql/dw/rollup_tiempo.sql` con `ROLLUP (anio, mes, fecha_cr, hora_cr)` sobre kWh y `MAX(demanda)`.
- **Vistas** (lo que consume Metabase):

| Vista | Responde | Definición |
|---|---|---|
| `v_pico_demanda` | ¿Cuándo ocurren los picos? | por `fecha_cr`/`hora_cr`: `kwh`, demanda coincidente, ranking de horas; y mapa de calor `dia_semana × hora_cr` |
| `v_perdidas_zona_dia` | ¿Qué zonas tienen pérdidas anómalas? | por zona y día: `kwh_entregados, kwh_clientes, kwh_perdida, pct_perdida`; `pct_perdida = 100 × kwh_perdida / kwh_clientes` (sobre lo registrado por los clientes); `anomala = pct_perdida > 10` |
| `v_consumo_zona_hora`, `v_consumo_cliente_dia`, `v_facturacion_dia` *(`sql/dw/04_vistas_bi.sql`)* | Base del dashboard | consumo por zona/segmento/hora y por cliente/día; llevan `zona` y `fecha_cr` para que los filtros de Metabase apliquen a todas las tarjetas |
| `v_clientes_atipicos` | ¿Qué clientes tienen consumo atípico? | ventana de 14 días: `kwh_dia_prom` por `cliente_pseudo` frente a la mediana de su segmento; `sobreconsumo` si ratio > 2.5, `subregistro` si ratio < 0.2 |
| `v_averias_zona` | averías por zona/tipo/causa | conteo, clientes afectados, duración media |
| `v_facturacion` | monto facturado por zona/segmento/tarifa/periodo | sumas y `estado` |

**Criterio de éxito de las vistas (contra `datos/verdad_terreno.json`)**: `v_perdidas_zona_dia` marca Pital desde el 15-oct y Pocosol todo el periodo y ninguna otra zona; `v_clientes_atipicos` detecta los 10 atípicos con ≤ 2 falsos positivos; `v_pico_demanda` ubica el pico diario en 18–21 h y los días de ola de calor entre los 2 días de mayor demanda.

## 5. Orquestación — DAG `dw_distribucion_electrica`

Tareas (en orden): `[calidad_a_curated]` *(opcional)* → `cargar_dimensiones` → `cargar_hechos` → `validar_cuadre` → `refrescar_cubo` (`REFRESH MATERIALIZED VIEW CONCURRENTLY`). Sin programación (`schedule=None`), reintentos 1. Variables de entorno: `DW_DSN, CURATED_GLOB, S3_ENDPOINT, S3_KEY, S3_SECRET`. Reejecutar el DAG deja conteos iguales y `validar_cuadre` en verde. El código reutiliza el patrón de `lake/dags/carga_dw.py` y `Lab8/.../dags/dw_eventos.py`.
