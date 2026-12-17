-- Data warehouse (PostgreSQL, base `dw`, esquema `dw`): estrella con 4 hechos y 4 dimensiones.
-- Contrato: docs/contrato_dw_y_cubo.md. Idempotente (IF NOT EXISTS). Aplicar:
--   docker compose exec -T postgres-dw psql -U estudiante -d dw < sql/dw/01_ddl.sql
CREATE SCHEMA IF NOT EXISTS dw;
SET search_path = dw;

-- ============================================================ DIMENSIONES
-- Grano: HORA de Costa Rica (UTC-6). tiempo_key = AAAAMMDDHH de la hora local.
CREATE TABLE IF NOT EXISTS dim_tiempo (
  tiempo_key    INT PRIMARY KEY,
  ts_hora_cr    TIMESTAMP NOT NULL UNIQUE,
  ts_hora_utc   TIMESTAMP NOT NULL,
  fecha_cr      DATE      NOT NULL,
  anio          SMALLINT  NOT NULL,
  mes           SMALLINT  NOT NULL,
  dia           SMALLINT  NOT NULL,
  hora_cr       SMALLINT  NOT NULL CHECK (hora_cr BETWEEN 0 AND 23),
  dia_semana    SMALLINT  NOT NULL CHECK (dia_semana BETWEEN 1 AND 7),   -- ISO: 1 = lunes
  nombre_dia    VARCHAR(10) NOT NULL,
  es_fin_semana BOOLEAN   NOT NULL,
  franja        VARCHAR(10) NOT NULL,                                     -- madrugada 0-5, manana 6-11, tarde 12-17, noche 18-23
  es_hora_punta BOOLEAN   NOT NULL                                        -- 18, 19 y 20 h
);

CREATE TABLE IF NOT EXISTS dim_zona (
  zona_key  SERIAL PRIMARY KEY,
  zona_id   SMALLINT NOT NULL UNIQUE,
  nombre    VARCHAR(40) NOT NULL,
  canton    VARCHAR(30) NOT NULL
);

-- Sin datos personales: la clave natural es el seudónimo (sha256(numero_servicio || sal)[:16]).
CREATE TABLE IF NOT EXISTS dim_cliente (
  cliente_key    SERIAL PRIMARY KEY,
  cliente_pseudo VARCHAR(16) NOT NULL UNIQUE,
  segmento       VARCHAR(15) NOT NULL,
  estado         VARCHAR(12) NOT NULL
);

-- SCD tipo 2: una fila por vigencia de tarifa (el precio cambia con el tiempo y los hechos apuntan a la vigencia correcta).
CREATE TABLE IF NOT EXISTS dim_tarifa (
  tarifa_key        SERIAL PRIMARY KEY,
  tarifa_codigo     VARCHAR(10) NOT NULL,
  vigente_desde     DATE NOT NULL,
  vigente_hasta     DATE,                                  -- NULL = vigente
  nombre            VARCHAR(60) NOT NULL,
  segmento_objetivo VARCHAR(15) NOT NULL,
  cargo_fijo_crc    NUMERIC(10,2) NOT NULL,
  precio_kwh_crc    NUMERIC(10,4) NOT NULL,
  es_vigente        BOOLEAN GENERATED ALWAYS AS (vigente_hasta IS NULL) STORED,
  UNIQUE (tarifa_codigo, vigente_desde)
);

-- ============================================================ HECHOS
-- Consumo: cliente x hora. kwh es ADITIVA; demanda_max_kw NO (se agrega con MAX, y solo se suma entre clientes de la MISMA hora).
CREATE TABLE IF NOT EXISTS fact_consumo_hora (
  tiempo_key          INT NOT NULL REFERENCES dim_tiempo,
  cliente_key         INT NOT NULL REFERENCES dim_cliente,
  zona_key            INT NOT NULL REFERENCES dim_zona,
  tarifa_key          INT NOT NULL REFERENCES dim_tarifa,
  kwh                 NUMERIC(14,3) NOT NULL,
  demanda_max_kw      NUMERIC(10,3),
  lecturas_n          INT NOT NULL,
  lecturas_marcadas_n INT NOT NULL DEFAULT 0,
  PRIMARY KEY (tiempo_key, cliente_key)
);
CREATE INDEX IF NOT EXISTS ix_fch_zona    ON fact_consumo_hora (zona_key, tiempo_key);
CREATE INDEX IF NOT EXISTS ix_fch_cliente ON fact_consumo_hora (cliente_key);
CREATE INDEX IF NOT EXISTS ix_fch_tarifa  ON fact_consumo_hora (tarifa_key);

-- Energía por zona y hora: lo entregado por el medidor de cabecera frente a lo registrado por los clientes (de ahí sale la pérdida).
CREATE TABLE IF NOT EXISTS fact_energia_zona_hora (
  tiempo_key               INT NOT NULL REFERENCES dim_tiempo,
  zona_key                 INT NOT NULL REFERENCES dim_zona,
  kwh_entregados           NUMERIC(14,3) NOT NULL,
  kwh_clientes             NUMERIC(14,3) NOT NULL,
  kwh_perdida              NUMERIC(14,3) NOT NULL,         -- entregados - clientes
  demanda_max_cabecera_kw  NUMERIC(10,3),
  PRIMARY KEY (tiempo_key, zona_key)
);

-- Factura: grano diario -> tiempo_key apunta a la hora 00 del día de emisión.
CREATE TABLE IF NOT EXISTS fact_factura (
  factura_id         BIGINT PRIMARY KEY,
  tiempo_key         INT NOT NULL REFERENCES dim_tiempo,
  cliente_key        INT NOT NULL REFERENCES dim_cliente,
  zona_key           INT NOT NULL REFERENCES dim_zona,
  tarifa_key         INT NOT NULL REFERENCES dim_tarifa,
  periodo            CHAR(7) NOT NULL,
  estado             VARCHAR(10) NOT NULL,
  dq_marca           VARCHAR(40),
  kwh_facturados     NUMERIC(10,2) NOT NULL,
  monto_energia_crc  NUMERIC(12,2) NOT NULL,
  cargo_fijo_crc     NUMERIC(10,2) NOT NULL,
  monto_total_crc    NUMERIC(12,2) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ff_cliente ON fact_factura (cliente_key);
CREATE INDEX IF NOT EXISTS ix_ff_zona    ON fact_factura (zona_key, periodo);

-- Avería: tiempo_key = hora (CR) en que se reportó. duracion_min es NULL mientras siga abierta.
CREATE TABLE IF NOT EXISTS fact_averia (
  averia_id          VARCHAR(20) PRIMARY KEY,
  tiempo_key         INT NOT NULL REFERENCES dim_tiempo,
  zona_key           INT NOT NULL REFERENCES dim_zona,
  tipo               VARCHAR(30),
  causa              VARCHAR(30),
  severidad          SMALLINT,
  averias            SMALLINT NOT NULL DEFAULT 1,
  clientes_afectados INT,
  duracion_min       INT
);
CREATE INDEX IF NOT EXISTS ix_fa_zona ON fact_averia (zona_key, tiempo_key);
