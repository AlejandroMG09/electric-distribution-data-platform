-- Vistas para el dashboard de Metabase: todas llevan zona y fecha, así los filtros del dashboard aplican a cada tarjeta.
-- Aplicar DESPUÉS de 01, 02 y 03 (usa los roles de 03). Idempotente:
--   docker compose exec -T postgres-dw psql -v ON_ERROR_STOP=1 -U estudiante -d dw < sql/dw/04_vistas_bi.sql
SET search_path = dw;

-- Consumo por zona, segmento y hora (para picos de demanda y consumo por franja).
-- demanda_coincidente_kw suma las demandas máximas de los clientes dentro de la MISMA hora; no se debe sumar entre horas.
CREATE OR REPLACE VIEW v_consumo_zona_hora AS
SELECT z.nombre AS zona, c.segmento, t.fecha_cr, t.hora_cr, t.franja, t.nombre_dia, t.es_fin_semana,
       SUM(f.kwh)::NUMERIC(14,3)            AS kwh,
       SUM(f.demanda_max_kw)::NUMERIC(14,3) AS demanda_coincidente_kw,
       COUNT(*)                             AS clientes
FROM fact_consumo_hora f
JOIN dim_tiempo t USING (tiempo_key) JOIN dim_cliente c USING (cliente_key) JOIN dim_zona z USING (zona_key)
GROUP BY z.nombre, c.segmento, t.fecha_cr, t.hora_cr, t.franja, t.nombre_dia, t.es_fin_semana;

-- Consumo diario por cliente (seudónimo): permite detectar atípicos en cualquier ventana de fechas.
CREATE OR REPLACE VIEW v_consumo_cliente_dia AS
SELECT c.cliente_pseudo, c.segmento, z.nombre AS zona, t.fecha_cr, SUM(f.kwh)::NUMERIC(12,3) AS kwh
FROM fact_consumo_hora f
JOIN dim_tiempo t USING (tiempo_key) JOIN dim_cliente c USING (cliente_key) JOIN dim_zona z USING (zona_key)
GROUP BY c.cliente_pseudo, c.segmento, z.nombre, t.fecha_cr;

-- Monto facturado por zona, tarifa y fecha de emisión (con fecha, para que los filtros Desde/Hasta apliquen).
CREATE OR REPLACE VIEW v_facturacion_dia AS
SELECT z.nombre AS zona, tf.tarifa_codigo AS tarifa, t.fecha_cr,
       COUNT(*) AS facturas, SUM(f.monto_total_crc)::NUMERIC(18,2) AS monto_total_crc
FROM fact_factura f
JOIN dim_tiempo t USING (tiempo_key) JOIN dim_zona z USING (zona_key) JOIN dim_tarifa tf USING (tarifa_key)
GROUP BY z.nombre, tf.tarifa_codigo, t.fecha_cr;

DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_analista') THEN
    GRANT SELECT ON v_consumo_zona_hora, v_consumo_cliente_dia, v_facturacion_dia TO rol_analista;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_auditor') THEN
    GRANT SELECT ON v_consumo_zona_hora, v_consumo_cliente_dia, v_facturacion_dia TO rol_auditor;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_admin_dw') THEN
    ALTER VIEW v_consumo_zona_hora OWNER TO rol_admin_dw;
    ALTER VIEW v_consumo_cliente_dia OWNER TO rol_admin_dw;
    ALTER VIEW v_facturacion_dia OWNER TO rol_admin_dw;
  END IF;
END $$;
