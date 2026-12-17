"""Carga curated (Parquet) -> DW (PostgreSQL), validación de cuadre y refresco del cubo.

Separado del DAG para poder probarlo solo:
  python dags/dw_lib.py --curated-base datos/lake_prueba/curated --dsn "host=localhost port=5434 dbname=dw user=estudiante password=isw623" todo

Idempotente: las dimensiones se actualizan por clave natural y los hechos con INSERT ... ON CONFLICT DO UPDATE; además se eliminan
del DW las filas que ya no existen en curated. Ejecutar dos veces deja los mismos conteos y las mismas sumas.
Configuración por variables de entorno (las define el servicio `airflow` del compose): DW_DSN, CURATED_GLOB (o CURATED_BASE),
S3_ENDPOINT, S3_KEY, S3_SECRET.
"""
import argparse
import datetime as dt
import os
import sys
import tempfile

UTC_MENOS = 6  # Costa Rica = UTC-6
DIAS = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]


def config():
    glob = os.environ.get("CURATED_GLOB", "")
    base = os.environ.get("CURATED_BASE") or (glob.split("/*")[0] if glob else "s3://datalake/curated")
    return dict(dsn=os.environ.get("DW_DSN", "host=postgres-dw dbname=dw user=estudiante password=isw623"),
                base=base.rstrip("/"), s3_endpoint=os.environ.get("S3_ENDPOINT", "minio:9000"),
                s3_key=os.environ.get("S3_KEY", "lakeadmin"), s3_secret=os.environ.get("S3_SECRET", "lakepass123"))


def duck(cfg):
    """DuckDB con una vista por entidad curated."""
    import duckdb
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    if cfg["base"].startswith("s3://"):
        con.execute("INSTALL httpfs")
        con.execute("LOAD httpfs")
        con.execute(f"SET s3_endpoint='{cfg['s3_endpoint']}'")
        con.execute("SET s3_use_ssl=false")
        con.execute("SET s3_url_style='path'")
        con.execute(f"SET s3_access_key_id='{cfg['s3_key']}'")
        con.execute(f"SET s3_secret_access_key='{cfg['s3_secret']}'")
    nombres = {"l": "lecturas", "m": "medidores", "c": "clientes", "z": "zonas", "t": "tarifas",
               "v": "tarifas_vigentes", "f": "facturas", "a": "averias"}
    for vista, ent in nombres.items():
        ruta = f"{cfg['base']}/{ent}/dt=*/part.parquet"
        try:
            con.execute(f"CREATE VIEW {vista} AS SELECT * FROM read_parquet('{ruta}')")
            con.execute(f"SELECT 1 FROM {vista} LIMIT 1")
        except Exception as e:
            raise RuntimeError(f"No encuentro curated de '{ent}' en {ruta}. ¿Corrió la calidad (calidad/ejecutar_calidad.py)? Detalle: {e}")
    con.execute("""CREATE VIEW cli AS SELECT c.cliente_id, c.cliente_pseudo, c.zona_id, t.codigo AS tarifa_codigo
                   FROM c JOIN t ON t.tarifa_id = c.tarifa_id""")
    return con


def pg(cfg):
    import psycopg2
    return psycopg2.connect(cfg["dsn"])


def stage(con, cur, sql, nombre, columnas):
    """Ejecuta `sql` en DuckDB y lo carga con COPY en una tabla temporal de PostgreSQL. Devuelve las filas copiadas."""
    with tempfile.TemporaryDirectory() as d:
        ruta = os.path.join(d, nombre + ".csv")
        con.execute(f"COPY ({sql}) TO '{ruta}' (FORMAT CSV, HEADER false, NULLSTR '')")
        cur.execute(f"DROP TABLE IF EXISTS {nombre}")
        cur.execute(f"CREATE TEMP TABLE {nombre} ({columnas}) ON COMMIT DROP")
        with open(ruta, encoding="utf-8") as f:
            cur.copy_expert(f"COPY {nombre} FROM STDIN WITH (FORMAT csv, NULL '')", f)
    cur.execute(f"SELECT count(*) FROM {nombre}")
    return cur.fetchone()[0]


def _verifica_esquema(cur):
    cur.execute("SELECT to_regclass('dw.fact_consumo_hora'), to_regclass('dw.mv_cubo_consumo')")
    a, b = cur.fetchone()
    if not a or not b:
        raise RuntimeError("Falta el esquema del DW. Aplica sql/dw/01_ddl.sql y sql/dw/02_cubo.sql (ver sql/dw/README.md).")


