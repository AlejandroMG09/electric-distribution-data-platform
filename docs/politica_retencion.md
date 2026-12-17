# Política de retención

## 1. Fundamento
El art. 6, punto 1 (Actualidad) de la Ley N.º 8968 dice que el responsable "eliminará los datos que hayan dejado de ser pertinentes o necesarios, en razón de la finalidad para la cual fueron recibidos y registrados", y que no se conservarán datos que puedan afectar a su titular pasados diez años desde los hechos, salvo norma especial; si hay que conservarlos más tiempo, deben quedar "desasociados de su titular". **La ley no fija plazos de 90 días ni de 24 meses**: esos plazos son una propuesta del grupo, justificada por la finalidad de cada capa. Texto verificado en la copia de [SUTEL](https://www.sutel.go.cr/sites/default/files/normativas/ley_proteccion_de_la_persona_frente_al_tratamiento_de_sus_ley_8968.pdf).

## 2. Plazos propuestos

| Dato | Dónde | Plazo | Al vencer | Por qué ese plazo |
|---|---|---|---|---|
| `raw/` con datos personales (nombre, dirección, número de servicio) | MinIO | **90 días** | Eliminar, o anonimizar reemplazando por `cliente_pseudo` | Raw solo sirve para reprocesar; tras la validación ya no es "necesario" (art. 6.1) y es la capa con más riesgo |
| `curated/` y DW (seudonimizados) | MinIO, PostgreSQL | **24 meses** | Eliminar (`sql/dw/retencion.sql`) | Permite comparar dos ciclos anuales completos de consumo; sin PII directa |
| Lecturas de 15 minutos | `curated/lecturas` | **12 meses** | Conservar solo el agregado horario (`fact_consumo_hora`) | El detalle de 15 min es el más voluminoso e invasivo del hogar; el análisis de picos se hace por hora |
| `rejected/` | MinIO | 90 días | Eliminar | Es material de depuración; el reporte de calidad (`curated/_calidad`) se conserva con el curated |
| Respaldos del DW | disco | 30 días (3 copias) | Eliminar | Un respaldo viejo conserva datos que ya se purgaron del DW |

## 3. Cómo se aplica
- **DW:** `sql/dw/retencion.sql` borra hechos anteriores a una fecha de corte y deja conteos antes/después. Por defecto simula (hace `ROLLBACK`); con `-v aplicar=true` confirma y refresca el cubo. Sin `-v corte` usa *hoy − 24 meses*.
  ```
  docker compose exec -T postgres-dw psql -U estudiante -d dw -v corte=2026-10-15 < sql/dw/retencion.sql
  docker compose exec -T postgres-dw psql -U estudiante -d dw -v corte=2026-10-15 -v aplicar=true < sql/dw/retencion.sql
  ```
  Las dimensiones se conservan (el seudónimo no es PII directa y los hechos futuros lo reutilizan).
- **Lake (raw/curated/rejected):** se elimina con `mc rm --recursive --force --older-than 90d lake/datalake/raw/...` por carpeta (o una regla de ciclo de vida de MinIO). El proyecto **documenta** el procedimiento y lo demuestra con el comando; no hay un job programado.
- **Recarga tras purgar:** si el curated aún tiene los datos viejos, la siguiente corrida del DAG los volvería a cargar. Por eso la purga del lake y la del DW se hacen en el mismo orden: lake primero, DW después.

## 4. Pendiente (fuera del alcance, se declara)
- Atender solicitudes de **supresión/rectificación** de un titular (art. 7, respuesta en 5 días hábiles): requeriría borrar al cliente en fuente, raw y dar de baja su `cliente_pseudo` en el DW.
- Los respaldos antiguos no se reescriben al suprimir un cliente; se vencen por el plazo de 30 días.
