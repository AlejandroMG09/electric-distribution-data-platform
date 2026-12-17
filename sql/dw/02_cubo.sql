-- Cubo OLAP (CUBE / ROLLUP), vistas analíticas y refresco. Requiere 01_ddl.sql. Idempotente.
--   docker compose exec -T postgres-dw psql -U estudiante -d dw < sql/dw/02_cubo.sql
SET search_path = dw;

-- ============================================================ CUBO: CUBE(zona, segmento, tarifa, franja)
-- nivel = GROUPING(...): 0 = detalle completo (las 4 dimensiones), 15 = total general.
-- kwh se SUMA; demanda_max_kw (no aditiva) usa MAX: es la mayor demanda individual de un medidor en cualquier hora del grupo.
DROP MATERIALIZED VIEW IF EXISTS mv_cubo_consumo CASCADE;
CREATE MATERIALIZED VIEW mv_cubo_consumo AS
SELECT COALESCE(z.nombre, '(todas)')          AS zona,
       COALESCE(c.segmento, '(todos)')        AS segmento,
       COALESCE(tf.tarifa_codigo, '(todas)')  AS tarifa,
       COALESCE(t.franja, '(todas)')          AS franja,
       GROUPING(z.nombre, c.segmento, tf.tarifa_codigo, t.franja) AS nivel,
       SUM(f.kwh)::NUMERIC(18,3)              AS kwh,
       MAX(f.demanda_max_kw)                  AS demanda_max_kw,
       SUM(f.lecturas_n)                      AS lecturas
FROM fact_consumo_hora f
JOIN dim_tiempo  t  USING (tiempo_key)
JOIN dim_cliente c  USING (cliente_key)
JOIN dim_zona    z  USING (zona_key)
JOIN dim_tarifa  tf USING (tarifa_key)
GROUP BY CUBE (z.nombre, c.segmento, tf.tarifa_codigo, t.franja)
WITH DATA;
-- Índice único: permite REFRESH ... CONCURRENTLY (el dashboard no se bloquea)
CREATE UNIQUE INDEX ux_mv_cubo ON mv_cubo_consumo (zona, segmento, tarifa, franja);
CREATE INDEX ix_mv_cubo_nivel ON mv_cubo_consumo (nivel);

-- Función de refresco (SECURITY DEFINER: solo el dueño puede refrescar una vista materializada; así rol_etl puede sin ser dueño)
CREATE OR REPLACE FUNCTION refrescar_cubo() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = dw, pg_catalog AS $$
BEGIN
  REFRESH MATERIALIZED VIEW CONCURRENTLY dw.mv_cubo_consumo;
END $$;

-- ============================================================ ROLLUP en el tiempo (año > mes > día > hora)
CREATE OR REPLACE VIEW v_rollup_tiempo AS
SELECT t.anio, t.mes, t.fecha_cr, t.hora_cr,
       GROUPING(t.anio, t.mes, t.fecha_cr, t.hora_cr) AS nivel,
       SUM(f.kwh)::NUMERIC(18,3) AS kwh,
       MAX(f.demanda_max_kw)     AS demanda_max_kw
FROM fact_consumo_hora f JOIN dim_tiempo t USING (tiempo_key)
GROUP BY ROLLUP (t.anio, t.mes, t.fecha_cr, t.hora_cr);

-- ============================================================ VISTAS (lo que consume Metabase)
-- 1) ¿Cuándo ocurren los picos de demanda?
-- demanda_coincidente_kw = suma de las demandas máximas de los clientes DENTRO de la misma hora (nunca entre horas).
CREATE OR REPLACE VIEW v_pico_demanda AS
WITH h AS (
  SELECT t.fecha_cr, t.hora_cr, t.dia_semana, t.nombre_dia, t.es_fin_semana, t.franja, t.es_hora_punta,
         SUM(f.kwh)::NUMERIC(14,3)            AS kwh,
         SUM(f.demanda_max_kw)::NUMERIC(14,3) AS demanda_coincidente_kw,
         COUNT(*)                             AS clientes
  FROM fact_consumo_hora f JOIN dim_tiempo t USING (tiempo_key)
  GROUP BY t.fecha_cr, t.hora_cr, t.dia_semana, t.nombre_dia, t.es_fin_semana, t.franja, t.es_hora_punta)
SELECT h.*,
       RANK() OVER (PARTITION BY fecha_cr ORDER BY demanda_coincidente_kw DESC) AS rank_hora_en_dia,
       RANK() OVER (ORDER BY demanda_coincidente_kw DESC)                       AS rank_global