# ------------------------------------------------------------------------------------------ dimensiones
def cargar_dimensiones(cfg=None, log=print):
    cfg = cfg or config()
    con, pgc = duck(cfg), pg(cfg)
    try:
        with pgc, pgc.cursor() as cur:
            _verifica_esquema(cur)
            n = stage(con, cur, "SELECT zona_id, nombre, canton FROM z", "stg_zona", "zona_id smallint, nombre text, canton text")
            cur.execute("""INSERT INTO dw.dim_zona (zona_id, nombre, canton) SELECT zona_id, nombre, canton FROM stg_zona
                           ON CONFLICT (zona_id) DO UPDATE SET nombre = EXCLUDED.nombre, canton = EXCLUDED.canton""")
            log(f"  dim_zona: {n} filas")
            n = stage(con, cur, "SELECT cliente_pseudo, segmento, estado FROM c", "stg_cliente", "cliente_pseudo text, segmento text, estado text")
            cur.execute("""INSERT INTO dw.dim_cliente (cliente_pseudo, segmento, estado) SELECT cliente_pseudo, segmento, estado FROM stg_cliente
                           ON CONFLICT (cliente_pseudo) DO UPDATE SET segmento = EXCLUDED.segmento, estado = EXCLUDED.estado""")
            log(f"  dim_cliente: {n} filas")
            n = stage(con, cur, """SELECT v.tarifa_codigo, v.vigente_desde, v.vigente_hasta, t.nombre, t.segmento_objetivo,
                                          v.cargo_fijo_crc, v.precio_kwh_crc FROM v JOIN t ON t.codigo = v.tarifa_codigo""",
                      "stg_tarifa", "codigo text, desde date, hasta date, nombre text, segmento text, cargo numeric, precio numeric")
            cur.execute("""INSERT INTO dw.dim_tarifa (tarifa_codigo, vigente_desde, vigente_hasta, nombre, segmento_objetivo, cargo_fijo_crc, precio_kwh_crc)
                           SELECT codigo, desde, hasta, nombre, segmento, cargo, precio FROM stg_tarifa
                           ON CONFLICT (tarifa_codigo, vigente_desde) DO UPDATE SET vigente_hasta = EXCLUDED.vigente_hasta, nombre = EXCLUDED.nombre,
                             segmento_objetivo = EXCLUDED.segmento_objetivo, cargo_fijo_crc = EXCLUDED.cargo_fijo_crc, precio_kwh_crc = EXCLUDED.precio_kwh_crc""")
            log(f"  dim_tarifa (SCD2, una fila por vigencia): {n} filas")
            # dim_tiempo: todas las horas entre la menor y la mayor fecha de lecturas, facturas y averías
            d0, d1 = con.execute(f"""SELECT min(d), max(d) FROM (SELECT fecha_cr AS d FROM l UNION ALL SELECT fecha_emision FROM f
                        UNION ALL SELECT CAST(reportada_en - INTERVAL {UTC_MENOS} HOUR AS DATE) FROM a)""").fetchone()
            filas = []
            dia = d0
            while dia <= d1:
                for h in range(24):
                    cr = dt.datetime(dia.year, dia.month, dia.day, h)
                    franja = "madrugada" if h < 6 else "manana" if h < 12 else "tarde" if h < 18 else "noche"
                    filas.append((int(cr.strftime("%Y%m%d%H")), cr, cr + dt.timedelta(hours=UTC_MENOS), dia, dia.year, dia.month, dia.day, h,
                                  dia.isoweekday(), DIAS[dia.weekday()], dia.weekday() >= 5, franja, h in (18, 19, 20)))
                dia += dt.timedelta(days=1)
            from psycopg2.extras import execute_values
            execute_values(cur, """INSERT INTO dw.dim_tiempo (tiempo_key, ts_hora_cr, ts_hora_utc, fecha_cr, anio, mes, dia, hora_cr, dia_semana,
                                   nombre_dia, es_fin_semana, franja, es_hora_punta) VALUES %s ON CONFLICT (tiempo_key) DO NOTHING""", filas, page_size=2000)
            log(f"  dim_tiempo: {len(filas)} horas ({d0} a {d1})")
    finally:
        pgc.close()


# ------------------------------------------------------------------------------------------ hechos
VIGENCIA = """JOIN v ON v.tarifa_codigo = {cod} AND {fecha} >= v.vigente_desde AND (v.vigente_hasta IS NULL OR {fecha} <= v.vigente_hasta)"""


