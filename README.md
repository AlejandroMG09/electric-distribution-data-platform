# Plataforma de datos para una distribuidora eléctrica

**ISW-623 Base de Datos Avanzadas · UTN Sede San Carlos · Proyecto Final · Grupo 10**
**Integrantes:** Javier Mendoza · Andrey Hernández
**Caso:** Distribución eléctrica (clientes, medidores inteligentes, tarifas y facturación). Responde tres preguntas: *¿cuándo se dispara la demanda?*, *¿en qué zonas hay pérdidas anómalas?* y *¿qué clientes consumen de forma atípica?*

## Flujo de datos
```
PostgreSQL · MongoDB · CSV · Kafka  →  NiFi  →  MinIO (raw → curated / rejected)  →  DW estrella (PostgreSQL)
                                                                                          ↓
                                                        Airflow (orquestación) → cubo OLAP → Metabase (dashboard)
```

## Requisitos
Docker Desktop (WSL2) con ≥ 8 GB asignados, las imágenes ya descargadas (el compose no baja nada más al arrancar) y Python 3 en el host (solo biblioteca estándar).

## Levantar el entorno (dos comandos)
```bash
cp .env.example .env            # una vez (el compose trae los mismos valores por defecto)
docker compose up -d            # ≈ 15 s
./scripts/bootstrap.sh          # ≈ 4–5 min: datos, NiFi, raw, calidad, DW, DAG y dashboard
```
`bootstrap.sh` puede repetirse sin romper nada: `curated/` y el DW no cambian, pero `raw/` y `rejected/` acumulan la nueva publicación en Kafka. Desde cero (`docker compose down -v`) se midió dos veces:

| Etapa | Tiempo (2.ª corrida, `--pull never`) |
|---|---|
| `docker compose up -d` (10 servicios) | 14 s |
| Espera de servicios (NiFi y Airflow tardan en arrancar) | 45 s |
| Datos sintéticos + carga de fuentes (PostgreSQL, MongoDB, CSV) | 15 s |
| Esquema del DW, cubo, vistas y seguridad | 3 s |
| Flujos de NiFi + 1,47 M eventos por Kafka → `raw/` | 176 s |
| Calidad `raw → curated / rejected` | 15 s |
| DAG de Airflow (dimensiones → hechos → cuadre → cubo) | 22 s |
| Dashboard de Metabase | 3 s |
| **Total `bootstrap.sh`** | **280 s (2.ª) · 225 s (1.ª)** |

**Sin internet (26-nov-2026):** en una copia limpia del repo, con todos los servicios en una red de Docker `internal` (sin DNS ni ruta al exterior), `up --pull never` tardó 15 s y `bootstrap.sh` desde cero **279 s**, con 6 de 6 `[OK]` y 8 de las 9 huellas md5 del DW idénticas a las del entorno principal (difiere `dim_cliente`: el principal conservaba los 100 clientes modificados por la prueba incremental; hechos y cubo no cambian). Salida completa en [`respaldo/prueba_sin_internet.txt`](respaldo/prueba_sin_internet.txt); para repetirla, ver la cabecera de `docker-compose.offline.yml`.

RAM en uso con todo arriba (`docker stats`, [`respaldo/docker_stats.txt`](respaldo/docker_stats.txt)): ≈ 5,4 GB de 9,3 GB de límites.

| Servicio | Dirección | Credenciales |
|---|---|---|
| NiFi | https://localhost:8443/nifi | `admin` / `nifiPass12345` |
| MinIO (consola) | http://localhost:9001 | `lakeadmin` / `lakepass123` |
| Airflow | http://localhost:8080 | `admin` / la clave de `docker compose exec airflow cat /opt/airflow/standalone_admin_password.txt` |
| Metabase | http://localhost:3000 | `admin@isw623.local` / `Isw623-grupo10` |
| PostgreSQL fuente / DW | localhost:5433 / localhost:5434 | `estudiante` / `isw623` |

## Resultado esperado tras el bootstrap
- `raw/`: 8 carpetas con objetos (`postgres_*`, `mongo_averias`, `csv_clima`, `csv_tarifas`, `kafka_lecturas` con 1 471 micro-lotes).
- Calidad (9 reglas): lecturas 1 470 240 → 1 459 440 curated + 10 800 rechazadas; segunda corrida con los mismos conteos.
- DW: `fact_consumo_hora` 360 000 · `fact_energia_zona_hora` 5 760 · `fact_factura` 1 984 · `fact_averia` 233 · `mv_cubo_consumo` 450; `validar_cuadre` 6 de 6 `[OK]`.
- Dashboard con 8 tarjetas y 3 filtros (Zona, Desde, Hasta; en la tabla de atípicos no aplica Desde), en http://localhost:3000.

