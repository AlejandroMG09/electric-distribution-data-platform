-- Seguridad de la fuente PostgreSQL (base `fuente`): el personal de soporte ve clientes ENMASCARADOS, nunca los datos personales.
--   docker compose exec -T postgres-fuente psql -U estudiante -d fuente < sql/fuente/02_seguridad_fuente.sql
-- Datos personales del caso (Ley N.º 8968): nombre, dirección y número de servicio. Idempotente.

CREATE OR REPLACE VIEW v_clientes_enmascarado AS
SELECT c.cliente_id,
       regexp_replace(c.nombre, '([^ ])[^ ]*', '\1***', 'g')   AS nombre,            -- iniciales: "M*** A***"
       z.nombre || ', ' || z.canton                            AS direccion,         -- solo zona y cantón
       repeat('*', 7) || right(trim(c.numero_servicio), 3)     AS numero_servicio,   -- ******* + últimos 3 dígitos
       c.zona_id, c.segmento, c.tarifa_id, c.estado, c.fecha_alta, c.fecha_modificacion
FROM clientes c JOIN zonas z USING (zona_id);

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rol_soporte') THEN CREATE ROLE rol_soporte NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'u_soporte') THEN CREATE ROLE u_soporte LOGIN PASSWORD 'soporte_isw623';
  ELSE ALTER ROLE u_soporte LOGIN PASSWORD 'soporte_isw623'; END IF;
END $$;
GRANT rol_soporte TO u_soporte;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON clientes FROM rol_soporte;     -- sin acceso directo a la tabla con datos personales
DO $$ BEGIN
  EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO rol_soporte', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO rol_soporte;
GRANT SELECT ON v_clientes_enmascarado, zonas, tarifas, medidores, facturas TO rol_soporte;
