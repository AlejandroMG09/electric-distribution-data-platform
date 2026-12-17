-- Retención en el DW (política: docs/politica_retencion.md). Elimina datos más antiguos que la fecha de corte y muestra conteos antes/después.
--   Simulación (no cambia nada):  psql -U estudiante -d dw -v corte=2026-10-15 < sql/dw/retencion.sql
--   Aplicar de verdad:            psql -U estudiante -d dw -v corte=2026-10-15 -v aplicar=true < sql/dw/retencion.sql
--   Sin -v corte: se usa hoy - 24 meses (el plazo de la política para curated y DW seudonimizados).
-- Requiere un usuario con permiso de borrado sobre dw.* (rol_admin_dw; en desarrollo, `estudiante`). Una sola transacción.
-- Las dimensiones se conservan (dim_cliente es solo seudónimo + segmento + estado; dim_tiempo es un calendario).
-- El tope de 12 meses para el detalle de 15 minutos aplica al lake (curated/lecturas); en el DW solo existe el agregado horario.
\set ON_ERROR_STOP on
SELECT (CURRENT_DATE - INTERVAL '24 months')::date AS corte_defecto \gset
\if :{?corte}
\else
  \set corte :corte_defecto
\endif
\if :{?aplicar}
\else
  \set aplicar false
\endif
\echo 'Fecha de corte (se elimina lo anterior a):' :corte '| aplicar =' :aplicar

SET search_path = dw;
BEGIN;
CREATE TEMP TABLE _ret ON COMMIT DROP AS SELECT 'antes'::text AS momento, 'fact_consumo_hora'::text AS tabla, count(*) AS filas FROM fact_consumo_hora
  UNION ALL SELECT 'antes', 'fact_energia_zona_hora', count(*) FROM fact_energia_zona_hora
  UNION ALL SELECT 'antes', 'fact_factura', count(*) FROM fact_factura
  UNION ALL SELECT 'antes', 'fact_averia', count(*) FROM fact_averia;

DELETE FROM fact_consumo_hora      WHERE tiempo_key < (to_char(:'corte'::date, 'YYYYMMDD') || '00')::int;
DELETE FROM fact_energia_zona_hora WHERE tiempo_key < (to_char(:'corte'::date, 'YYYYMMDD') || '00')::int;
DELETE FROM fact_factura           WHERE tiempo_key < (to_char(:'corte'::date, 'YYYYMMDD') || '00')::int;
DELETE FROM fact_averia            WHERE tiempo_key < (to_char(:'corte'::date, 'YYYYMMDD') || '00')::int;

INSERT INTO _ret SELECT 'despues', 'fact_consumo_hora', count(*) FROM fact_consumo_hora
  UNION ALL SELECT 'despues', 'fact_energia_zona_hora', count(*) FROM fact_energia_zona_hora
  UNION ALL SELECT 'despues', 'fact_factura', count(*) FROM fact_factura
  UNION ALL SELECT 'despues', 'fact_averia', count(*) FROM fact_averia;

SELECT tabla, a.filas AS antes, d.filas AS despues, a.filas - d.filas AS eliminadas
FROM _ret a JOIN _ret d USING (tabla) WHERE a.momento = 'antes' AND d.momento = 'despues' ORDER BY tabla;

-- El cubo se rehace tras aplicar (si no, mostraría datos ya purgados).
SELECT CASE WHEN :'aplicar' = 'true' THEN 'CONFIRMADO: cambios aplicados' ELSE 'SIMULACION: se deshacen los cambios' END AS resultado;
\if :aplicar
  COMMIT;
  SELECT dw.refrescar_cubo();
\else
  ROLLBACK;
\endif