def _upsert_y_limpiar(cur, nombre_hecho, columnas_pk, stg_k, columnas, log):
    """INSERT ... ON CONFLICT DO UPDATE y borrado de filas que ya no están en curated."""
    cols = ", ".join(columnas)
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in columnas if c not in columnas_pk)
    cur.execute(f"INSERT INTO dw.{nombre_hecho} ({cols}) SELECT {cols} FROM {stg_k} ON CONFLICT ({', '.join(columnas_pk)}) DO UPDATE SET {sets}")
    cond = " AND ".join(f"k.{c} = f.{c}" for c in columnas_pk)
    cur.execute(f"DELETE FROM dw.{nombre_hecho} f WHERE NOT EXISTS (SELECT 1 FROM {stg_k} k WHERE {cond})")
    borradas = cur.rowcount
    cur.execute(f"SELECT count(*) FROM dw.{nombre_hecho}")
    log(f"  {nombre_hecho}: {cur.fetchone()[0]} filas" + (f" ({borradas} obsoletas eliminadas)" if borradas else ""))


def _resuelve(cur, stg, stg_k, n_esperado, select):
    cur.execute(f"DROP TABLE IF EXISTS {stg_k}")
    cur.execute(f"CREATE TEMP TABLE {stg_k} ON COMMIT DROP AS {select}")
    cur.execute(f"SELECT count(*) FROM {stg_k}")
    n = cur.fetchone()[0]
    if n != n_esperado:
        raise RuntimeError(f"{stg}: {n_esperado - n} filas sin dimensión (clave no encontrada). ¿Se cargaron las dimensiones con los mismos curated?")


