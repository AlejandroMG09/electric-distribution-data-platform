"""Crea por API los flujos de NiFi hacia raw (un process group por fuente). Idempotente por nombre de grupo.

Uso:  python scripts/nifi_flujos.py [--recrear] [--iniciar] [--exportar]   (--exportar guarda cada flujo en nifi/*.json)
Rutas: s3://datalake/raw/<carpeta>/dt=AAAA-MM-DD/<entidad>_<AAAAMMDD_HHMMSS>.<ext>
"""
import json, os, re, ssl, sys, time, urllib.parse, urllib.request, urllib.error

BASE = os.environ.get("NIFI_URL", "https://localhost:8443") + "/nifi-api"
CTX = ssl._create_unverified_context()
TABLAS = ["zonas", "tarifas", "clientes", "medidores", "facturas"]
KEY = "raw/{carpeta}/dt=${{now():format('yyyy-MM-dd')}}/{entidad}_${{now():format('yyyyMMdd_HHmmss')}}_${{UUID():substring(0,8)}}.{ext}"


def _token():
    d = urllib.parse.urlencode({"username": "admin", "password": "nifiPass12345"}).encode()
    return urllib.request.urlopen(urllib.request.Request(BASE + "/access/token", data=d, method="POST"), context=CTX).read().decode()


TOK = None


def call(method, path, body=None):
    global TOK
    TOK = TOK or _token()
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + TOK, "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req, context=CTX).read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode()}")
    return json.loads(r) if r else None


_bundles = {}


def bundle(kind, typ):
    if not _bundles:
        for k, p, f in (("processor", "/flow/processor-types", "processorTypes"), ("cs", "/flow/controller-service-types", "controllerServiceTypes")):
            for t in call("GET", p)[f]:
                _bundles[(k, t["type"])] = t["bundle"]
    return _bundles[(kind, typ)]


