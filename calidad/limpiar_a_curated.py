#!/usr/bin/env python3
"""Calidad: raw -> curated (Parquet) / rejected, con DuckDB. Una entidad por ejecución.

Reglas (docs/contrato_lake_y_calidad.md §3): RC-01..RC-09 (+ RC-00 clave nula). Acción: R rechaza (va a rejected
con motivo), C corrige, M marca (se conserva con dq_marca). Idempotente: lee TODO el raw de la entidad y reescribe
curated/rejected completos con nombres fijos (part.parquet / rechazados.parquet).

Lee con tipos tolerantes (NiFi puede variar el formato): fechas como texto ISO
o epoch en milisegundos, {"$date": ...} de Mongo, números como texto, columnas ausentes.
Rutas locales o s3:// (con --s3-endpoint).

Ejemplo (desde el servicio tools):
  python calidad/limpiar_a_curated.py --raw 's3://datalake/raw/postgres_clientes/*/*.json' \\
      --curated s3://datalake/curated/clientes --rejected s3://datalake/rejected/postgres_clientes \\
      --s3-endpoint minio:9000
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path

PSEUDO_SALT = os.environ.get("PSEUDO_SALT", "isw623-g10-salt")
# Datos personales: no se copian a rejected (solo viven en la fuente y en raw)
PII = {"clientes": {"nombre", "direccion", "numero_servicio"}}
UTC_MENOS = 6  # Costa Rica = UTC-6, sin horario de verano

REGLAS = {
    "RC-00": ("R", "clave nula o ausente"),
    "RC-01": ("R", "lecturas: kwh nulo/negativo o ts inválido"),
    "RC-02": ("R", "lecturas: duplicado por (medidor_id, ts)"),
    "RC-03": ("R", "lecturas: medidor inexistente"),
    "RC-04": ("M", "lecturas: voltaje fuera de [108,132] o kwh > 15 (medidor de cliente)"),
    "RC-05": ("C", "clientes: segmento normalizado (R si no se reconoce)"),
    "RC-06": ("R", "facturas: kwh < 0 o vencimiento < emisión"),
    "RC-07": ("M", "facturas: monto_total != energía + cargo fijo"),
    "RC-08": ("R", "averías: restablecida < reportada o zona nula/inexistente"),
    "RC-09": ("R", "clima: temp_max fuera de [5,45] o duplicado (fecha, zona)"),
}

# entidad -> (carpeta raw, formato, extensiones, referencias necesarias de curated)
ENTIDADES = {
    "zonas": ("postgres_zonas", "json", ["json", "jsonl"], []),
    "tarifas": ("postgres_tarifas", "json", ["json", "jsonl"], []),
    "clientes": ("postgres_clientes", "json", ["json", "jsonl"], []),
    "medidores": ("postgres_medidores", "json", ["json", "jsonl"], []),
    "facturas": ("postgres_facturas", "json", ["json", "jsonl"], []),
    "averias": ("mongo_averias", "json", ["json", "jsonl"], ["zonas"]),
    "clima": ("csv_clima", "csv", ["csv"], []),
    "tarifas_vigentes": ("csv_tarifas", "csv", ["csv"], []),
    "lecturas": ("kafka_lecturas", "json", ["jsonl", "json"], ["medidores"]),
}
ORDEN = ["zonas", "tarifas", "clientes", "medidores", "tarifas_vigentes", "clima", "averias", "facturas", "lecturas"]


# ------------------------------------------------------------------------------------------------ almacenamiento
class Almacen:
    """Operaciones que DuckDB no hace: borrar prefijos y escribir texto (local o S3 vía boto3)."""

    def __init__(self, endpoint=None):
        self.endpoint = endpoint
        self._cli = None

    @staticmethod
    def es_s3(uri):
        return uri.startswith("s3://")

    def _s3(self):
        if self._cli is None:
            import boto3
            self._cli = boto3.client("s3", endpoint_url=f"http://{self.endpoint}",
                                     aws_access_key_id=os.environ.get("S3_KEY", "lakeadmin"),
                                     aws_secret_access_key=os.environ.get("S3_SECRET", "lakepass123"),
                                     region_name="us-east-1")
        return self._cli

    def borrar(self, uri):
        if not self.es_s3(uri):
            shutil.rmtree(uri, ignore_errors=True)
            return
        bucket, _, pref = uri[5:].partition("/")
        pref = pref.rstrip("/") + "/"
        cli, token = self._s3(), None
        while True:
            kw = dict(Bucket=bucket, Prefix=pref, **({"ContinuationToken": token} if token else {}))
            r = cli.list_objects_v2(**kw)
            objs = [{"Key": o["Key"]} for o in r.get("Contents", [])]
            if objs:
                cli.delete_objects(Bucket=bucket, Delete={"Objects": objs})
            if not r.get("IsTruncated"):
                break
            token = r["NextContinuationToken"]

    def preparar_dir(self, uri):
        if not self.es_s3(uri):
            Path(uri).mkdir(parents=True, exist_ok=True)

    def escribir_texto(self, uri, texto):
        if self.es_s3(uri):
            bucket, _, key = uri[5:].partition("/")
            self._s3().put_object(Bucket=bucket, Key=key, Body=texto.encode("utf-8"))
        else:
            Path(uri).parent.mkdir(parents=True, exist_ok=True)
            Path(uri).write_text(texto, encoding="utf-8")


def conectar(s3_endpoint=None, memoria="1GB"):
    import duckdb
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute(f"SET memory_limit='{memoria}'")
    if s3_endpoint:
        con.execute("INSTALL httpfs")
        con.execute("LOAD httpfs")
        con.execute(f"SET s3_endpoint='{s3_endpoint}'")
        con.execute("SET s3_use_ssl=false")
        con.execute("SET s3_url_style='path'")
        con.execute(f"SET s3_access_key_id='{os.environ.get('S3_KEY', 'lakeadmin')}'")
        con.execute(f"SET s3_secret_access_key='{os.environ.get('S3_SECRET', 'lakepass123')}'")
    return con


# ------------------------------------------------------------------------------------------------ lectura tolerante
def q(col):
    return '"' + col.replace('"', '""') + '"'


class Tipos:
    """Genera expresiones SQL según el tipo que DuckDB detectó en cada columna del raw."""

    def __init__(self, descr):
        self.t = {c: t.upper() for c, t in descr.items()}

    def tipo(self, col):
        return self.t.get(col, "NULL")

    def _base(self, col):
        """(expresión, tipo) resolviendo el envoltorio {"$date": x} de Mongo."""
        t = self.tipo(col)
        if t.startswith("STRUCT") and '"$DATE"' in t:
            inner = t.split('"$DATE"', 1)[1].strip().rstrip(")").strip()
            return f"{q(col)}.{q('$date')}", inner
        return q(col), t

    def s(self, col, trim=False):
        x, t = self._base(col)
        if t == "NULL" or t.startswith(("STRUCT", "MAP")) or t.endswith("]"):
            return "CAST(NULL AS VARCHAR)"
        e = f"TRY_CAST({x} AS VARCHAR)"
        return f"trim({e})" if trim else e

    def n(self, col, destino="DOUBLE"):
        x, t = self._base(col)
        if t == "NULL" or t.startswith(("STRUCT", "MAP")) or t.endswith("]"):
            return f"CAST(NULL AS {destino})"
        return f"TRY_CAST({x} AS {destino})"

    def b(self, col):
        x, t = self._base(col)
        if t == "NULL" or t.startswith(("STRUCT", "MAP")):
            return "CAST(NULL AS BOOLEAN)"
        return f"TRY_CAST({x} AS BOOLEAN)"

    def ts(self, col):
        """-> TIMESTAMP en UTC (sin zona)."""
        x, t = self._base(col)
        if t == "NULL" or t.startswith(("STRUCT", "MAP")):
            return "CAST(NULL AS TIMESTAMP)"
        if "TIME ZONE" in t or t == "DATE":
            return f"CAST({x} AS TIMESTAMP)"
        if t.startswith("TIMESTAMP"):
            return x
        if t in ("VARCHAR", "TEXT"):
            return (f"CASE WHEN regexp_full_match({x}, '^-?[0-9]{{10,13}}$') THEN "
                    f"CAST(epoch_ms(CASE WHEN length({x}) <= 10 THEN CAST({x} AS BIGINT) * 1000 ELSE CAST({x} AS BIGINT) END) AS TIMESTAMP) "
                    f"ELSE CAST(TRY_CAST({x} AS TIMESTAMPTZ) AS TIMESTAMP) END")
        return (f"CASE WHEN {x} IS NULL THEN NULL WHEN abs({x}) > 100000000000 THEN CAST(epoch_ms(CAST({x} AS BIGINT)) AS TIMESTAMP) "
                f"ELSE CAST(epoch_ms(CAST({x} AS BIGINT) * 1000) AS TIMESTAMP) END")

    def d(self, col):
        """-> DATE."""
        x, t = self._base(col)
        if t == "NULL" or t.startswith(("STRUCT", "MAP")):
            return "CAST(NULL AS DATE)"
        if t == "DATE":
            return x
        if "TIME ZONE" in t:
            return f"CAST(CAST({x} AS TIMESTAMP) AS DATE)"
        if t.startswith("TIMESTAMP"):
            return f"CAST({x} AS DATE)"
        if t in ("VARCHAR", "TEXT"):
            return (f"CASE WHEN regexp_full_match({x}, '^-?[0-9]{{10,13}}$') THEN CAST(epoch_ms(CAST({x} AS BIGINT)) AS DATE) "
                    f"ELSE TRY_CAST({x} AS DATE) END")
        return f"CASE WHEN {x} IS NULL THEN NULL ELSE CAST(epoch_ms(CAST({x} AS BIGINT)) AS DATE) END"


def archivos_raw(con, raw, exts):
    """Expande el patrón --raw a la lista de archivos existentes (acepta .json y .jsonl en la misma carpeta)."""
    pats = [raw]
    m = re.search(r"\.(json|jsonl|csv)$", raw)
    if m:
        pats = [raw[:m.start()] + "." + e for e in exts]
    vistos, res = set(), []
    for p in pats:
        try:
            for (f,) in con.execute("SELECT file FROM glob(?) ORDER BY file", [p]).fetchall():
                if f not in vistos:
                    vistos.add(f)
                    res.append(f)
        except Exception:
            continue
    return res


def cargar_raw(con, archivos, formato):
    lista = "[" + ", ".join("'" + a.replace("'", "''") + "'" for a in archivos) + "]"
    if formato == "csv":
        fuente = f"read_csv({lista}, header=true, filename=true, union_by_name=true, all_varchar=true)"
    else:
        fuente = f"read_json({lista}, format='auto', filename=true, union_by_name=true, sample_size=-1)"
    con.execute("DROP TABLE IF EXISTS raw")
    con.execute(f"CREATE TEMP TABLE raw AS SELECT row_number() OVER () AS _rid, * FROM {fuente}")
    cols = [(r[0], r[1]) for r in con.execute("DESCRIBE raw").fetchall() if r[0] not in ("_rid", "filename")]
    return dict(cols)


def tipar(con, tp, corte, spec):
    """Crea la tabla `t` con columnas tipadas + _rid, _archivo, _dt. spec = [(alias, SQL)]."""
    campos = ", ".join(f"{sql} AS {alias}" for alias, sql in spec)
    con.execute("DROP TABLE IF EXISTS t")
    con.execute(f"""CREATE TEMP TABLE t AS SELECT _rid, filename AS _archivo,
        COALESCE(NULLIF(regexp_extract(filename, 'dt=([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})', 1), ''), '{corte}') AS _dt,
        {campos} FROM raw""")


def uno(con, sql, *params):
    return con.execute(sql, list(params)).fetchone()[0]


def json_registro(cols_raw):
    pares = ", ".join(f"'{c}', {q(c)}" for c in cols_raw)
    return f"CAST(json_object({pares}) AS VARCHAR)"


def ultimas_versiones(con, clave, extra=""):
    """Deja en `v` la última versión por clave (mayor fecha_modificacion, luego archivo más reciente)."""
    con.execute("DROP TABLE IF EXISTS v")
    con.execute(f"""CREATE TEMP TABLE v AS SELECT * FROM (
        SELECT t.*, row_number() OVER (PARTITION BY {clave}
            ORDER BY fecha_modificacion DESC NULLS LAST, _archivo DESC) AS _rn FROM t WHERE {clave} IS NOT NULL {extra}) WHERE _rn = 1""")
    return uno(con, f"SELECT count(*) FROM t WHERE {clave} IS NOT NULL {extra}") - uno(con, "SELECT count(*) FROM v")


# ------------------------------------------------------------------------------------------------ entidades
def seg_norm(col):
    s = f"lower(strip_accents(trim({col})))"
    s = f"regexp_replace({s}, '\\.$', '')"
    return (f"CASE WHEN {s} IN ('residencial','resid','residential') THEN 'residencial' "
            f"WHEN {s} IN ('comercial','com','commercial') THEN 'comercial' "
            f"WHEN {s} IN ('industrial','ind') THEN 'industrial' END")


def proc_catalogo(con, ent, tp, ctx, spec, clave, columnas_out, rechazos=(), post=None):
    """Catálogos de Postgres: última versión por clave + reglas de rechazo. spec = [(alias, SQL)]"""
    spec = spec + [("fecha_modificacion", tp.ts("fecha_modificacion"))]
    tipar(con, tp, ctx["corte"], spec)
    # RC-00: clave nula
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute(f"CREATE TEMP TABLE rej_ids AS SELECT _rid, _dt, 'RC-00' AS regla_id, 'clave_nula' AS motivo FROM t WHERE {clave} IS NULL")
    versiones = ultimas_versiones(con, clave)
    extra_sel = post or ""
    con.execute("DROP TABLE IF EXISTS c")
    con.execute(f"CREATE TEMP TABLE c AS SELECT v.*{extra_sel} FROM v")
    for regla, motivo, cond in rechazos:
        con.execute(f"INSERT INTO rej_ids SELECT _rid, _dt, '{regla}', '{motivo}' FROM c WHERE {cond}")
    con.execute("DROP TABLE IF EXISTS out")
    rej_cond = " AND ".join(f"NOT ({cond})" for _, _, cond in rechazos) or "TRUE"
    cols = ", ".join(columnas_out)
    con.execute(f"CREATE TEMP TABLE out AS SELECT {cols}, '{ctx['corte']}' AS dt FROM c WHERE {rej_cond} ORDER BY {clave}")
    return dict(versiones_anteriores=versiones, marcas={}, correcciones={})


def proc_zonas(con, tp, ctx):
    spec = [("zona_id", tp.n("zona_id", "INTEGER")), ("nombre", tp.s("nombre", True)), ("canton", tp.s("canton", True))]
    return proc_catalogo(con, "zonas", tp, ctx, spec, "zona_id", ["zona_id", "nombre", "canton"],
                         rechazos=[("RC-00", "nombre_nulo", "nombre IS NULL")])


def proc_tarifas(con, tp, ctx):
    spec = [("tarifa_id", tp.n("tarifa_id", "INTEGER")), ("codigo", tp.s("codigo", True)), ("nombre", tp.s("nombre", True)),
            ("segmento_objetivo", f"lower(strip_accents({tp.s('segmento_objetivo', True)}))")]
    return proc_catalogo(con, "tarifas", tp, ctx, spec, "tarifa_id", ["tarifa_id", "codigo", "nombre", "segmento_objetivo"],
                         rechazos=[("RC-00", "codigo_nulo", "codigo IS NULL")])


def proc_medidores(con, tp, ctx):
    spec = [("medidor_id", tp.n("medidor_id", "INTEGER")), ("tipo", f"lower(trim({tp.s('tipo')}))"),
            ("cliente_id", tp.n("cliente_id", "INTEGER")), ("zona_id", tp.n("zona_id", "INTEGER")), ("activo", tp.b("activo"))]
    return proc_catalogo(con, "medidores", tp, ctx, spec, "medidor_id", ["medidor_id", "tipo", "cliente_id", "zona_id", "activo"],
                         rechazos=[("RC-00", "tipo_invalido", "tipo IS NULL OR tipo NOT IN ('cliente','cabecera')")])


def proc_clientes(con, tp, ctx):
    spec = [("cliente_id", tp.n("cliente_id", "INTEGER")), ("numero_servicio", tp.s("numero_servicio", True)),
            ("zona_id", tp.n("zona_id", "INTEGER")), ("segmento_orig", tp.s("segmento")),
            ("tarifa_id", tp.n("tarifa_id", "INTEGER")), ("estado", f"lower(trim({tp.s('estado')}))"),
            ("fecha_alta", tp.d("fecha_alta"))]
    r = proc_catalogo(
        con, "clientes", tp, ctx, spec, "cliente_id",
        ["cliente_id", "cliente_pseudo", "zona_id", "segmento", "tarifa_id", "estado", "fecha_alta"],
        rechazos=[("RC-05", "segmento_invalido", "segmento IS NULL"), ("RC-00", "numero_servicio_nulo", "numero_servicio IS NULL")],
        post=(f", {seg_norm('segmento_orig')} AS segmento, "
              f"substr(sha256(numero_servicio || '{ctx['salt']}'), 1, 16) AS cliente_pseudo"))
    r["correcciones"] = {"RC-05": uno(con, "SELECT count(*) FROM c WHERE segmento IS NOT NULL AND segmento <> segmento_orig")}
    return r


def proc_tarifas_vigentes(con, tp, ctx):
    spec = [("tarifa_codigo", tp.s("tarifa_codigo", True)), ("vigente_desde", tp.d("vigente_desde")),
            ("vigente_hasta", tp.d("vigente_hasta")), ("cargo_fijo_crc", tp.n("cargo_fijo_crc")),
            ("precio_kwh_crc", tp.n("precio_kwh_crc"))]
    tipar(con, tp, ctx["corte"], spec)
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute("""CREATE TEMP TABLE rej_ids AS SELECT _rid, _dt, 'RC-00' AS regla_id,
        CASE WHEN tarifa_codigo IS NULL OR vigente_desde IS NULL THEN 'clave_nula'
             WHEN precio_kwh_crc IS NULL OR precio_kwh_crc <= 0 THEN 'precio_invalido'
             WHEN vigente_hasta < vigente_desde THEN 'vigencia_invalida' END AS motivo FROM t""")
    con.execute("DELETE FROM rej_ids WHERE motivo IS NULL")
    con.execute("DROP TABLE IF EXISTS out")
    con.execute(f"""CREATE TEMP TABLE out AS SELECT tarifa_codigo, vigente_desde, vigente_hasta, cargo_fijo_crc, precio_kwh_crc,
        '{ctx['corte']}' AS dt FROM (SELECT t.*, row_number() OVER (PARTITION BY tarifa_codigo, vigente_desde ORDER BY _archivo DESC) AS rn
        FROM t WHERE _rid NOT IN (SELECT _rid FROM rej_ids)) WHERE rn = 1 ORDER BY tarifa_codigo, vigente_desde""")
    ant = uno(con, "SELECT count(*) FROM t") - uno(con, "SELECT count(*) FROM rej_ids") - uno(con, "SELECT count(*) FROM out")
    return dict(versiones_anteriores=ant, marcas={}, correcciones={})


def proc_facturas(con, tp, ctx):
    spec = [("factura_id", tp.n("factura_id", "BIGINT")), ("cliente_id", tp.n("cliente_id", "INTEGER")),
            ("periodo", tp.s("periodo", True)), ("fecha_emision", tp.d("fecha_emision")),
            ("fecha_vencimiento", tp.d("fecha_vencimiento")), ("kwh_facturados", tp.n("kwh_facturados")),
            ("monto_energia_crc", tp.n("monto_energia_crc")), ("cargo_fijo_crc", tp.n("cargo_fijo_crc")),
            ("monto_total_crc", tp.n("monto_total_crc")), ("estado", f"lower(trim({tp.s('estado')}))"),
            ("fecha_modificacion", tp.ts("fecha_modificacion"))]
    tipar(con, tp, ctx["corte"], spec)
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute("CREATE TEMP TABLE rej_ids AS SELECT _rid, _dt, 'RC-00' AS regla_id, 'clave_nula' AS motivo FROM t WHERE factura_id IS NULL")
    versiones = ultimas_versiones(con, "factura_id")
    con.execute("DROP TABLE IF EXISTS c")
    con.execute("""CREATE TEMP TABLE c AS SELECT v.*, (kwh_facturados < 0 OR fecha_vencimiento < fecha_emision OR fecha_emision IS NULL) AS _rc06,
        (abs(monto_total_crc - (monto_energia_crc + cargo_fijo_crc)) > 0.01) AS _rc07 FROM v""")
    con.execute("""INSERT INTO rej_ids SELECT _rid, _dt, 'RC-06', 'factura_inconsistente' FROM c WHERE COALESCE(_rc06, TRUE)""")
    con.execute("DROP TABLE IF EXISTS out")
    con.execute(f"""CREATE TEMP TABLE out AS SELECT factura_id, cliente_id, periodo, fecha_emision, fecha_vencimiento, kwh_facturados,
        monto_energia_crc, cargo_fijo_crc, monto_total_crc, estado, fecha_modificacion,
        CASE WHEN COALESCE(_rc07, FALSE) THEN 'monto_no_cuadra' END AS dq_marca,
        CAST(fecha_emision AS VARCHAR) AS dt FROM c WHERE NOT COALESCE(_rc06, TRUE) ORDER BY factura_id""")
    return dict(versiones_anteriores=versiones, correcciones={},
                marcas={"RC-07": uno(con, "SELECT count(*) FROM out WHERE dq_marca IS NOT NULL")})


def proc_averias(con, tp, ctx):
    spec = [("averia_id", tp.s("_id", True)), ("zona_id", tp.n("zona_id", "INTEGER")),
            ("reportada_en", tp.ts("reportada_en")), ("restablecida_en", tp.ts("restablecida_en")),
            ("tipo", tp.s("tipo", True)), ("causa", tp.s("causa", True)), ("severidad", tp.n("severidad", "INTEGER")),
            ("clientes_afectados", tp.n("clientes_afectados", "INTEGER")), ("fecha_modificacion", tp.ts("fecha_modificacion"))]
    tipar(con, tp, ctx["corte"], spec)
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute("CREATE TEMP TABLE rej_ids AS SELECT _rid, _dt, 'RC-00' AS regla_id, 'clave_nula' AS motivo FROM t WHERE averia_id IS NULL")
    versiones = ultimas_versiones(con, "averia_id")
    con.execute("DROP TABLE IF EXISTS c")
    zonas = ctx["ref"]("zonas")
    con.execute(f"""CREATE TEMP TABLE c AS SELECT v.*, COALESCE(v.zona_id IS NULL OR v.zona_id NOT IN (SELECT zona_id FROM {zonas})
        OR v.reportada_en IS NULL OR v.restablecida_en < v.reportada_en, FALSE) AS _rc08 FROM v""")
    con.execute("INSERT INTO rej_ids SELECT _rid, _dt, 'RC-08', 'averia_invalida' FROM c WHERE _rc08")
    con.execute("DROP TABLE IF EXISTS out")
    con.execute(f"""CREATE TEMP TABLE out AS SELECT averia_id, zona_id, reportada_en, restablecida_en, tipo, causa, severidad,
        clientes_afectados, CAST(date_diff('minute', reportada_en, restablecida_en) AS INTEGER) AS duracion_min,
        CAST(CAST(reportada_en - INTERVAL {UTC_MENOS} HOUR AS DATE) AS VARCHAR) AS dt FROM c WHERE NOT _rc08 ORDER BY averia_id""")
    return dict(versiones_anteriores=versiones, marcas={}, correcciones={})


def proc_clima(con, tp, ctx):
    spec = [("fecha", tp.d("fecha")), ("zona_id", tp.n("zona_id", "INTEGER")), ("temp_max_c", tp.n("temp_max_c")),
            ("temp_min_c", tp.n("temp_min_c")), ("lluvia_mm", tp.n("lluvia_mm")), ("humedad_pct", tp.n("humedad_pct", "INTEGER"))]
    tipar(con, tp, ctx["corte"], spec)
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute("""CREATE TEMP TABLE rej_ids AS SELECT _rid, _dt, CASE WHEN fecha IS NULL OR zona_id IS NULL THEN 'RC-00' ELSE 'RC-09' END AS regla_id,
        CASE WHEN fecha IS NULL OR zona_id IS NULL THEN 'clave_nula' ELSE 'temp_fuera_rango' END AS motivo FROM t
        WHERE fecha IS NULL OR zona_id IS NULL OR temp_max_c IS NULL OR temp_max_c < 5 OR temp_max_c > 45""")
    con.execute("DROP TABLE IF EXISTS c")
    con.execute("""CREATE TEMP TABLE c AS SELECT t.*, row_number() OVER (PARTITION BY fecha, zona_id ORDER BY _archivo DESC, _rid DESC) AS _rn
        FROM t WHERE _rid NOT IN (SELECT _rid FROM rej_ids)""")
    con.execute("INSERT INTO rej_ids SELECT _rid, _dt, 'RC-09', 'duplicado' FROM c WHERE _rn > 1")
    con.execute("DROP TABLE IF EXISTS out")
    con.execute("""CREATE TEMP TABLE out AS SELECT fecha, zona_id, temp_max_c, temp_min_c, lluvia_mm, humedad_pct,
        CAST(fecha AS VARCHAR) AS dt FROM c WHERE _rn = 1 ORDER BY fecha, zona_id""")
    return dict(versiones_anteriores=0, marcas={}, correcciones={})


def proc_lecturas(con, tp, ctx):
    spec = [("lectura_id", tp.s("lectura_id", True)), ("medidor_id", tp.n("medidor_id", "INTEGER")),
            ("ts", tp.ts("ts")), ("kwh", tp.n("kwh_intervalo")), ("dem", tp.n("demanda_kw")), ("volt", tp.n("voltaje_v"))]
    tipar(con, tp, ctx["corte"], spec)
    med = ctx["ref"]("medidores")
    con.execute("DROP TABLE IF EXISTS c")
    con.execute(f"""CREATE TEMP TABLE c AS SELECT t.*, m.tipo AS _tipo,
        CASE WHEN t.ts IS NULL THEN 'RC-01' WHEN t.kwh IS NULL OR t.kwh < 0 THEN 'RC-01' WHEN m.medidor_id IS NULL THEN 'RC-03' END AS _regla,
        CASE WHEN t.ts IS NULL THEN 'ts_invalido' WHEN t.kwh IS NULL OR t.kwh < 0 THEN 'kwh_invalido'
             WHEN m.medidor_id IS NULL THEN 'medidor_desconocido' END AS _motivo
        FROM t LEFT JOIN (SELECT DISTINCT medidor_id, tipo FROM {med}) m ON m.medidor_id = t.medidor_id""")
    con.execute("DROP TABLE IF EXISTS d")
    con.execute("""CREATE TEMP TABLE d AS SELECT *, row_number() OVER (PARTITION BY medidor_id, ts
        ORDER BY _archivo, lectura_id, _rid) AS _rn FROM c WHERE _regla IS NULL""")
    con.execute("DROP TABLE IF EXISTS rej_ids")
    con.execute("""CREATE TEMP TABLE rej_ids AS
        SELECT _rid, _dt, _regla AS regla_id, _motivo AS motivo FROM c WHERE _regla IS NOT NULL
        UNION ALL SELECT _rid, _dt, 'RC-02', 'duplicado' FROM d WHERE _rn > 1""")
    con.execute("DROP TABLE IF EXISTS out")
    con.execute(f"""CREATE TEMP TABLE out AS SELECT lectura_id, medidor_id, ts AS ts_utc,
        CAST(ts - INTERVAL {UTC_MENOS} HOUR AS DATE) AS fecha_cr, CAST(hour(ts - INTERVAL {UTC_MENOS} HOUR) AS SMALLINT) AS hora_cr,
        kwh AS kwh_intervalo, dem AS demanda_kw, volt AS voltaje_v,
        nullif(concat_ws(';', CASE WHEN volt IS NULL OR volt < 108 OR volt > 132 THEN 'voltaje_fuera_rango' END,
                              CASE WHEN _tipo = 'cliente' AND kwh > 15 THEN 'kwh_atipico' END), '') AS dq_marca,
        CAST(CAST(ts - INTERVAL {UTC_MENOS} HOUR AS DATE) AS VARCHAR) AS dt
        FROM d WHERE _rn = 1 ORDER BY dt, medidor_id, ts""")
    marcas = {"RC-04": uno(con, "SELECT count(*) FROM out WHERE dq_marca IS NOT NULL")}
    return dict(versiones_anteriores=0, marcas=marcas, correcciones={})


PROCESADORES = {"zonas": proc_zonas, "tarifas": proc_tarifas, "clientes": proc_clientes, "medidores": proc_medidores,
                "tarifas_vigentes": proc_tarifas_vigentes, "facturas": proc_facturas, "averias": proc_averias,
                "clima": proc_clima, "lecturas": proc_lecturas}


# ------------------------------------------------------------------------------------------------ orquestación de una entidad
def procesar(con, almacen, entidad, raw, curated, rejected, corte, salt=PSEUDO_SALT, log=print):
    carpeta, formato, exts, refs = ENTIDADES[entidad]
    base = curated.rsplit("/", 1)[0]

    def ref(nombre):
        glob = f"{base}/{nombre}/dt=*/part.parquet"
        if not almacen_existe(con, glob):
            raise SystemExit(f"Falta curated de '{nombre}' ({glob}). Ejecuta primero esa entidad (orden: {', '.join(ORDEN)}).")
        return f"read_parquet('{glob}')"

    archivos = archivos_raw(con, raw, exts)
    if not archivos:
        raise SystemExit(f"No hay archivos raw para '{entidad}' con el patrón {raw}")
    tipos = cargar_raw(con, archivos, formato)
    raw_filas = uno(con, "SELECT count(*) FROM raw")
    ctx = dict(corte=corte, salt=salt, ref=ref)
    cols_raw = [c for c in tipos if c not in PII.get(entidad, ())]
    res = PROCESADORES[entidad](con, Tipos(tipos), ctx)

    # rechazados: se arma el registro original solo para las filas rechazadas
    con.execute("DROP TABLE IF EXISTS rej")
    con.execute(f"""CREATE TEMP TABLE rej AS SELECT '{entidad}' AS entidad, r.regla_id, r.motivo,
        {json_registro(cols_raw)} AS registro_json, r._dt AS dt FROM rej_ids r JOIN raw USING (_rid)
        ORDER BY r._dt, r.regla_id, r.motivo, registro_json""")
    n_rej = uno(con, "SELECT count(*) FROM rej")
    detalle = {}
    for regla, motivo, n in con.execute("SELECT regla_id, motivo, count(*) FROM rej GROUP BY ALL ORDER BY 1, 2").fetchall():
        d = detalle.setdefault(regla, dict(accion=REGLAS[regla][0], descripcion=REGLAS[regla][1], afectados=0, motivos={}))
        d["afectados"] += n
        d["motivos"][motivo] = n
    for regla, n in {**res["marcas"], **res["correcciones"]}.items():
        d = detalle.setdefault(regla, dict(accion=REGLAS[regla][0], descripcion=REGLAS[regla][1], afectados=0, motivos={}))
        d["afectados"] += n
    n_out = uno(con, "SELECT count(*) FROM out")

    # escritura: se reconstruye todo (raw es la fuente de verdad)
    almacen.borrar(curated)
    almacen.borrar(rejected)
    cols_out = [c[0] for c in con.execute("DESCRIBE out").fetchall() if c[0] != "dt"]
    lista = ", ".join(q(c) for c in cols_out)
    for (dtv,) in con.execute("SELECT DISTINCT dt FROM out ORDER BY 1").fetchall():
        destino = f"{curated}/dt={dtv}/part.parquet"
        almacen.preparar_dir(f"{curated}/dt={dtv}")
        con.execute(f"COPY (SELECT {lista} FROM out WHERE dt = '{dtv}') TO '{destino}' (FORMAT PARQUET, COMPRESSION SNAPPY)")
    carpeta_rej = rejected
    for (dtv,) in con.execute("SELECT DISTINCT dt FROM rej ORDER BY 1").fetchall():
        destino = f"{carpeta_rej}/dt={dtv}/rechazados.parquet"
        almacen.preparar_dir(f"{carpeta_rej}/dt={dtv}")
        con.execute(f"COPY (SELECT entidad, regla_id, motivo, registro_json FROM rej WHERE dt = '{dtv}') TO '{destino}' (FORMAT PARQUET, COMPRESSION SNAPPY)")

    # comprobación leyendo lo escrito + huella del contenido (para demostrar idempotencia)
    n_leidas = uno(con, f"SELECT count(*) FROM read_parquet('{curated}/dt=*/part.parquet')") if n_out else 0
    huella = con.execute(f"SELECT COALESCE(CAST(sum(CAST(hash(o) AS HUGEINT)) AS VARCHAR), '0') FROM (SELECT {lista} FROM out) o").fetchone()[0]
    huella_rej = con.execute("SELECT COALESCE(CAST(sum(CAST(hash(r) AS HUGEINT)) AS VARCHAR), '0') FROM (SELECT entidad, regla_id, motivo, registro_json, dt FROM rej) r").fetchone()[0]
    particiones = uno(con, "SELECT count(DISTINCT dt) FROM out")
    cuadre = raw_filas == n_out + n_rej + res["versiones_anteriores"]
    return dict(entidad=entidad, carpeta_raw=carpeta, archivos_raw=len(archivos), raw=raw_filas, curated=n_out, rechazadas=n_rej,
                versiones_anteriores=res["versiones_anteriores"], particiones_curated=particiones, curated_releido=n_leidas,
                cuadre_raw_igual_a_curated_mas_rechazadas_mas_versiones=bool(cuadre),
                reglas=detalle, huella_curated=huella, huella_rejected=huella_rej)


def almacen_existe(con, glob):
    try:
        return bool(con.execute("SELECT count(*) FROM glob(?)", [glob]).fetchone()[0])
    except Exception:
        return False


def inferir_entidad(raw):
    for ent, (carpeta, *_r) in ENTIDADES.items():
        if f"/{carpeta}/" in raw or raw.startswith(carpeta + "/"):
            return ent
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--entidad", choices=list(ENTIDADES), help="si se omite, se deduce de la carpeta del patrón --raw")
    ap.add_argument("--raw", required=True, help="patrón de archivos raw, p. ej. s3://datalake/raw/postgres_clientes/*/*.json")
    ap.add_argument("--curated", required=True, help="destino de la entidad, p. ej. s3://datalake/curated/clientes")
    ap.add_argument("--rejected", required=True, help="destino de rechazados de la fuente, p. ej. s3://datalake/rejected/postgres_clientes")
    ap.add_argument("--s3-endpoint", default=None, help="p. ej. minio:9000 (dentro de tools); omitir para rutas locales")
    ap.add_argument("--corte", default=dt.date.today().isoformat(), help="dt de los catálogos (por defecto hoy)")
    ap.add_argument("--memoria", default="1GB")
    ap.add_argument("--salida-json", help="guarda el resultado de la entidad en este archivo")
    a = ap.parse_args()
    ent = a.entidad or inferir_entidad(a.raw)
    if not ent:
        raise SystemExit("No pude deducir la entidad de --raw; indícala con --entidad")
    if not a.s3_endpoint and a.raw.startswith("s3://"):
        a.s3_endpoint = os.environ.get("S3_ENDPOINT")  # el servicio tools del compose lo define (minio:9000)
    con = conectar(a.s3_endpoint, a.memoria)
    r = procesar(con, Almacen(a.s3_endpoint), ent, a.raw, a.curated.rstrip("/"), a.rejected.rstrip("/"), a.corte)
    print(f"{ent}: raw={r['raw']} curated={r['curated']} rechazadas={r['rechazadas']} versiones_anteriores={r['versiones_anteriores']} "
          f"particiones={r['particiones_curated']} huella={r['huella_curated']}")
    for regla, d in r["reglas"].items():
        print(f"  {regla} [{d['accion']}] {d['afectados']:>7}  {d['motivos'] or ''}")
    if a.salida_json:
        Path(a.salida_json).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