## Caché de "última lectura" (Redis) y demo en vivo
```bash
docker compose run --rm tools python generadores/cache_ultima_lectura.py --salir-si-vacio 15   # 508 medidores en Redis
docker compose run --rm tools python generadores/productor_kafka.py --modo vivo --cada 5       # lecturas fluyendo Kafka → NiFi → raw
```

## Verificación
```bash
docker compose run --rm tools python scripts/verificar_dw.py --datos datos --dsn "host=postgres-dw dbname=dw user=estudiante password=isw623"   # TODO CUMPLE
docker compose run --rm tools python scripts/probar_seguridad.py --host postgres-dw --host-fuente postgres-fuente --puerto-dw 5432 --puerto-fuente 5432
bash scripts/minio_seguridad.sh                                  # roles del lake (12 pruebas)
python scripts/capturas_ui.py                                    # capturas de NiFi, lake, Airflow y Metabase → docs/capturas/
```
Las capturas usan Playwright con Chrome en el host. La consola web de MinIO pide aceptar su aviso de licencia antes de mostrar nada, por eso el lake se captura con la salida de `mc`.
**Incremental de NiFi** (1.ª corrida 500 filas → 2.ª 0 → tras `simular_cambios.py --n 100` solo las 100 modificadas):
`docker compose run --rm tools python generadores/simular_cambios.py --n 100 --tabla clientes`

## Respaldo y restauración (checksum + huella)
Comandos exactos en [`sql/dw/README.md`](sql/dw/README.md) §4 y salidas en [`respaldo/`](respaldo/): `dw.dump` (3,3 MB) con `sha256sum -c` en OK,
`pg_dump` 0,9 s / `pg_restore` 4,6 s, `huella_antes.txt` = `huella_despues.txt`; MongoDB (`averias.gz`) restaurado con 240 de 240 documentos.

## Estructura
| Carpeta | Contenido |
|---|---|
| `generadores/` | Generador de datos (semilla 417631076, derivada de los carnés) y productor de Kafka |
| `nifi/` | Flujos de NiFi exportados (8 *process groups*, sin contraseñas); se crean con `scripts/nifi_flujos.py` |
| `calidad/` | Reglas de calidad (raw → curated / rejected) en DuckDB |
| `sql/fuente/`, `sql/dw/` | DDL de la fuente, estrella, cubo, vistas del dashboard (`04_vistas_bi.sql`), seguridad, huella y retención |
| `dags/` | DAG `dw_distribucion_electrica` de Airflow |
| `metabase/` | Definición exportada del dashboard (`dashboard_export.json`); se crea con `metabase/crear_dashboard.py` |
| `benchmarks/` | Mediciones propias para la matriz de SGBD (`resultados.csv`, 37 filas, `hardware.txt`; método en su README). Limpiar `bench` antes del respaldo |
| `respaldo/` | Respaldo y restauración con checksum, tiempos, `docker stats` y la prueba sin internet |
| `docs/` | Contratos, clasificación (Ley 8968), retención, hoja de decisiones, `bmad/` (artefactos BMAD), `capturas/` (8 capturas de las interfaces), `hoja_decisiones.md` y su PDF, `guion_video.md`, `Informe_Proyecto_ISW623_G10.pdf` (APA 7; se regenera con `docs/generar_figuras.py` y `docs/generar_informe.py`) y `defensa_ensayo.md` |
| `scripts/` | `bootstrap.sh`, `nifi_flujos.py`, `capturas_ui.py`, verificaciones y seguridad de MinIO |
| `sandbox/`, `docker-compose.offline.yml` | Override para la prueba sin internet (red `internal` + nginx como único puente de puertos) |

## Datos
Todos los datos son **sintéticos**, generados con una semilla derivada de los carnés del grupo (Faker + numpy). No contienen datos personales reales.

## Fuentes y referencias
- Material del curso ISW-623 (Labs 4, 5, 8, 9 y 10: compose, flujos de NiFi, DAG, cubo y método de mediciones), adaptado al caso eléctrico.
- Ley N.º 8968, *Protección de la persona frente al tratamiento de sus datos personales* (Costa Rica): ver `docs/clasificacion_datos.md`.
- Imágenes: PostgreSQL 16, MongoDB 7, Redis 7, Apache Kafka 3.8, Apache NiFi 2.0, Apache Airflow 2.10, Metabase 0.50, MinIO.
- No se usaron datos públicos externos.
