# 03 · Arquitectura (agente Arquitecto — BMAD)

## Flujo de datos
```
PostgreSQL (5 tablas) ─┐
MongoDB (averías)      ├─► NiFi 2.0 (8 process groups) ─► MinIO  s3://datalake/raw/<fuente>/dt=AAAA-MM-DD/
CSV (clima, tarifas)   │                                    │ calidad (DuckDB, 9 reglas)
Kafka (lecturas 15')  ─┘                                    ▼
                                         curated/ (Parquet por dt)  +  rejected/ (con motivo)  +  curated/_calidad (reporte)
                                                            │ Airflow: dimensiones → hechos → cuadre → cubo
                                                            ▼
                         PostgreSQL DW (esquema dw): 4 dimensiones, 4 hechos, mv_cubo_consumo, vistas v_*
                                                            │
                                                            ▼
                                       Metabase (u_bi, solo vistas): 7 tarjetas, 3 filtros
Kafka ─► cache_ultima_lectura.py ─► Redis  ultima_lectura:<medidor_id>
```

## Servicios y presupuesto de memoria
| Servicio | Imagen | Puerto host | Límite | Uso medido |
|---|---|---|---|---|
| postgres-fuente | postgres:16 | 5433 | 512 MB | 55 MB |
| postgres-dw | postgres:16 | 5434 | 768 MB | 267 MB |
| mongo | mongo:7 | 27017 | 512 MB | 220 MB |
| redis | redis:7 (100 MB maxmemory) | 6379 | 128 MB | 18 MB |
| kafka | apache/kafka:3.8.0 (KRaft) | 29092 | 768 MB | 637 MB |
| minio | chainguard/minio | 9000/9001 | 512 MB | 398 MB |
| nifi | apache/nifi:2.0.0 | 8443 | 3 GB | 1.58 GB |
| airflow | apache/airflow:2.10.2 (imagen propia) | 8080 | 2 GB | 1.45 GB |
| metabase | metabase/metabase:v0.50.26 | 3000 | 1 GB | 759 MB |
| **Total** | | | **≈ 9.3 GB** | **≈ 5.4 GB** |

## Registro de decisiones (ADR)
| ID | Decisión | Alternativas | Motivo |
|---|---|---|---|
| ADR-01 | **Pérdida = entregado (medidor de cabecera) − Σ clientes**, por zona y hora; anómala si > 10 % de lo registrado | Estimar pérdidas con un porcentaje fijo | Sin un medidor de cabecera no hay con qué comparar; con él, el dato es medible y auditable |
| ADR-02 | **Cuatro hechos** con granularidades distintas (cliente-hora, zona-hora, factura, avería) | Un único hecho ancho | Un hecho ancho mezclaría granularidades y duplicaría kWh al sumar |
| ADR-03 | **`demanda_max_kw` no aditiva**: se agrega con MAX o se suma solo dentro de la misma hora ("demanda coincidente") | Sumar entre horas | Sumar picos de horas distintas inventa una demanda que nunca existió |
| ADR-04 | **`dim_tarifa` SCD tipo 2** alimentada por el CSV de tarifas vigentes | Sobrescribir la tarifa | Las facturas viejas deben seguir ligadas a la tarifa que regía entonces |
| ADR-05 | **Seudonimización**: `cliente_pseudo` = hash con sal del número de servicio; PII solo en la fuente y en `raw/` | Anonimizar todo | El soporte necesita identificar al cliente por la fuente; el DW no |
| ADR-06 | **Extracción incremental** por `fecha_modificacion` (`QueryDatabaseTableRecord`) | Recarga completa | Demostrable: 500 → 0 → 100 filas |
| ADR-07 | **Idempotencia por capa**: clave de negocio `(medidor_id, ts)`, partición Parquet determinista, `INSERT … ON CONFLICT DO UPDATE` | Borrar y recargar | Repetir cualquier paso deja el mismo resultado (huella md5 idéntica) |
| ADR-08 | **Airflow con dependencias horneadas** (`Dockerfile.airflow`) | `_PIP_ADDITIONAL_REQUIREMENTS` | Esa opción descarga paquetes en cada arranque; en la defensa puede no haber internet |
| ADR-09 | **Flujos de NiFi y dashboard creados por API** con scripts versionados, más los flujos exportados a `nifi/` | Construirlos a mano en la interfaz | Reproducible en el bootstrap; el enunciado pide además la exportación |
| ADR-10 | **Metabase conecta como `u_bi`** (solo vistas y cubo) y las vistas del dashboard exponen zona y fecha | Conectar como dueño del DW | Mínimo privilegio; y así los filtros del dashboard aplican a cada tarjeta |
| ADR-11 | **Redis como tercer motor** (caché de última lectura) | Kafka como "almacén de eventos" | Kafka es un broker, no un SGBD; Redis sí se puede medir contra PostgreSQL |
| ADR-12 | **Matriz de SGBD con 3 componentes** (cubo, averías, última lectura) con resultados verificados idénticos entre motores | Medir un solo caso | Cada motor gana en lo suyo; comparar velocidad entre respuestas distintas no vale |
| ADR-13 | **Políticas de acceso en MinIO** (`u_nifi`, `u_calidad`, `u_lake_analista`) | Solo `lakeadmin` | La PII vive en `raw/`; el analista del lake no la necesita |
| ADR-14 | **Retención**: raw 90 días, curated y DW 24 meses, lecturas de 15 min 12 meses; plazos propuestos por el grupo | Conservar todo | Art. 6.1 de la Ley 8968 (datos no necesarios deben eliminarse); la ley no fija esos plazos |
