-- Seguridad del DW: roles de mínimo privilegio. Contrato: docs/contrato_seguridad_y_retencion.md. Idempotente.
-- Aplicar DESPUÉS de 01_ddl.sql y 02_cubo.sql (02 recrea el cubo y borra sus permisos):
--   docker compose exec -T postgres-dw psql -U estudiante -d dw < sql/dw/03_seguridad.sql
-- Contraseñas de DESARROLLO (datos sintéticos); en producción irían en un gestor de secretos.

DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['rol_admin_dw', 'rol_etl', 'rol_analista', 'rol_bi', 'rol_auditor'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN EXECUTE format('CREATE ROLE %I NOLOGIN', r); END IF;
  END LOOP;
  -- usuario -> (rol, contraseña de desarrollo)
  FOR r IN SELECT unnest(ARRAY['u_etl:rol_etl:etl_isw623', 'u_analista:rol_analista:analista_isw623',
                              'u_bi:rol_bi:bi_isw623', 'u_auditor:rol_auditor:auditor_isw623']) LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = split_part(r, ':', 1)) THEN
      EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', split_part(r, ':', 1), split_part(r, ':', 3));
    ELSE
      EXECUTE format('ALTER ROLE %I LOGIN PASSWORD %L', split_part(r, ':', 1), split_part(r, ':', 3));
    END IF;
    EXECUTE format('GRANT %I TO %I', split_part(r, ':', 2), split_part(r, ':', 1));
  END LOOP;
END $$;
GRANT rol_analista TO rol_bi;                 -- Metabase (u_bi) hereda lo del analista y nada más
GRANT rol_admin_dw TO CURRENT_USER;           -- para poder transferirle la propiedad de los objetos

-- El administrador del DW es el dueño de todos los objetos (el ETL NO es dueño: no puede borrar ni alterar la estructura)
ALTER SCHEMA dw OWNER TO rol_admin_dw;
DO $$
DECLARE o record;
BEGIN
  FOR o IN SELECT c.relname, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'dw' AND c.relkind IN ('r', 'p', 'v', 'm') LOOP
    EXECUTE format('ALTER %s dw.%I OWNER TO rol_admin_dw',
                   CASE o.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' ELSE 'TABLE' END, o.relname);
  END LOOP;
  FOR o IN SELECT p.oid::regprocedure AS firma FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'dw' LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO rol_admin_dw', o.firma);
  END LOOP;
END $$;

-- Nadie obtiene nada por defecto (PUBLIC)
REVOKE ALL ON SCHEMA dw FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA dw FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA dw FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA dw FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
DO $$ BEGIN
  EXECUTE format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO rol_admin_dw, rol_etl, rol_analista, rol_bi, rol_auditor', current_database());
END $$;

GRANT USAGE, CREATE ON SCHEMA dw TO rol_admin_dw;
GRANT USAGE ON SCHEMA dw TO rol_etl, rol_analista, rol_bi, rol_auditor;

-- rol_etl: solo carga datos en dimensiones y hechos (y puede pedir el refresco del cubo)
GRANT SELECT, INSERT, UPDATE, DELETE ON dw.dim_tiempo, dw.dim_zona, dw.dim_cliente, dw.dim_tarifa,
      dw.fact_consumo_hora, dw.fact_energia_zona_hora, dw.fact_factura, dw.fact_averia TO rol_etl;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA dw TO rol_etl;
GRANT EXECUTE ON FUNCTION dw.refrescar_cubo() TO rol_etl;
GRANT SELECT ON dw.mv_cubo_consumo TO rol_etl;   -- solo para informar el resultado del refresco

-- rol_analista (y rol_bi): SOLO lo que se publica para análisis -- vistas y cubo --, nunca las tablas de hechos
GRANT SELECT ON dw.v_pico_demanda, dw.v_perdidas_zona_dia, dw.v_clientes_atipicos, dw.v_averias_zona,
      dw.v_facturacion, dw.v_rollup_tiempo, dw.mv_cubo_consumo TO rol_analista;

-- rol_auditor: lectura de todo el esquema, nada de escritura
GRANT SELECT ON ALL TABLES IN SCHEMA dw TO rol_auditor;
ALTER DEFAULT PRIVILEGES FOR ROLE rol_admin_dw IN SCHEMA dw GRANT SELECT ON TABLES TO rol_auditor;
