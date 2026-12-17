# 02 · PRD — Requisitos y criterios de aceptación (agente Product Manager — BMAD)

Cada requisito dice **cómo se comprueba** y **dónde queda la evidencia**. Códigos del checklist de cobertura entre paréntesis.

## Requisitos funcionales
| ID | Requisito | Criterio de aceptación | Evidencia |
|---|---|---|---|
| FR-01 (F1–F4) | Cuatro fuentes: PostgreSQL (5 tablas relacionadas), MongoDB (averías), CSV (clima, tarifas), Kafka (lecturas) | Los conteos cargados coinciden con los del generador: 500 clientes, 508 medidores, 2 000 facturas, 240 averías, 1 470 240 eventos | `generadores/README.md`, salida de `cargar_fuentes.py` |
| FR-02 (F5, F6) | Datos deterministas con patrones del negocio | Mismos bytes con la misma semilla; `verificar_datos.py` → TODO CUMPLE EL CONTRATO | `datos/verdad_terreno.json` |
| FR-03 (I1–I4) | NiFi lleva **todas** las fuentes a `raw/<carpeta>/dt=AAAA-MM-DD/` | 8 carpetas con objetos; incremental: 500 → 0 → 100 filas; Kafka en micro-lotes de 1 000 | `nifi/*.json`, `scripts/nifi_flujos.py` |
| FR-04 (C1–C5) | ≥ 6 reglas de calidad; curated en Parquet particionado; rejected con motivo; reporte; idempotencia | 9 reglas; 2.ª corrida con los mismos conteos | `calidad/`, reporte de calidad |
| FR-05 (D1–D5) | Estrella con ≥ 1 hecho y ≥ 3 dimensiones, granularidad, claves sustitutas, carga idempotente y cuadrada | 4 hechos, 4 dimensiones; `validar_cuadre` 6 de 6; huella idéntica tras 2 corridas | `sql/dw/`, `dags/dw_lib.py` |
| FR-06 (O1) | DAG de Airflow con ≥ 4 tareas | cargar dimensiones → cargar hechos → validar cuadre → refrescar cubo, en verde | `dags/dw_distribucion_electrica.py` |
| FR-07 (U1–U3) | ROLLUP, CUBE, vista materializada, medidas aditivas bien tratadas | `mv_cubo_consumo` (450 filas); `v_rollup_tiempo`; demanda máxima agregada con MAX | `sql/dw/02_cubo.sql` |
| FR-08 (B1–B4) | Dashboard con ≥ 5 gráficos y ≥ 2 filtros; las 3 preguntas; hoja con ≥ 3 hallazgos | 7 tarjetas, 3 filtros conectados; `probar_consultas.py` y `cifras_hoja.py` → todo coincide | `metabase/`, `docs/hoja_decisiones.md` |
| FR-09 (S1–S2) | Matriz ponderada de PostgreSQL, MongoDB y Redis con mediciones propias | 37 filas de medición, resultados idénticos entre motores | `benchmarks/resultados.csv` |
| FR-10 (G1–G6) | Roles de mínimo privilegio, enmascarado, clasificación y retención (Ley 8968), respaldo con checksum | `probar_seguridad.py` y `minio_seguridad.sh` → TODO CUMPLE; restauración con huella idéntica | `sql/dw/03_seguridad.sql`, `docs/`, `respaldo/` |
| FR-11 (R1–R3) | Reproducible: `up` + `bootstrap`, README con tiempos, repo Git | Dos corridas desde cero sin tocar nada (225 s y 280 s), más una tercera desde un `git clone` en sandbox (302 s) | `README.md`, `scripts/bootstrap.sh` |

## Requisitos no funcionales
| ID | Requisito | Medida |
|---|---|---|
| NFR-1 | **Memoria**: todo corre en 7.6 GB | ≈ 5.4 GB en uso con los 10 servicios arriba (`docker stats`) |
| NFR-2 | **Sin internet** tras descargar imágenes | Airflow con `duckdb`, `pyarrow`, `psycopg2` y `httpfs` instalados en la imagen; `up --pull never`; bootstrap desde cero en una red `internal` de Docker: 279 s, mismas huellas (`respaldo/prueba_sin_internet.txt`) |
| NFR-3 | **Idempotencia** en cada capa | Calidad, DW y bootstrap repetibles con el mismo resultado |
| NFR-4 | **Privacidad**: sin datos personales reales; PII solo en raw/fuente | El DW no tiene columnas `nombre`, `direccion` ni `numero_servicio` |
| NFR-5 | **Mínimo privilegio** | `u_bi` y `rol_analista` no leen `fact_*`; `u_lake_analista` no lee `raw/` |
| NFR-6 | **Tiempo de entrega al usuario** | Bootstrap completo en menos de 5 min en la PC de la defensa |

## Épicas
E1 Entorno · E2 Datos y fuentes · E3 Ingesta (NiFi) · E4 Calidad · E5 DW y orquestación · E6 Dashboard y decisiones · E7 Selección de SGBD · E8 Seguridad, respaldo y normativa · E9 Reproducibilidad y defensa. (Historias en `04_stories.md`.)
