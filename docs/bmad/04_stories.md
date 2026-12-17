# 04 · Historias y criterios de aceptación (agente Scrum Master / Dev — BMAD)

Cada historia cierra con su "listo cuando" y la evidencia que lo prueba. **A** = Javier (generador, calidad, DW, consultas, textos) · **B** = Andrey (entorno, NiFi, ejecución, respaldo, dashboard).

| Épica | Historia | Quién | Listo cuando | Evidencia |
|---|---|---|---|---|
| E1 | Como equipo, queremos `docker compose up -d` que levante los 10 servicios con límites de memoria y healthchecks | B | Todos en `running/healthy`; `minio-init` termina en `Exited (0)` | `docker-compose.yml`, `respaldo/docker_stats.txt` |
| E2 | Como analista, quiero datos sintéticos deterministas con patrones del negocio | A | `verificar_datos.py` → TODO CUMPLE EL CONTRATO | `generadores/` |
| E2 | Como equipo, queremos cargar PostgreSQL, MongoDB, CSV y Kafka | B | Conteos = los del generador | salida de `cargar_fuentes.py` y `productor_kafka.py` |
| E3 | Como equipo, queremos que NiFi lleve cada fuente a `raw/` en la convención del curso | B | 8 carpetas con objetos en `dt=<hoy>/` | `scripts/nifi_flujos.py`, `nifi/` |
| E3 | Como equipo, queremos extracción incremental demostrada | B | 500 → 0 → 100 filas | `simular_cambios.py` y el listado de MinIO |
| E4 | Como equipo, queremos ≥ 6 reglas de calidad idempotentes con reporte | A | 2.ª corrida con los mismos conteos | `calidad/`, reporte |
| E5 | Como equipo, queremos una estrella cargada por un DAG que cuadre contra curated | A/B | DAG en verde dos veces; 6 de 6 `[OK]`; huella igual | `sql/dw/`, `dags/` |
| E5 | Como analista, quiero un cubo con ROLLUP, CUBE y vista materializada | A | `mv_cubo_consumo` 450 filas; suma total = 439 788.680 kWh | `02_cubo.sql` |
| E6 | Como jefatura, quiero un dashboard que responda las 3 preguntas, con filtros | B | Cambiar `Zona` actualiza las 7 tarjetas | `metabase/crear_dashboard.py` |
| E6 | Como jefatura, quiero una hoja con ≥ 3 hallazgos (cifra, acción, limitación) | A | `cifras_hoja.py` → TODAS LAS CIFRAS COINCIDEN | `docs/hoja_decisiones.md` |
| E7 | Como equipo, queremos justificar el SGBD con mediciones propias | A/B | Resultados idénticos entre motores; 37 filas | `benchmarks/` |
| E8 | Como auditor, quiero roles de mínimo privilegio, datos enmascarados y políticas del lake | A | `probar_seguridad.py` y `minio_seguridad.sh` → TODO CUMPLE | `sql/dw/03_seguridad.sql`, `scripts/` |
| E8 | Como equipo, queremos respaldo y restauración probados con checksum | B | `sha256sum -c` OK y `huella_antes` = `huella_despues` | `respaldo/` |
| E8 | Como auditor, quiero clasificación (Ley 8968) y política de retención | A | Artículos verificados en el texto de la ley | `docs/clasificacion_datos.md`, `docs/politica_retencion.md` |
| E9 | Como evaluador, quiero reproducir todo desde cero con dos comandos | B | Dos corridas desde cero + una desde `git clone` | `README.md` (tiempos) |
| E9 | Como equipo, queremos ensayar la defensa y el cambio en vivo | A/B | Los 3 cambios del ensayo en 34 s, revertidos | `scripts/ensayo_cambios_en_vivo.sh`, `docs/defensa_ensayo.md` |

## Orden de dependencia
E1 → E2 → E3 → E4 → E5 → (E6, E7, E8) → E9. El camino crítico es E1 → E3 → E4 → E5: sin un DW cargado no hay dashboard, mediciones ni respaldo que probar.
