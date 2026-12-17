#!/usr/bin/env python3
"""Carga PostgreSQL (fuente) y MongoDB (electrica.averias) desde `datos/`. Idempotente.

PostgreSQL: aplica sql/fuente/01_ddl.sql, TRUNCATE ... CASCADE y COPY de datos/fuente/*.csv.
MongoDB:    drop de la colección `averias` e insert_many de datos/mongo/averias.jsonl (extended JSON).
Conexión por variables de entorno (las define el servicio `tools` del compose); desde el host usa localhost.
"""
import argparse
import json
import os
import sys
from pathlib import Path

TABLAS = ["zonas", "tarifas", "clientes", "medidores", "facturas"]  # orden por claves foráneas


def pg_dsn():
    host = os.environ.get("PG_FUENTE_HOST", "localhost")
    puerto = os.environ.get("PG_FUENTE_PORT", "5433" if host == "localhost" else "5432")
    return dict(host=host, port=int(puerto), dbname=os.environ.get("PG_FUENTE_DB", "fuente"),
                user=os.environ.get("PG_USER", "estudiante"), password=os.environ.get("PG_PASSWORD", "isw623"))


def carga_pg(datos, ddl):
    import psycopg2
    esperado = json.load(open(datos / "verdad_terreno.json", encoding="utf-8"))["conteos"]
    con = psycopg2.connect(**pg_dsn())
    try:
        with con, con.cursor() as cur:
            cur.execute(Path(ddl).read_text(encoding="utf-8"))
            cur.execute("TRUNCATE " + ", ".join(reversed(TABLAS)) + " CASCADE")
            for t in TABLAS:
                ruta = datos / "fuente" / f"{t}.csv"
                with open(ruta, encoding="utf-8") as f:
                    cols = f.readline().strip()
                    f.seek(0)
                    cur.copy_expert(f"COPY {t} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)", f)
                cur.execute(f"SELECT count(*) FROM {t}")
                n = cur.fetchone()[0]
                estado = "OK" if n == esperado[t] else f"FALLA (esperado {esperado[t]})"
                print(f"  postgres.{t:<10} {n:>6}  {estado}")
                if n != esperado[t]:
                    raise SystemExit(1)
    finally:
        con.close()


def carga_mongo(datos):
    from bson import json_util
    from pymongo import MongoClient
    esperado = json.load(open(datos / "verdad_terreno.json", encoding="utf-8"))["conteos"]["averias"]
    cli = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=8000)
    col = cli[os.environ.get("MONGO_DB", "electrica")]["averias"]
    col.drop()
    with open(datos / "mongo" / "averias.jsonl", encoding="utf-8") as f:
        docs = [json_util.loads(l) for l in f if l.strip()]
    col.insert_many(docs)
    col.create_index("zona_id")
    col.create_index("fecha_modificacion")
    n = col.count_documents({})
    print(f"  mongo.averias      {n:>6}  {'OK' if n == esperado else f'FALLA (esperado {esperado})'}")
    if n != esperado:
        raise SystemExit(1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", default="datos")
    ap.add_argument("--ddl", default="sql/fuente/01_ddl.sql")
    ap.add_argument("--solo", choices=["pg", "mongo"], help="cargar solo una de las dos fuentes")
    a = ap.parse_args()
    datos = Path(a.datos)
    print("Cargando fuentes operativas...")
    if a.solo != "mongo":
        carga_pg(datos, a.ddl)
    if a.solo != "pg":
        carga_mongo(datos)
    print("Listo. Los CSV de datos/entrada/ los toma NiFi desde /data/entrada (volumen del compose).")


if __name__ == "__main__":
    sys.exit(main())