FROM h;

-- 2) ¿Qué zonas tienen pérdidas anómalas?  pct_perdida = 100 x (entregado - registrado por clientes) / registrado por clientes.
-- anomala: más de 10 % (las zonas normales rondan 4-6 %). Se mide sobre lo registrado porque es lo que la distribuidora factura.
CREATE OR REPLACE VIEW v_perdidas_zona_dia AS
SELECT z.zona_id, z.nombre AS zona, t.fecha_cr,
       SUM(e.kwh_entregados)::NUMERIC(14,3) AS kwh_entregados,
       SUM(e.kwh_clientes)::NUMERIC(14,3)   AS kwh_clientes,
       SUM(e.kwh_perdida)::NUMERIC(14,3)    AS kwh_perdida,
       ROUND(100 * SUM(e.kwh_perdida) / NULLIF(SUM(e.kwh_clientes), 0), 2) AS pct_perdida,
       (100 * SUM(e.kwh_perdida) / NULLIF(SUM(e.kwh_clientes), 0)) > 10     AS anomala
FROM fact_energia_zona_hora e
JOIN dim_zona z USING (zona_key) JOIN dim_tiempo t USING (tiempo_key)
GROUP BY z.zona_id, z.nombre, t.fecha_cr;

-- 3) ¿Qué clientes tienen consumo atípico? Consumo diario medio de los últimos 14 días frente a la mediana de su segmento.
CREATE OR REPLACE VIEW v_clientes_atipicos AS
WITH fin AS (SELECT MAX(t.fecha_cr) AS f FROM fact_consumo_hora x JOIN dim_tiempo t USING (tiempo_key)),
consumo AS (
  SELECT c.cliente_pseudo, c.segmento, z.nombre AS zona,
         SUM(f.kwh) / NULLIF(COUNT(DISTINCT t.fecha_cr), 0) AS kwh_dia_prom
  FROM fact_consumo_hora f
  JOIN dim_tiempo t USING (tiempo_key) JOIN dim_cliente c USING (cliente_key) JOIN dim_zona z USING (zona_key)
  CROSS JOIN fin
  WHERE t.fecha_cr > fin.f - 14
  GROUP BY c.cliente_pseudo, c.segmento, z.nombre),
med AS (
  SELECT segmento, percentile_cont(0.5) WITHIN GROUP (ORDER BY kwh_dia_prom) AS mediana_segmento
  FROM consumo GROUP BY segmento)
SELECT c.cliente_pseudo, c.segmento, c.zona,
       ROUND(c.kwh_dia_prom::NUMERIC, 3)        AS kwh_dia_prom,
       ROUND(m.mediana_segmento::NUMERIC, 3)    AS mediana_segmento,
       ROUND((c.kwh_dia_prom / NULLIF(m.mediana_segmento, 0))::NUMERIC, 2) AS razon_vs_segmento,
       CASE WHEN c.kwh_dia_prom / NULLIF(m.mediana_segmento, 0) > 2.5 THEN 'sobreconsumo'
            WHEN c.kwh_dia_prom / NULLIF(m.mediana_segmento, 0) < 0.2 THEN 'subregistro' END AS clasificacion
FROM consumo c JOIN med m USING (segmento);

CREATE OR REPLACE VIEW v_averias_zona AS
SELECT z.nombre AS zona, a.tipo, a.causa, t.fecha_cr,
       COUNT(*) AS averias, SUM(a.clientes_afectados) AS clientes_afectados,
       ROUND(AVG(a.duracion_min)::NUMERIC, 1) AS duracion_media_min
FROM fact_averia a JOIN dim_zona z USING (zona_key) JOIN dim_tiempo t USING (tiempo_key)
GROUP BY z.nombre, a.tipo, a.causa, t.fecha_cr;

CREATE OR REPLACE VIEW v_facturacion AS
SELECT z.nombre AS zona, c.segmento, tf.tarifa_codigo AS tarifa, f.periodo, f.estado,
       COUNT(*) AS facturas, SUM(f.kwh_facturados)::NUMERIC(16,2) AS kwh_facturados,
       SUM(f.monto_total_crc)::NUMERIC(18,2) AS monto_total_crc
FROM fact_factura f JOIN dim_zona z USING (zona_key) JOIN dim_cliente c USING (cliente_key) JOIN dim_tarifa tf USING (tarifa_key)
GROUP BY z.nombre, c.segmento, tf.tarifa_codigo, f.periodo, f.estado;