class Grupo:
    def __init__(self, nombre, i):
        root = call("GET", "/flow/process-groups/root")["processGroupFlow"]["id"]
        self.id = call("POST", f"/process-groups/{root}/process-groups", {
            "revision": {"version": 0},
            "component": {"name": nombre, "position": {"x": 450 * (i % 4), "y": 260 * (i // 4)}}})["id"]
        self.n = 0

    def cs(self, nombre, typ, props, habilitar=True):
        e = call("POST", f"/process-groups/{self.id}/controller-services", {
            "revision": {"version": 0},
            "component": {"name": nombre, "type": typ, "bundle": bundle("cs", typ), "properties": props}})
        if habilitar:
            self.habilitar(e["id"])
        return e

    def habilitar(self, cid):
        for _ in range(20):
            e = call("GET", f"/controller-services/{cid}")
            if e["component"]["validationStatus"] == "VALID":
                break
            time.sleep(1)
        call("PUT", f"/controller-services/{cid}/run-status", {"revision": e["revision"], "state": "ENABLED"})

    def proc(self, nombre, typ, props, term=(), sched=None, strategy=None):
        self.n += 1
        cfg = {"properties": props, "autoTerminatedRelationships": list(term)}
        if sched:
            cfg["schedulingPeriod"] = sched
        if strategy:
            cfg["schedulingStrategy"] = strategy
        return call("POST", f"/process-groups/{self.id}/processors", {
            "revision": {"version": 0},
            "component": {"name": nombre, "type": typ, "bundle": bundle("processor", typ),
                          "position": {"x": 0, "y": 220 * self.n}, "config": cfg}})

    def conectar(self, a, b, rels, bends=None):
        comp = {"source": {"id": a["id"], "groupId": self.id, "type": "PROCESSOR"},
                "destination": {"id": b["id"], "groupId": self.id, "type": "PROCESSOR"},
                "selectedRelationships": rels}
        if bends:
            comp["bends"] = bends
        call("POST", f"/process-groups/{self.id}/connections", {"revision": {"version": 0}, "component": comp})

    def terminar_extras(self, p, mantener=("success",)):
        e = call("GET", f"/processors/{p['id']}")
        extra = [r["name"] for r in e["component"]["relationships"] if r["name"] not in mantener]
        e["component"]["config"]["autoTerminatedRelationships"] = extra
        call("PUT", f"/processors/{p['id']}", {"revision": e["revision"], "component": {"id": p["id"], "config": {"autoTerminatedRelationships": extra}}})

    def reintento(self, p):
        self.conectar(p, p, ["failure"], bends=[{"x": 400, "y": 220 * self.n}, {"x": 400, "y": 220 * self.n + 90}])

    def put_s3(self, aws, carpeta, entidad, ext, ctype):
        upd = self.proc("UpdateAttribute - clave raw", "org.apache.nifi.processors.attributes.UpdateAttribute",
                        {"s3key": KEY.format(carpeta=carpeta, entidad=entidad, ext=ext)})
        put = self.proc("PutS3Object - MinIO raw", "org.apache.nifi.processors.aws.s3.PutS3Object",
                        {"Bucket": "datalake", "Object Key": "${s3key}", "Region": "us-east-1",
                         "AWS Credentials Provider service": aws["id"], "Endpoint Override URL": "http://minio:9000",
                         "use-path-style-access": "true", "Content Type": ctype}, term=["success"])
        self.conectar(upd, put, ["success"])
        self.reintento(put)
        return upd

    def iniciar(self):
        call("PUT", f"/flow/process-groups/{self.id}", {"id": self.id, "state": "RUNNING"})


def aws_cs(g):
    return g.cs("MinIO lakeadmin", "org.apache.nifi.processors.aws.credentials.provider.service.AWSCredentialsProviderControllerService",
                {"Access Key": "lakeadmin", "Secret Key": "lakepass123"})


def flujo_postgres(tabla, i):
    g = Grupo(f"PG {tabla} -> raw", i)
    aws = aws_cs(g)
    pool = g.cs(f"postgres-fuente ({tabla})", "org.apache.nifi.dbcp.DBCPConnectionPool", {
        "Database Connection URL": "jdbc:postgresql://postgres-fuente:5432/fuente",
        "Database Driver Class Name": "org.postgresql.Driver",
        "database-driver-locations": "/opt/nifi/drivers/postgresql-42.7.4.jar",
        "Database User": "estudiante", "Password": "isw623"})
    w = g.cs("JSON writer", "org.apache.nifi.json.JsonRecordSetWriter", {"Schema Write Strategy": "no-schema", "output-grouping": "output-array"})
    q = g.proc(f"QueryDatabaseTableRecord - {tabla}", "org.apache.nifi.processors.standard.QueryDatabaseTableRecord",
               {"Database Connection Pooling Service": pool["id"], "Table Name": tabla,
                "Maximum-value Columns": "fecha_modificacion", "qdbtr-record-writer": w["id"], "Initial Load Strategy": "Start at Beginning"},
               sched="30 sec")
    g.terminar_extras(q)
    upd = g.put_s3(aws, f"postgres_{tabla}", tabla, "json", "application/json")
    g.conectar(q, upd, ["success"])
    return g


def flujo_mongo(i):
    g = Grupo("Mongo averias -> raw", i)
    aws = aws_cs(g)
    m = g.cs("MongoDB electrica", "org.apache.nifi.mongodb.MongoDBControllerService", {"mongo-uri": "mongodb://mongo:27017"})
    q = g.proc("GetMongo - averias", "org.apache.nifi.processors.mongodb.GetMongo",
               {"mongo-client-service": m["id"], "Mongo Database Name": "electrica", "Mongo Collection Name": "averias",
                "Query": "{}", "json-type": "Standard", "results-per-flowfile": "1000000"},
               sched="1 hour")
    g.terminar_extras(q)
    upd = g.put_s3(aws, "mongo_averias", "averias", "json", "application/json")
    g.conectar(q, upd, ["success"])
    return g


def flujo_csv(i):
    g = Grupo("CSV clima y tarifas -> raw", i)
    aws = aws_cs(g)
    for carpeta, patron, ent in (("csv_clima", "clima_diario.csv", "clima"), ("csv_tarifas", "tarifas_vigentes.csv", "tarifas")):
        lst = g.proc(f"ListFile - {ent}", "org.apache.nifi.processors.standard.ListFile",
                     {"Input Directory": "/data/entrada", "File Filter": patron}, sched="60 sec")
        fet = g.proc(f"FetchFile - {ent}", "org.apache.nifi.processors.standard.FetchFile", {},
                     term=["not.found", "permission.denied", "failure"])
        g.terminar_extras(lst)
        g.conectar(lst, fet, ["success"])
        upd = g.put_s3(aws, carpeta, ent, "csv", "text/csv")
        g.conectar(fet, upd, ["success"])
    return g


def flujo_kafka(i):
    g = Grupo("Kafka lecturas -> raw", i)
    aws = aws_cs(g)
    k = g.cs("Kafka (kafka:9092)", "org.apache.nifi.kafka.service.Kafka3ConnectionService", {"bootstrap.servers": "kafka:9092"})
    c = g.proc("ConsumeKafka - lecturas_medidores", "org.apache.nifi.kafka.processors.ConsumeKafka",
               {"Kafka Connection Service": k["id"], "Topics": "lecturas_medidores", "Group ID": "nifi-raw",
                "auto.offset.reset": "earliest", "Processing Strategy": "FLOW_FILE"})
    g.terminar_extras(c)
    m = g.proc("MergeContent - micro-lotes", "org.apache.nifi.processors.standard.MergeContent",
               {"Merge Format": "Binary Concatenation", "Delimiter Strategy": "Text", "Demarcator File": "\n",
                "Minimum Number of Entries": "1000", "Maximum Number of Entries": "1000", "Max Bin Age": "30 sec"},
               term=["original", "failure"])
    g.conectar(c, m, ["success"])
    upd = g.put_s3(aws, "kafka_lecturas", "lecturas", "jsonl", "application/x-ndjson")
    g.conectar(m, upd, ["merged"])
    return g


def exportar():
    """Descarga la definición de cada process group (sin contraseñas: NiFi no exporta propiedades sensibles)."""
    global TOK
    TOK = TOK or _token()
    destino = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "nifi")
    os.makedirs(destino, exist_ok=True)
    for pg in call("GET", "/flow/process-groups/root")["processGroupFlow"]["flow"]["processGroups"]:
        nombre = pg["component"]["name"]
        req = urllib.request.Request(f"{BASE}/process-groups/{pg['id']}/download", headers={"Authorization": "Bearer " + TOK})
        datos = urllib.request.urlopen(req, context=CTX).read()
        arch = re.sub(r"[^a-z0-9]+", "_", nombre.lower().replace("->", "a")).strip("_") + ".json"
        open(os.path.join(destino, arch), "wb").write(datos)
        print("exportado:", arch, len(datos), "bytes")


def main():
    if "--exportar" in sys.argv and len(sys.argv) == 2:
        return exportar()
    recrear = "--recrear" in sys.argv
    root = call("GET", "/flow/process-groups/root")["processGroupFlow"]
    existentes = {pg["component"]["name"]: pg for pg in root["flow"]["processGroups"]}
    plan = [(f"PG {t} -> raw", (lambda t=t: lambda i: flujo_postgres(t, i))()) for t in TABLAS]
    plan += [("Mongo averias -> raw", flujo_mongo), ("CSV clima y tarifas -> raw", flujo_csv), ("Kafka lecturas -> raw", flujo_kafka)]
    creados = []
    for i, (nombre, fn) in enumerate(plan):
        if nombre in existentes:
            if not recrear:
                print("ya existe:", nombre); continue
            pg = existentes[nombre]
            call("PUT", f"/flow/process-groups/{pg['id']}", {"id": pg["id"], "state": "STOPPED"})
            call("PUT", f"/flow/process-groups/{pg['id']}/controller-services", {"id": pg["id"], "state": "DISABLED"})
            time.sleep(2)
            call("DELETE", f"/process-groups/{pg['id']}?version={pg['revision']['version']}")
        g = fn(i)  # cuadrícula de 4 columnas en el lienzo
        creados.append((nombre, g))
        print("creado:", nombre)
    if "--iniciar" in sys.argv:
        for _, g in creados:
            g.iniciar()
        print("flujos iniciados")
    if "--exportar" in sys.argv:
        exportar()


if __name__ == "__main__":
    main()
