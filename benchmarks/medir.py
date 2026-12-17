#!/usr/bin/env python3
"""Mide los 3 componentes de la matriz de SGBD sobre los datos eléctricos del proyecto.

  A. Servir el cubo:   PostgreSQL (directo y vista materializada) vs DuckDB (Parquet) vs MongoDB
  B. Guardar averías:  MongoDB vs PostgreSQL JSONB
  C. Última lectura:   Redis vs PostgreSQL (tabla de caché y índice sobre 1.4 M lecturas)

Cada consulta: 1 corrida de calentamiento y la MEDIANA de N corridas (por defecto 3). Además comprueba que todos los motores devuelven
el mismo resultado (huella en `notas`); si alguno difiere, lo marca y termina con código 1.
Memoria: si el socket de Docker está montado (-v /var/run/docker.sock:/var/run/docker.sock) lee el consumo del contenedor del motor justo
después de ejecutar sus consultas (igual que `docker stats`); si no, deja la columna vacía.
Requiere haber corrido preparar.py. Salida: benchmarks/resultados.csv y benchmarks/hardware.txt.
"""
import argparse
import csv
import hashlib
import http.client
import json
import os
import platform
import random
import socket
import statistics
import sys
import time

COLUMNAS = ["componente", "motor", "consulta", "mediana_ms", "memoria_mb", "notas"]
COMP = {"A": "A. Servir el cubo", "B": "B. Guardar averias (documentos)", "C": "C. Ultima lectura / cache"}
filas = []
huellas = {}          # (componente, consulta) -> {motor: huella}
CONTENEDORES = {}     # servicio -> nombre del contenedor (--contenedor servicio=nombre)


# ------------------------------------------------------------------------------------------ memoria
class _Unix(http.client.HTTPConnection):
    def __init__(self, ruta):
        super().__init__("localhost")
        self.ruta = ruta

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.ruta)


def docker_get(path, sock="/var/run/docker.sock"):
    if not os.path.exists(sock):
        return None
    try:
        c = _Unix(sock)
        c.request("GET", path)
        r = c.getresponse()
        return json.loads(r.read().decode()) if r.status == 200 else None
    except Exception:
        return None


def memoria_mb(servicio):
    """MB del contenedor del servicio (memoria usada menos caché de archivos, como `docker stats`). None si no se puede."""
    nombre = CONTENEDORES.get(servicio)
    if nombre is None:
        lst = docker_get('/containers/json?filters=' + json.dumps({"label": [f"com.docker.compose.service={servicio}"]}).replace(" ", ""))
        if not lst:
            return None
        nombre = lst[0]["Id"]
    s = docker_get(f"/containers/{nombre}/stats?stream=false&one-shot=true")
    if not s or "memory_stats" not in s:
        return None
    m = s["memory_stats"]
    cache = m.get("stats", {}).get("inactive_file", m.get("stats", {}).get("total_inactive_file", 0))
    return round((m["usage"] - cache) / 1048576, 1)


def rss_proceso_mb():
    """Pico de memoria (VmHWM) de ESTE proceso: es lo que usa DuckDB, que corre dentro de él."""
    try:
        for l in open("/proc/self/status"):
            if l.startswith("VmHWM"):
                return round(int(l.split()[1]) / 1024, 1)
    except OSError:
        pass
    return None


# ------------------------------------------------------------------------------------------ medición
def huella(resultado):
    return hashlib.md5(json.dumps(resultado, sort_keys=True, default=str).encode()).hexdigest()[:8]


