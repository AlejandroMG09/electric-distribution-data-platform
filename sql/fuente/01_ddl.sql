-- Fuente operativa (PostgreSQL, base `fuente`). Contrato: docs/contratos.md §3.
-- Idempotente: CREATE ... IF NOT EXISTS. La carga (cargar_fuentes.py) hace TRUNCATE + COPY.
-- Sin CHECK sobre segmento/estado: la fuente es "sucia" a propósito (regla RC-05).

CREATE TABLE IF NOT EXISTS zonas (
  zona_id            SMALLINT    PRIMARY KEY,
  nombre             VARCHAR(40) NOT NULL UNIQUE,
  canton             VARCHAR(30) NOT NULL DEFAULT 'San Carlos',
  fecha_modificacion TIMESTAMP   NOT NULL
);

CREATE TABLE IF NOT EXISTS tarifas (
  tarifa_id          SMALLINT    PRIMARY KEY,
  codigo             VARCHAR(10) NOT NULL UNIQUE,      -- T-RE, T-CO, T-IN
  nombre             VARCHAR(60) NOT NULL,
  segmento_objetivo  VARCHAR(15) NOT NULL,
  fecha_modificacion TIMESTAMP   NOT NULL
);

CREATE TABLE IF NOT EXISTS clientes (
  cliente_id         INT          PRIMARY KEY,
  numero_servicio    CHAR(10)     NOT NULL UNIQUE,     -- PII
  nombre             VARCHAR(80),                      -- PII
  direccion          VARCHAR(150),                     -- PII
  zona_id            SMALLINT     NOT NULL REFERENCES zonas,
  segmento           VARCHAR(20),                      -- puede venir sucio
  tarifa_id          SMALLINT     NOT NULL REFERENCES tarifas,
  estado             VARCHAR(12)  NOT NULL DEFAULT 'activo',   -- activo | suspendido
  fecha_alta         DATE         NOT NULL,
  fecha_modificacion TIMESTAMP    NOT NULL
);

CREATE TABLE IF NOT EXISTS medidores (
  medidor_id         INT          PRIMARY KEY,
  serie              VARCHAR(20)  NOT NULL UNIQUE,     -- 'SM-' + 7 dígitos
  tipo               VARCHAR(10)  NOT NULL,            -- cliente | cabecera
  cliente_id         INT          REFERENCES clientes, -- NULL en cabecera
  zona_id            SMALLINT     NOT NULL REFERENCES zonas,
  fecha_instalacion  DATE         NOT NULL,
  activo             BOOLEAN      NOT NULL DEFAULT TRUE,
  fecha_modificacion TIMESTAMP    NOT NULL
);

CREATE TABLE IF NOT EXISTS facturas (
  factura_id         BIGINT        PRIMARY KEY,
  cliente_id         INT           NOT NULL REFERENCES clientes,
  periodo            CHAR(7)       NOT NULL,           -- 'AAAA-MM'
  fecha_emision      DATE          NOT NULL,
  fecha_vencimiento  DATE          NOT NULL,
  kwh_facturados     NUMERIC(10,2) NOT NULL,
  monto_energia_crc  NUMERIC(12,2) NOT NULL,
  cargo_fijo_crc     NUMERIC(10,2) NOT NULL,
  monto_total_crc    NUMERIC(12,2) NOT NULL,
  estado             VARCHAR(10)   NOT NULL,           -- pagada | pendiente | vencida
  fecha_modificacion TIMESTAMP     NOT NULL,
  UNIQUE (cliente_id, periodo)
);

-- Clave de la extracción incremental de NiFi (QueryDatabaseTableRecord, Maximum-value Column)
CREATE INDEX IF NOT EXISTS ix_zonas_modif      ON zonas      (fecha_modificacion);
CREATE INDEX IF NOT EXISTS ix_tarifas_modif    ON tarifas    (fecha_modificacion);
CREATE INDEX IF NOT EXISTS ix_clientes_modif   ON clientes   (fecha_modificacion);
CREATE INDEX IF NOT EXISTS ix_medidores_modif  ON medidores  (fecha_modificacion);
CREATE INDEX IF NOT EXISTS ix_facturas_modif   ON facturas   (fecha_modificacion);
