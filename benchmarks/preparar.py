#!/usr/bin/env python3
"""Carga los MISMOS datos del proyecto en cada motor para poder compararlos.

  A. Cubo      -> Parquet (DuckDB), colección `bench.consumo_hora` (MongoDB). PostgreSQL usa directamente el DW.
  B. Averías   -> `bench.averias` (MongoDB) y `bench.averias_jsonb` (PostgreSQL JSONB): las averías reales clonadas hasta --averias-n.
  C. Lecturas  -> `bench.lectura_15min` y `bench.ultima_lectura` (PostgreSQL) y claves `bench:ultima_lectura:<id>` (Redis).
Usa el prefijo `bench` en todo: no toca `ultima_lectura:*` de Redis ni la colección `electrica.averias` ni el esquema `dw`.
Se puede repetir: borra y recrea lo suyo.

Desde el servicio tools:  python benchmarks/preparar.py
Desde el host:            python benchmarks/preparar.py --pg-dsn "host=localhost port=5434 dbname=dw user=estudiante password=isw623" \\
                              --mongo-uri mongodb://localhost:27017 --redis-host localhost
"""
import argparse
import copy
import datetime as dt
import io
import json
import os
import random
import sys
import time


def convertir_fechas(x):
    """{"$date": "..."} -> datetime (así las guarda MongoDB como fecha real)."""
    if isinstance(x, dict):
        if set(x) == {"$date"}:
            return dt.datetime.fromisoformat(x["$date"].replace("Z", "+00:00"))
        return {k: convertir_fechas(v) for k, v in x.items()}
    if isinstance(x, list):
        return [convertir_fechas(v) for v in x]
    return x


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pg-dsn", default=os.environ.get("BENCH_PG_DSN", "host=postgres-dw dbname=dw user=estudiante password=isw623"))
    ap.add_argument("--mongo-uri", default=os.environ.get("MONGO_URI", "mongodb://mongo:27017"))
    ap.add_argument("--redis-host", default=os.environ.get("REDIS_HOST", "redis"))
    ap.add_argument("--curated-base", default=os.environ.get("CURATED_BASE", "s3://datalake/curated"))
    ap.add_argument("--averias", default="datos/mongo/averias.jsonl", help="averías originales")
    ap.add_argument("--averias-n", type=int, default=200000, help="documentos de averías tras clonar")
    ap.add_argument("--salida", default="benchmarks/datos", help="carpeta para el Parquet del cubo")
    ap.add_argument("--s3-endpoint", default=os.environ.get("S3_ENDPOINT", "minio:9000"))
    ap.add_argument("--s3-key", default=os.environ.get("S3_KEY", "lakeadmin"))
    ap.add_argument("--s3-secret", default=os.environ.get("S3_SECRET", "lakepass123"))
    a = ap.parse_args()
    import duckdb
    import psycopg2
    import pyarrow as pa
    import pyarrow.parquet as pq
    import redis
    from pymongo import MongoClient
    t0 = time.time()
    os.makedirs(a.salida, exist_ok=True)
    pg = psycopg2.connect(a.pg_dsn)
    pg.autocommit = True
    cur = pg.cursor()
    cur.execute("CREATE SCHEMA IF NOT EXISTS bench")
    mongo = MongoClient(a.mongo_uri)["bench"]

    # ------------------------------------------------------------------ A. consumo plano (cliente x hora)
    print("A. consumo plano desde el DW ...")
    cur.execute("""SELECT t.fecha_cr::text, t.hora_cr, z.nombre, c.segmento, tf.tarifa_codigo, t.franja, f.kwh::float8, f.demanda_max_kw::float8
                   FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key) JOIN dw.dim_cliente c USING (cliente_key)
                   JOIN dw.dim_zona z USING (zona_key) JOIN dw.dim_tarifa tf USING (tarifa_key)""")
    filas = cur.fetchall()
    nombres = ["fecha", "hora", "zona", "segmento", "tarifa", "franja", "kwh", "demanda_kw"]
    cols = list(zip(*filas))
    pq.write_table(pa.table({n: list(c) for n, c in zip(nombres, cols)}), os.path.join(a.salida, "consumo_flat.parquet"))
    mongo.consumo_hora.drop()
    for i in range(0, len(filas), 20000):
        mongo.consumo_hora.insert_many([dict(zip(nombres, f)) for f in filas[i:i + 20000]], ordered=False)
    mongo.consumo_hora.create_index([("zona", 1), ("franja", 1)])
    mongo.consumo_hora.create_index([("fecha", 1), ("hora", 1)])
    print(f"   {len(filas)} filas -> consumo_flat.parquet y bench.consumo_hora (MongoDB)")

    # ------------------------------------------------------------------ B. averías (documentos)
    print("B. averías ...")
    originales = [json.loads(l) for l in open(a.averias, encoding="utf-8") if l.strip()]
    rnd = random.Random(417631076)
    docs = []
    for i in range(a.averias_n):
        d = copy.deepcopy(originales[i % len(originales)])
        d["_id"] = f"AV-{i + 1:07d}"
        if i >= len(originales):
            d["zona_id"] = rnd.randint(1, 8) if d.get("zona_id") is not None else None
        docs.append(d)
    mongo.averias.drop()
    for i in range(0, len(docs), 10000):
        mongo.averias.insert_many([convertir_fechas(d) for d in docs[i:i + 10000]], ordered=False)
    mongo.averias.create_index("zona_id")
    mongo.averias.create_index("reportada_en")
    cur.execute("DROP TABLE IF EXISTS bench.averias_jsonb")
    cur.execute("CREATE TABLE bench.averias_jsonb (id text PRIMARY KEY, doc jsonb NOT NULL)")
    buf = io.StringIO()
    for d in docs:
        j = json.dumps(d, ensure_ascii=False).replace("\\", "\\\\")
        buf.write(f"{d['_id']}\t{j}\n")
    buf.seek(0)
    cur.copy_expert("COPY bench.averias_jsonb (id, doc) FROM STDIN", buf)
    cur.execute("CREATE INDEX ix_av_zona ON bench.averias_jsonb (((doc->>'zona_id')::int))")
    cur.execute("CREATE INDEX ix_av_rep ON bench.averias_jsonb ((doc->'reportada_en'->>'$date'))")
    cur.execute("ANALYZE bench.averias_jsonb")
    print(f"   {len(docs)} documentos en bench.averias (MongoDB) y bench.averias_jsonb (PostgreSQL)")

    # ------------------------------------------------------------------ C. lecturas de 15 minutos
    print("C. lecturas ...")
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    if a.curated_base.startswith("s3://"):
        con.execute("INSTALL httpfs"); con.execute("LOAD httpfs")
        con.execute(f"SET s3_endpoint='{a.s3_endpoint}'; SET s3_use_ssl=false; SET s3_url_style='path'; "
                    f"SET s3_access_key_id='{a.s3_key}'; SET s3_secret_access_key='{a.s3_secret}'")
    con.execute(f"CREATE VIEW l AS SELECT medidor_id, ts_utc AS ts, kwh_intervalo, demanda_kw, voltaje_v FROM read_parquet('{a.curated_base}/lecturas/dt=*/part.parquet')")
    cur.execute("DROP TABLE IF EXISTS bench.lectura_15min")
    cur.execute("CREATE TABLE bench.lectura_15min (medidor_id int, ts timestamptz, kwh numeric(10,3), demanda_kw numeric(10,3), voltaje_v numeric(6,1))")
    ruta = "/tmp/bench_lecturas.csv"
    con.execute(f"COPY (SELECT medidor_id, strftime(ts, '%Y-%m-%d %H:%M:%S+00'), kwh_intervalo, demanda_kw, voltaje_v FROM l) TO '{ruta}' (FORMAT CSV, HEADER false)")
    with open(ruta, encoding="utf-8") as f:
        cur.copy_expert("COPY bench.lectura_15min FROM STDIN WITH (FORMAT csv)", f)
    os.remove(ruta)
    cur.execute("CREATE INDEX ix_lec_medidor_ts ON bench.lectura_15min (medidor_id, ts DESC)")
    cur.execute("DROP TABLE IF EXISTS bench.ultima_lectura")
    cur.execute("""CREATE TABLE bench.ultima_lectura AS SELECT DISTINCT ON (medidor_id) medidor_id, ts, kwh, demanda_kw, voltaje_v
                   FROM bench.lectura_15min ORDER BY medidor_id, ts DESC""")
    cur.execute("ALTER TABLE bench.ultima_lectura ADD PRIMARY KEY (medidor_id)")
    cur.execute("ANALYZE bench.lectura_15min"); cur.execute("ANALYZE bench.ultima_lectura")
    cur.execute("SELECT count(*) FROM bench.lectura_15min"); n_lec = cur.fetchone()[0]
    cur.execute("SELECT medidor_id, ts, kwh, demanda_kw, voltaje_v FROM bench.ultima_lectura")
    ultimas = cur.fetchall()
    r = redis.Redis(host=a.redis_host, decode_responses=True)
    for k in r.scan_iter("bench:ultima_lectura:*"):
        r.delete(k)
    pipe = r.pipeline()
    for m, ts, kwh, dem, vol in ultimas:
        pipe.hset(f"bench:ultima_lectura:{m}", mapping={"ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "kwh": str(kwh), "demanda_kw": str(dem), "voltaje_v": str(vol)})
    pipe.execute()
    print(f"   {n_lec} lecturas en bench.lectura_15min; {len(ultimas)} medidores en bench.ultima_lectura y en Redis")
    print(f"Listo en {time.time() - t0:.0f} s")


if __name__ == "__main__":
    sys.exit(main())