def medir(comp, motor, consulta, fn, n, servicio, divisor=1, notas=""):
    """fn() ejecuta la consulta y devuelve un resultado normalizado (para la huella). divisor: operaciones por corrida."""
    fn()                                                        # calentamiento
    tiempos, res = [], None
    for _ in range(n):
        t = time.perf_counter()
        res = fn()
        tiempos.append((time.perf_counter() - t) * 1000 / divisor)
    mem = rss_proceso_mb() if servicio == "proceso" else memoria_mb(servicio)
    h = huella(res)
    huellas.setdefault((comp, consulta), {})[motor] = h
    extra = (f"{divisor} operaciones por corrida; ms por operación. " if divisor > 1 else "") + notas
    filas.append({"componente": COMP[comp], "motor": motor, "consulta": consulta, "mediana_ms": round(statistics.median(tiempos), 3),
                  "memoria_mb": "" if mem is None else mem, "notas": f"{extra}huella={h}; corridas={n}".strip()})
    print(f"  {motor:<26} {consulta:<34} {statistics.median(tiempos):>10.3f} ms" + ("" if mem is None else f"   {mem} MB"))


def r0(x):
    return round(float(x))


def r1(x):
    return round(float(x), 1)


# ------------------------------------------------------------------------------------------ A. cubo
def componente_a(a, pg, mongo, n):
    import duckdb
    print("== A. Servir el cubo")
    cur = pg.cursor()
    parquet = os.path.join(a.datos_bench, "consumo_flat.parquet")
    con = duckdb.connect()

    def sql(consulta, norm):
        def f():
            cur.execute(consulta)
            return norm(cur.fetchall())
        return f

    def duck(consulta, norm):
        return lambda: norm(con.execute(consulta.replace("{P}", f"read_parquet('{parquet}')")).fetchall())

    def mg(pipeline, norm):
        return lambda: norm(list(mongo.consumo_hora.aggregate(pipeline, allowDiskUse=True)))

    q_a1_norm = lambda rows: sorted((z, f, r0(k)) for z, f, k in rows)
    q_a2_norm = lambda rows: sorted((z, s, t, f, r0(k), r1(d)) for z, s, t, f, k, d in rows)
    q_a3_norm = lambda rows: [(str(fe), int(h), r1(d)) for fe, h, d in rows]

    directo_a1 = """SELECT z.nombre, t.franja, SUM(f.kwh) FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key)
                    JOIN dw.dim_zona z USING (zona_key) GROUP BY 1, 2"""
    directo_a2 = """SELECT z.nombre, c.segmento, tf.tarifa_codigo, t.franja, SUM(f.kwh), MAX(f.demanda_max_kw)
                    FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key) JOIN dw.dim_cliente c USING (cliente_key)
                    JOIN dw.dim_zona z USING (zona_key) JOIN dw.dim_tarifa tf USING (tarifa_key) GROUP BY 1, 2, 3, 4"""
    directo_a3 = """SELECT t.fecha_cr, t.hora_cr, SUM(f.demanda_max_kw) AS d FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key)
                    GROUP BY 1, 2 ORDER BY d DESC, 1, 2 LIMIT 10"""
    medir("A", "postgresql_directo", "kwh_por_zona_y_franja", sql(directo_a1, q_a1_norm), n, "postgres-dw", notas="join de estrella sobre fact_consumo_hora (360 mil filas); ")
    medir("A", "postgresql_vista_mat", "kwh_por_zona_y_franja", sql("SELECT zona, franja, kwh FROM dw.mv_cubo_consumo WHERE nivel = 6", q_a1_norm), n,
          "postgres-dw", notas="lee mv_cubo_consumo ya calculada (nivel 6); ")
    medir("A", "duckdb_parquet", "kwh_por_zona_y_franja", duck("SELECT zona, franja, SUM(kwh) FROM {P} GROUP BY 1, 2", q_a1_norm), n, "proceso",
          notas="lee el Parquet plano en cada consulta; memoria = pico del proceso Python; ")
    medir("A", "mongodb", "kwh_por_zona_y_franja", mg([{"$group": {"_id": {"z": "$zona", "f": "$franja"}, "k": {"$sum": "$kwh"}}}],
          lambda rows: sorted((r["_id"]["z"], r["_id"]["f"], r0(r["k"])) for r in rows)), n, "mongo", notas="$group sobre la colección plana; ")

    medir("A", "postgresql_directo", "cubo_4_dimensiones", sql(directo_a2, q_a2_norm), n, "postgres-dw")
    medir("A", "postgresql_vista_mat", "cubo_4_dimensiones",
          sql("SELECT zona, segmento, tarifa, franja, kwh, demanda_max_kw FROM dw.mv_cubo_consumo WHERE nivel = 0", q_a2_norm), n, "postgres-dw")
    medir("A", "duckdb_parquet", "cubo_4_dimensiones",
          duck("SELECT zona, segmento, tarifa, franja, SUM(kwh), MAX(demanda_kw) FROM {P} GROUP BY 1, 2, 3, 4", q_a2_norm), n, "proceso")
    medir("A", "mongodb", "cubo_4_dimensiones", mg([{"$group": {"_id": {"z": "$zona", "s": "$segmento", "t": "$tarifa", "f": "$franja"},
          "k": {"$sum": "$kwh"}, "d": {"$max": "$demanda_kw"}}}],
          lambda rows: sorted((r["_id"]["z"], r["_id"]["s"], r["_id"]["t"], r["_id"]["f"], r0(r["k"]), r1(r["d"])) for r in rows)), n, "mongo")

    medir("A", "postgresql_directo", "top10_horas_de_demanda", sql(directo_a3, q_a3_norm), n, "postgres-dw",
          notas="el cubo no tiene hora, por eso no hay fila de vista materializada; ")
    medir("A", "duckdb_parquet", "top10_horas_de_demanda",
          duck("SELECT fecha, hora, SUM(demanda_kw) AS d FROM {P} GROUP BY 1, 2 ORDER BY d DESC, 1, 2 LIMIT 10", q_a3_norm), n, "proceso")
    medir("A", "mongodb", "top10_horas_de_demanda", mg([{"$group": {"_id": {"fe": "$fecha", "h": "$hora"}, "d": {"$sum": "$demanda_kw"}}},
          {"$sort": {"d": -1, "_id.fe": 1, "_id.h": 1}}, {"$limit": 10}], lambda rows: [(r["_id"]["fe"], r["_id"]["h"], r1(r["d"])) for r in rows]), n, "mongo")


