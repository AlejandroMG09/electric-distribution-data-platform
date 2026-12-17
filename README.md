# Electric Distribution Data Platform: Real-Time & Batch Analytics

Plataforma de datos de extremo a extremo para una distribuidora eléctrica (clientes, medidores inteligentes, tarifas, facturación y averías) orientada a responder tres preguntas analíticas: *¿cuándo se dispara la demanda?*, *¿en qué zonas hay pérdidas anómalas?* y *¿qué clientes consumen de forma atípica?*

## Arquitectura y flujo de datos

```text
PostgreSQL · MongoDB · CSV · Kafka  →  NiFi  →  MinIO (raw → curated / rejected)  →  DW estrella (PostgreSQL)
                                                                                          ↓
                                                        Airflow (orquestación) → cubo OLAP → Metabase (dashboard)
```

- **Fuentes:** PostgreSQL (`postgres-fuente`), MongoDB (averías), archivos CSV (clima y tarifas) y Kafka (lecturas en tiempo real).
- **Ingesta:** Apache NiFi (8 *process groups*) hacia la capa `raw` en MinIO.
- **Calidad y Data Lake:** DuckDB procesa `raw → curated / rejected` aplicando 9 reglas de validación.
- **Data Warehouse & OLAP:** Modelo en estrella y vista materializada de cubo en PostgreSQL (`postgres-dw`), orquestado por Apache Airflow.
- **Caché y BI:** Redis para caché de última lectura y Metabase para visualización.

## Requisitos

- Docker y Docker Compose (v2).
- Python 3 en el host (solo biblioteca estándar).

## Cómo levantar el proyecto

1. Copia el archivo de variables de entorno de desarrollo:
   ```bash
   cp .env.example .env
   ```
   *(El `docker-compose.yml` incluye estos mismos valores por defecto si `.env` no existe).*

2. Levanta los contenedores:
   ```bash
   docker compose up -d
   ```

3. Ejecuta el script de inicialización (genera datos sintéticos, carga fuentes, crea esquemas, despliega flujos de NiFi, ejecuta calidad, corre el DAG de Airflow y configura el dashboard de Metabase):
   ```bash
   ./scripts/bootstrap.sh
   ```
   > En Windows también puedes usar `levantar_proyecto.bat`.

   `bootstrap.sh` es idempotente: puede volver a ejecutarse sin romper `curated/` ni el DW (`raw/` y `rejected/` acumularán nuevas publicaciones en Kafka).

## Servicios y accesos locales

| Servicio | URL | Credenciales por defecto (dev) |
|---|---|---|
| NiFi | https://localhost:8443/nifi | `admin` / `nifiPass12345` |
| MinIO (consola) | http://localhost:9001 | `lakeadmin` / `lakepass123` |
| Airflow | http://localhost:8080 | `admin` / ver `docker compose exec airflow cat /opt/airflow/standalone_admin_password.txt` |
| Metabase | http://localhost:3000 | `admin@isw623.local` / `Isw623-grupo10` |
| PostgreSQL fuente / DW | `localhost:5433` / `localhost:5434` | `estudiante` / `isw623` |

## Streaming en tiempo real y caché (Redis)

```bash
# Poblar caché de última lectura por medidor en Redis
docker compose run --rm tools python generadores/cache_ultima_lectura.py --salir-si-vacio 15

# Emitir lecturas en vivo por Kafka → NiFi → MinIO (raw)
docker compose run --rm tools python generadores/productor_kafka.py --modo vivo --cada 5

# Simular cambios incrementales en clientes para probar la ingesta incremental de NiFi
docker compose run --rm tools python generadores/simular_cambios.py --n 100 --tabla clientes
```

## Verificación y pruebas

```bash
# Verificar integridad del Data Warehouse contra los datos generados
docker compose run --rm tools python scripts/verificar_dw.py --datos datos --dsn "host=postgres-dw dbname=dw user=estudiante password=isw623"

# Probar roles y permisos en PostgreSQL (fuente y DW)
docker compose run --rm tools python scripts/probar_seguridad.py --host postgres-dw --host-fuente postgres-fuente --puerto-dw 5432 --puerto-fuente 5432

# Probar políticas de acceso en MinIO
bash scripts/minio_seguridad.sh
```

## Estructura del repositorio

| Carpeta | Contenido |
|---|---|
| `generadores/` | Generador de datos sintéticos, cargador de fuentes, productor de Kafka y caché Redis |
| `nifi/` | Flujos de NiFi exportados (8 *process groups*) desplegados con `scripts/nifi_flujos.py` |
| `calidad/` | Reglas de calidad (`raw → curated / rejected`) en DuckDB |
| `sql/fuente/`, `sql/dw/` | DDL de fuentes, modelo estrella, cubo OLAP, vistas BI, seguridad y retención |
| `dags/` | DAG `dw_distribucion_electrica` de Airflow |
| `metabase/` | Definición exportada y script de creación del dashboard (`crear_dashboard.py`) |
| `scripts/` | `bootstrap.sh`, configuración de NiFi, políticas de MinIO y scripts de verificación |
| `benchmarks/` | Scripts de medición de rendimiento (`preparar.py`, `medir.py`, `pgbench`) |
| `docs/` | Contratos de datos, clasificación, retención y consultas SQL del dashboard |
| `drivers/` | Driver JDBC de PostgreSQL requerido por NiFi |
| `sandbox/` | Configuración auxiliar para ejecución en red aislada (`docker-compose.offline.yml`) |