def cargar_hechos(cfg=None, log=print):
    cfg = cfg or config()
    con, pgc = duck(cfg), pg(cfg)
    try:
        with pgc, pgc.cursor() as cur:
            _verifica_esquema(cur)
            # ---- consumo: cliente x hora
            n = stage(con, cur, f"""SELECT cli.cliente_pseudo, cli.zona_id, v.tarifa_codigo, v.vigente_desde, l.fecha_cr, l.hora_cr,
                        ROUND(SUM(l.kwh_intervalo), 3),
                        ROUND(MAX(l.demanda_kw) FILTER (WHERE l.dq_marca IS NULL OR l.dq_marca NOT LIKE '%kwh_atipico%'), 3), COUNT(*), COUNT(l.dq_marca)
                        FROM l JOIN m ON m.medidor_id = l.medidor_id AND m.tipo = 'cliente' JOIN cli ON cli.cliente_id = m.cliente_id
                        {VIGENCIA.format(cod='cli.tarifa_codigo', fecha='l.fecha_cr')} GROUP BY ALL""",
                      "stg_consumo", "cliente_pseudo text, zona_id smallint, tarifa_codigo text, vigente_desde date, fecha_cr date, hora_cr smallint, "
                                     "kwh numeric, dem numeric, n int, nm int")
            _resuelve(cur, "stg_consumo", "k_consumo", n, """SELECT t.tiempo_key, c.cliente_key, z.zona_key, tf.tarifa_key, s.kwh, s.dem AS demanda_max_kw,
                s.n AS lecturas_n, s.nm AS lecturas_marcadas_n FROM stg_consumo s
                JOIN dw.dim_tiempo t ON t.ts_hora_cr = s.fecha_cr + s.hora_cr * INTERVAL '1 hour'
                JOIN dw.dim_cliente c ON c.cliente_pseudo = s.cliente_pseudo JOIN dw.dim_zona z ON z.zona_id = s.zona_id
                JOIN dw.dim_tarifa tf ON tf.tarifa_codigo = s.tarifa_codigo AND tf.vigente_desde = s.vigente_desde""")
            cur.execute("CREATE INDEX ON k_consumo (tiempo_key, cliente_key)")
            _upsert_y_limpiar(cur, "fact_consumo_hora", ["tiempo_key", "cliente_key"], "k_consumo",
                              ["tiempo_key", "cliente_key", "zona_key", "tarifa_key", "kwh", "demanda_max_kw", "lecturas_n", "lecturas_marcadas_n"], log)
            # ---- energía por zona y hora (cabecera vs clientes)
            n = stage(con, cur, """SELECT m.zona_id, l.fecha_cr, l.hora_cr,
                        ROUND(SUM(l.kwh_intervalo) FILTER (WHERE m.tipo = 'cabecera'), 3) AS entregados,
                        ROUND(COALESCE(SUM(l.kwh_intervalo) FILTER (WHERE m.tipo = 'cliente'), 0), 3) AS clientes,
                        ROUND(MAX(l.demanda_kw) FILTER (WHERE m.tipo = 'cabecera'), 3) AS dem
                        FROM l JOIN m ON m.medidor_id = l.medidor_id GROUP BY m.zona_id, l.fecha_cr, l.hora_cr
                        HAVING SUM(l.kwh_intervalo) FILTER (WHERE m.tipo = 'cabecera') IS NOT NULL""",
                      "stg_zona_hora", "zona_id smallint, fecha_cr date, hora_cr smallint, entregados numeric, clientes numeric, dem numeric")
            _resuelve(cur, "stg_zona_hora", "k_zona_hora", n, """SELECT t.tiempo_key, z.zona_key, s.entregados AS kwh_entregados, s.clientes AS kwh_clientes,
                s.entregados - s.clientes AS kwh_perdida, s.dem AS demanda_max_cabecera_kw FROM stg_zona_hora s
                JOIN dw.dim_tiempo t ON t.ts_hora_cr = s.fecha_cr + s.hora_cr * INTERVAL '1 hour' JOIN dw.dim_zona z ON z.zona_id = s.zona_id""")
            cur.execute("CREATE INDEX ON k_zona_hora (tiempo_key, zona_key)")
            _upsert_y_limpiar(cur, "fact_energia_zona_hora", ["tiempo_key", "zona_key"], "k_zona_hora",
                              ["tiempo_key", "zona_key", "kwh_entregados", "kwh_clientes", "kwh_perdida", "demanda_max_cabecera_kw"], log)
            # ---- facturas (tarifa vigente al inicio del periodo facturado)
            n = stage(con, cur, f"""SELECT f.factura_id, cli.cliente_pseudo, cli.zona_id, v.tarifa_codigo, v.vigente_desde, f.fecha_emision, f.periodo,
                        f.estado, f.dq_marca, f.kwh_facturados, f.monto_energia_crc, f.cargo_fijo_crc, f.monto_total_crc
                        FROM f JOIN cli ON cli.cliente_id = f.cliente_id
                        {VIGENCIA.format(cod='cli.tarifa_codigo', fecha="CAST(f.periodo || '-01' AS DATE)")}""",
                      "stg_factura", "factura_id bigint, cliente_pseudo text, zona_id smallint, tarifa_codigo text, vigente_desde date, fecha_emision date, "
                                     "periodo char(7), estado text, dq_marca text, kwh numeric, m_en numeric, cargo numeric, total numeric")
            _resuelve(cur, "stg_factura", "k_factura", n, """SELECT s.factura_id, t.tiempo_key, c.cliente_key, z.zona_key, tf.tarifa_key, s.periodo, s.estado,
                s.dq_marca, s.kwh AS kwh_facturados, s.m_en AS monto_energia_crc, s.cargo AS cargo_fijo_crc, s.total AS monto_total_crc FROM stg_factura s
                JOIN dw.dim_tiempo t ON t.ts_hora_cr = s.fecha_emision::timestamp JOIN dw.dim_cliente c ON c.cliente_pseudo = s.cliente_pseudo
                JOIN dw.dim_zona z ON z.zona_id = s.zona_id JOIN dw.dim_tarifa tf ON tf.tarifa_codigo = s.tarifa_codigo AND tf.vigente_desde = s.vigente_desde""")
            _upsert_y_limpiar(cur, "fact_factura", ["factura_id"], "k_factura",
                              ["factura_id", "tiempo_key", "cliente_key", "zona_key", "tarifa_key", "periodo", "estado", "dq_marca", "kwh_facturados",
                               "monto_energia_crc", "cargo_fijo_crc", "monto_total_crc"], log)
            # ---- averías
            n = stage(con, cur, f"""SELECT averia_id, zona_id, date_trunc('hour', reportada_en - INTERVAL {UTC_MENOS} HOUR), tipo, causa, severidad,
                        clientes_afectados, duracion_min FROM a""",
                      "stg_averia", "averia_id text, zona_id smallint, hora_cr timestamp, tipo text, causa text, severidad smallint, clientes int, duracion int")
            _resuelve(cur, "stg_averia", "k_averia", n, """SELECT s.averia_id, t.tiempo_key, z.zona_key, s.tipo, s.causa, s.severidad,
                s.clientes AS clientes_afectados, s.duracion AS duracion_min FROM stg_averia s
                JOIN dw.dim_tiempo t ON t.ts_hora_cr = s.hora_cr JOIN dw.dim_zona z ON z.zona_id = s.zona_id""")
            _upsert_y_limpiar(cur, "fact_averia", ["averia_id"], "k_averia",
                              ["averia_id", "tiempo_key", "zona_key", "tipo", "causa", "severidad", "clientes_afectados", "duracion_min"], log)
    finally:
        pgc.close()


