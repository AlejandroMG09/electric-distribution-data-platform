-- Huella del contenido del DW: UNA línea por tabla -> tabla|filas|md5 del contenido ordenado.
-- Sirve para probar un respaldo: la huella ANTES del pg_dump y la huella DESPUÉS de restaurar deben ser idénticas.
--   docker compose exec -T postgres-dw psql -U estudiante -d dw -At < sql/dw/huella.sql > respaldo/huella_antes.txt
-- (Se ordena por el texto de cada fila, así que no depende del orden físico ni de cómo se restauró.)
SELECT 'dw.dim_cliente|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.dim_cliente t
UNION ALL
SELECT 'dw.dim_tarifa|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.dim_tarifa t
UNION ALL
SELECT 'dw.dim_tiempo|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.dim_tiempo t
UNION ALL
SELECT 'dw.dim_zona|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.dim_zona t
UNION ALL
SELECT 'dw.fact_averia|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.fact_averia t
UNION ALL
SELECT 'dw.fact_consumo_hora|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.fact_consumo_hora t
UNION ALL
SELECT 'dw.fact_energia_zona_hora|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.fact_energia_zona_hora t
UNION ALL
SELECT 'dw.fact_factura|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.fact_factura t
UNION ALL
SELECT 'dw.mv_cubo_consumo|' || count(*) || '|' || COALESCE(md5(string_agg(t::text, ',' ORDER BY t::text)), '-') FROM dw.mv_cubo_consumo t
ORDER BY 1;