# ------------------------------------------------------------------------------------------ B. averías
def componente_b(a, pg, mongo, n):
    import datetime as dt
    from psycopg2.extras import execute_values
    print("== B. Guardar averías (documentos)")
    cur = pg.cursor()
    ids = [f"AV-{i:07d}" for i in range(1, a.averias_n + 1, max(1, a.averias_n // 200))][:200]
    d0, d1 = dt.datetime(2026, 10, 10, tzinfo=dt.timezone.utc), dt.datetime(2026, 10, 20, tzinfo=dt.timezone.utc)

    def pg_q(sql, params, norm):
        def f():
            cur.execute(sql, params)
            return norm(cur.fetchall())
        return f

    medir("B", "mongodb", "conteo_por_causa_y_tipo", lambda: sorted((r["_id"]["c"], r["_id"]["t"], r["n"]) for r in mongo.averias.aggregate(
        [{"$group": {"_id": {"c": "$causa", "t": "$tipo"}, "n": {"$sum": 1}}}])), n, "mongo")
    medir("B", "postgresql_jsonb", "conteo_por_causa_y_tipo", pg_q("SELECT doc->>'causa', doc->>'tipo', count(*) FROM bench.averias_jsonb GROUP BY 1, 2", None,
          lambda rows: sorted((c, t, int(k)) for c, t, k in rows)), n, "postgres-dw", notas="sin índice en causa/tipo: recorre toda la tabla; ")

    def mongo_b2():
        r = list(mongo.averias.aggregate([{"$match": {"zona_id": 3, "reportada_en": {"$gte": d0, "$lt": d1}}},
                                          {"$group": {"_id": None, "n": {"$sum": 1}, "c": {"$avg": "$clientes_afectados"}}}]))
        return (r[0]["n"], r2(r[0]["c"])) if r else (0, None)
    r2 = lambda x: round(float(x), 2)
    medir("B", "mongodb", "zona_3_y_rango_de_fechas", mongo_b2, n, "mongo", notas="índices en zona_id y reportada_en; ")
    medir("B", "postgresql_jsonb", "zona_3_y_rango_de_fechas", pg_q(
        """SELECT count(*), avg((doc->>'clientes_afectados')::int) FROM bench.averias_jsonb WHERE (doc->>'zona_id')::int = 3
           AND doc->'reportada_en'->>'$date' >= '2026-10-10T00:00:00Z' AND doc->'reportada_en'->>'$date' < '2026-10-20T00:00:00Z'""", None,
        lambda rows: (int(rows[0][0]), r2(rows[0][1]))), n, "postgres-dw", notas="índices por expresión en zona_id y fecha; ")

    def mongo_id():
        return sum(mongo.averias.find_one({"_id": i})["clientes_afectados"] or 0 for i in ids)

    def pg_id():
        t = 0
        for i in ids:
            cur.execute("SELECT (doc->>'clientes_afectados')::int FROM bench.averias_jsonb WHERE id = %s", (i,))
            t += cur.fetchone()[0] or 0
        return t
    medir("B", "mongodb", "buscar_por_id", mongo_id, n, "mongo", divisor=len(ids))
    medir("B", "postgresql_jsonb", "buscar_por_id", pg_id, n, "postgres-dw", divisor=len(ids))

    medir("B", "mongodb", "reportes_por_canal_(arreglo_anidado)", lambda: sorted((r["_id"], r["n"]) for r in mongo.averias.aggregate(
        [{"$unwind": "$reportes_clientes"}, {"$group": {"_id": "$reportes_clientes.canal", "n": {"$sum": 1}}}])), n, "mongo")
    medir("B", "postgresql_jsonb", "reportes_por_canal_(arreglo_anidado)", pg_q(
        "SELECT e->>'canal', count(*) FROM bench.averias_jsonb, jsonb_array_elements(doc->'reportes_clientes') e GROUP BY 1", None,
        lambda rows: sorted((c, int(k)) for c, k in rows)), n, "postgres-dw")

    # inserción masiva de 20 000 documentos (se borran al terminar cada corrida)
    plantilla = mongo.averias.find_one({"_id": "AV-0000001"})
    N = 20000

    def mongo_ins():
        docs = []
        for i in range(N):
            d = dict(plantilla)
            d["_id"] = f"ZZ-{i:06d}"
            docs.append(d)
        for k in range(0, N, 5000):
            mongo.averias.insert_many(docs[k:k + 5000], ordered=False)
        n_ = mongo.averias.count_documents({"_id": {"$regex": "^ZZ-"}})
        mongo.averias.delete_many({"_id": {"$regex": "^ZZ-"}})
        return n_
    cur.execute("SELECT doc FROM bench.averias_jsonb WHERE id = 'AV-0000001'")
    pl = cur.fetchone()[0]

    def pg_ins():
        filas_ = [(f"ZZ-{i:06d}", json.dumps(dict(pl, _id=f"ZZ-{i:06d}"))) for i in range(N)]
        for k in range(0, N, 5000):
            execute_values(cur, "INSERT INTO bench.averias_jsonb (id, doc) VALUES %s", filas_[k:k + 5000], template="(%s, %s::jsonb)")
        cur.execute("SELECT count(*) FROM bench.averias_jsonb WHERE id LIKE 'ZZ-%'")
        n_ = cur.fetchone()[0]
        cur.execute("DELETE FROM bench.averias_jsonb WHERE id LIKE 'ZZ-%'")
        return n_
    medir("B", "mongodb", "insertar_20000_documentos", mongo_ins, n, "mongo", notas="incluye borrar los 20 000 al final (insert_many en lotes de 5 000); ")
    medir("B", "postgresql_jsonb", "insertar_20000_documentos", pg_ins, n, "postgres-dw", notas="incluye borrar los 20 000 al final (execute_values en lotes de 5 000); ")


# ------------------------------------------------------------------------------------------ C. última lectura
def componente_c(a, pg, r, n):
    print("== C. Última lectura por medidor / caché")
    cur = pg.cursor()
    cur.execute("SELECT medidor_id FROM bench.ultima_lectura ORDER BY 1")
    todos = [x[0] for x in cur.fetchall()]
    rnd = random.Random(417631076)
    consultas = [rnd.choice(todos) for _ in range(1000)]
    P = "bench:ultima_lectura:"

    def redis_1():
        return round(sum(float(r.hgetall(P + str(m))["kwh"]) for m in consultas), 3)

    def pg_tabla():
        t = 0.0
        for m in consultas:
            cur.execute("SELECT kwh FROM bench.ultima_lectura WHERE medidor_id = %s", (m,))
            t += float(cur.fetchone()[0])
        return round(t, 3)

    def pg_indice():
        t = 0.0
        for m in consultas:
            cur.execute("SELECT kwh FROM bench.lectura_15min WHERE medidor_id = %s ORDER BY ts DESC LIMIT 1", (m,))
            t += float(cur.fetchone()[0])
        return round(t, 3)
    medir("C", "redis", "ultima_lectura_de_un_medidor", redis_1, n, "redis", divisor=1000, notas="HGETALL por clave, una ida y vuelta por consulta; ")
    medir("C", "postgresql_tabla_cache", "ultima_lectura_de_un_medidor", pg_tabla, n, "postgres-dw", divisor=1000,
          notas="tabla bench.ultima_lectura con clave primaria; ")
    medir("C", "postgresql_indice_lecturas", "ultima_lectura_de_un_medidor", pg_indice, n, "postgres-dw", divisor=1000,
          notas="ORDER BY ts DESC LIMIT 1 sobre 1.4 M lecturas con índice (medidor_id, ts DESC); ")

    def redis_all():
        p = r.pipeline()
        for m in todos:
            p.hgetall(P + str(m))
        return round(sum(float(x["kwh"]) for x in p.execute()), 3)

    def pg_all_tabla():
        cur.execute("SELECT kwh FROM bench.ultima_lectura")
        return round(sum(float(x[0]) for x in cur.fetchall()), 3)

    def pg_all_indice():
        cur.execute("SELECT DISTINCT ON (medidor_id) kwh FROM bench.lectura_15min ORDER BY medidor_id, ts DESC")
        return round(sum(float(x[0]) for x in cur.fetchall()), 3)
    medir("C", "redis", "ultima_lectura_de_todos_los_medidores", redis_all, n, "redis", notas=f"{len(todos)} HGETALL en un pipeline; ")
    medir("C", "postgresql_tabla_cache", "ultima_lectura_de_todos_los_medidores", pg_all_tabla, n, "postgres-dw")
    medir("C", "postgresql_indice_lecturas", "ultima_lectura_de_todos_los_medidores", pg_all_indice, n, "postgres-dw",
          notas="DISTINCT ON sobre las 1.4 M lecturas; ")

    # actualizaciones: se reescriben los MISMOS valores (no altera los datos de las consultas anteriores)
    cur.execute("SELECT medidor_id, ts, kwh, demanda_kw, voltaje_v FROM bench.ultima_lectura ORDER BY medidor_id")
    actuales = cur.fetchall()
    ops = [actuales[i % len(actuales)] for i in range(5000)]

    def redis_upd():
        for m, ts, kwh, dem, vol in ops:
            r.hset(P + str(m), mapping={"ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "kwh": str(kwh), "demanda_kw": str(dem), "voltaje_v": str(vol)})
        return len(ops)

    def pg_upd():
        for m, ts, kwh, dem, vol in ops:
            cur.execute("""INSERT INTO bench.ultima_lectura (medidor_id, ts, kwh, demanda_kw, voltaje_v) VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT (medidor_id) DO UPDATE SET ts = EXCLUDED.ts, kwh = EXCLUDED.kwh, demanda_kw = EXCLUDED.demanda_kw,
                           voltaje_v = EXCLUDED.voltaje_v""", (m, ts, kwh, dem, vol))
        return len(ops)
    medir("C", "redis", "actualizar_ultima_lectura", redis_upd, n, "redis", divisor=len(ops), notas="HSET por operación; ")
    medir("C", "postgresql_tabla_cache", "actualizar_ultima_lectura", pg_upd, n, "postgres-dw", divisor=len(ops),
          notas="INSERT ... ON CONFLICT DO UPDATE con commit por operación; ")


def hardware(ruta):
    cpu, nuc, ram = "", os.cpu_count(), ""
    try:
        for l in open("/proc/cpuinfo"):
            if l.startswith("model name"):
                cpu = l.split(":", 1)[1].strip()
                break
        for l in open("/proc/meminfo"):
            if l.startswith("MemTotal"):
                ram = f"{int(l.split()[1]) / 1048576:.1f} GB"
                break
    except OSError:
        pass
    info = docker_get("/info") or {}
    txt = [f"Sistema: {platform.platform()}", f"CPU: {cpu}", f"Núcleos lógicos: {nuc}", f"RAM total visible: {ram}",
           f"Docker: memoria asignada = {round(info['MemTotal'] / 1073741824, 1)} GB, CPUs = {info.get('NCPU')}" if info else "Docker: (monte /var/run/docker.sock para ver la memoria asignada)",
           "Anota además los límites (mem_limit) de cada contenedor del docker-compose.yml."]
    open(ruta, "w", encoding="utf-8").write("\n".join(txt) + "\n")
    print("\n".join(txt))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pg-dsn", default=os.environ.get("BENCH_PG_DSN", "host=postgres-dw dbname=dw user=estudiante password=isw623"))
    ap.add_argument("--mongo-uri", default=os.environ.get("MONGO_URI", "mongodb://mongo:27017"))
    ap.add_argument("--redis-host", default=os.environ.get("REDIS_HOST", "redis"))
    ap.add_argument("--datos-bench", default="benchmarks/datos", help="carpeta con consumo_flat.parquet (la dejó preparar.py)")
    ap.add_argument("--averias-n", type=int, default=200000)
    ap.add_argument("--componentes", default="A,B,C")
    ap.add_argument("--corridas", type=int, default=3)
    ap.add_argument("--salida", default="benchmarks/resultados.csv")
    ap.add_argument("--contenedor", action="append", default=[], metavar="SERVICIO=NOMBRE", help="nombre real del contenedor si no es del compose")
    a = ap.parse_args()
    for par in a.contenedor:
        k, v = par.split("=", 1)
        CONTENEDORES[k] = v
    import psycopg2
    import redis
    from pymongo import MongoClient
    pg = psycopg2.connect(a.pg_dsn)
    pg.autocommit = True
    mongo = MongoClient(a.mongo_uri)["bench"]
    r = redis.Redis(host=a.redis_host, decode_responses=True)
    hardware(os.path.join(os.path.dirname(a.salida) or ".", "hardware.txt"))
    comps = a.componentes.upper().split(",")
    if "A" in comps:
        componente_a(a, pg, mongo, a.corridas)
    if "B" in comps:
        componente_b(a, pg, mongo, a.corridas)
    if "C" in comps:
        componente_c(a, pg, r, a.corridas)
    malos = [(c, q, h) for (c, q), h in huellas.items() if len(set(h.values())) > 1]
    for c, q, h in malos:
        print(f"\n  *** RESULTADO DIFERENTE entre motores en {q}: {h}")
        for f in filas:
            if f["consulta"] == q and f["componente"] == COMP[c]:
                f["notas"] += "; RESULTADO DIFERENTE ENTRE MOTORES"
    with open(a.salida, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS)
        w.writeheader()
        w.writerows(filas)
    print(f"\n{len(filas)} filas -> {a.salida}")
    print("RESULTADO:", "LOS MOTORES COINCIDEN EN TODAS LAS CONSULTAS" if not malos else "HAY CONSULTAS CON RESULTADOS DISTINTOS")
    return 1 if malos else 0


if __name__ == "__main__":
    sys.exit(main())