# ------------------------------------------------------------------------------------------ cuadre y cubo
def validar_cuadre(cfg=None, log=print):
    """Compara el DW con curated. Lanza ValueError si algo no cuadra (la tarea del DAG falla)."""
    cfg = cfg or config()
    con, pgc = duck(cfg), pg(cfg)
    controles = []
    try:
        cur = pgc.cursor()
        q = lambda sql: cur.execute(sql) or cur.fetchone()[0]
        d = lambda sql: con.execute(sql).fetchone()[0] or 0
        controles = [
            ("1. SUM(kwh) de fact_consumo_hora = SUM(kwh_intervalo) de lecturas de cliente",
             q("SELECT COALESCE(SUM(kwh),0) FROM dw.fact_consumo_hora"),
             d("SELECT SUM(l.kwh_intervalo) FROM l JOIN m ON m.medidor_id = l.medidor_id WHERE m.tipo = 'cliente'"), 0.001),
            ("2. SUM(lecturas_n) = lecturas de cliente en curated",
             q("SELECT COALESCE(SUM(lecturas_n),0) FROM dw.fact_consumo_hora"),
             d("SELECT COUNT(*) FROM l JOIN m ON m.medidor_id = l.medidor_id WHERE m.tipo = 'cliente'"), 0),
            ("3. SUM(kwh_entregados) = SUM(kwh_intervalo) de lecturas de cabecera",
             q("SELECT COALESCE(SUM(kwh_entregados),0) FROM dw.fact_energia_zona_hora"),
             d("SELECT SUM(l.kwh_intervalo) FROM l JOIN m ON m.medidor_id = l.medidor_id WHERE m.tipo = 'cabecera'"), 0.001),
            ("4. SUM(monto_total_crc) de fact_factura = SUM(monto_total_crc) de curated", q("SELECT COALESCE(SUM(monto_total_crc),0) FROM dw.fact_factura"),
             d("SELECT SUM(monto_total_crc) FROM f"), 0.01),
            ("5. COUNT(fact_averia) = averías en curated", q("SELECT COUNT(*) FROM dw.fact_averia"), d("SELECT COUNT(*) FROM a"), 0),
            ("6. COUNT(fact_factura) = facturas en curated", q("SELECT COUNT(*) FROM dw.fact_factura"), d("SELECT COUNT(*) FROM f"), 0),
        ]
    finally:
        pgc.close()
    fallos = []
    for nombre, dw, cur_, tol in controles:
        ok = abs(float(dw) - float(cur_)) <= tol
        log(f"  [{'OK' if ok else 'FALLA'}] {nombre}: DW={dw} curated={cur_}")
        if not ok:
            fallos.append(nombre)
    if fallos:
        raise ValueError("Descuadre entre DW y curated en: " + "; ".join(fallos))
    return True


def refrescar_cubo(cfg=None, log=print):
    cfg = cfg or config()
    pgc = pg(cfg)
    try:
        with pgc, pgc.cursor() as cur:
            _verifica_esquema(cur)
            cur.execute("SELECT dw.refrescar_cubo()")
            cur.execute("SELECT count(*), max(kwh) FILTER (WHERE nivel = 15) FROM dw.mv_cubo_consumo")
            n, total = cur.fetchone()
            log(f"  mv_cubo_consumo refrescada: {n} filas; total general = {total} kWh")
    finally:
        pgc.close()


PASOS = {"dimensiones": cargar_dimensiones, "hechos": cargar_hechos, "cuadre": validar_cuadre, "cubo": refrescar_cubo}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paso", choices=list(PASOS) + ["todo"])
    ap.add_argument("--curated-base", help="p. ej. s3://datalake/curated o datos/lake_prueba/curated")
    ap.add_argument("--dsn", help="cadena libpq del DW")
    a = ap.parse_args()
    cfg = config()
    if a.curated_base:
        cfg["base"] = a.curated_base.rstrip("/")
    if a.dsn:
        cfg["dsn"] = a.dsn
    for nombre in (list(PASOS) if a.paso == "todo" else [a.paso]):
        print(f"== {nombre}")
        PASOS[nombre](cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
