-- ROLLUP (año > mes > día > hora): subtotales y total general. Nivel 0 = detalle por hora, 15 = total.
-- Uso: docker compose exec -T postgres-dw psql -U estudiante -d dw < sql/dw/rollup_tiempo.sql
SET search_path = dw;
SELECT anio, mes, fecha_cr, hora_cr, nivel, kwh, demanda_max_kw
FROM v_rollup_tiempo
WHERE hora_cr IS NULL            -- solo subtotales por día, mes, año y el total
ORDER BY anio NULLS LAST, mes NULLS LAST, fecha_cr NULLS LAST;
