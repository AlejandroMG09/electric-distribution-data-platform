#!/usr/bin/env python3
"""Crea en Metabase (por API) la conexión al DW, 8 tarjetas SQL y el dashboard con 3 filtros. Basado en el script del Lab 8.

Las consultas salen de docs/dashboard_consultas.sql (marcadores @tarjeta/@display/@titulo/@descripcion); aquí solo se define
cómo se dibuja cada una y dónde va. Solo biblioteca estándar.

  python metabase/crear_dashboard.py setup   <correo> <clave>   # primera vez o para recrear (borra lo creado antes por este script)
  python metabase/crear_dashboard.py exportar <correo> <clave>  # guarda metabase/dashboard_export.json 

Variables: METABASE_URL (http://localhost:3000), DW_HOST (postgres-dw), DW_PORT (5432), DW_USER (u_bi), DW_PASSWORD (bi_isw623).
Metabase se conecta al DW con u_bi: solo ve vistas y el cubo, no las tablas de hechos.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

MB = os.environ.get("METABASE_URL", "http://localhost:3000").rstrip("/") + "/api"
AQUI = os.path.dirname(os.path.abspath(__file__))
SQL = os.path.join(AQUI, "..", "docs", "dashboard_consultas.sql")
ESTADO = os.path.join(AQUI, "metabase_ids.json")
ZONAS = ["Aguas Zarcas", "Cutris", "Florencia", "La Fortuna", "Pital", "Pocosol", "Quesada", "Venecia"]

# filtros del dashboard: (id, nombre visible, slug = nombre de la variable en el SQL, tipo del parámetro, tipo de la variable)
FILTROS = [("p_zona", "Zona", "zona", "string/=", "text"),
           ("p_desde", "Desde", "desde", "date/single", "date"),
           ("p_hasta", "Hasta", "hasta", "date/single", "date")]

# cómo se dibuja cada tarjeta: (visualization_settings, (ancho, alto, columna, fila)) en una cuadrícula de 24 columnas
DISENO = {
    "kpi_perdida": ({"scalar.suffix": " %"}, (6, 8, 0, 0)),
    "perdida_zona": ({"graph.dimensions": ["zona"], "graph.metrics": ["pct_perdida"], "graph.show_values": True,
                      "graph.show_goal": True, "graph.goal_value": 10, "graph.goal_label": "Umbral 10 %",
                      "graph.y_axis.title_text": "Pérdida (%)"}, (9, 8, 6, 0)),
    "perdida_dia": ({"graph.dimensions": ["fecha_cr", "zona"], "graph.metrics": ["pct_perdida"], "graph.show_goal": True,
                     "graph.goal_value": 10, "graph.goal_label": "Umbral 10 %", "graph.y_axis.title_text": "Pérdida (%)"}, (9, 8, 15, 0)),
    "picos": ({"graph.dimensions": ["hora_cr", "tipo_dia"], "graph.metrics": ["demanda_kw"], "graph.x_axis.title_text": "Hora (Costa Rica)",
               "graph.y_axis.title_text": "Demanda coincidente media (kW)"}, (12, 8, 0, 8)),
    "franjas": ({"graph.dimensions": ["franja", "segmento"], "graph.metrics": ["kwh"], "stackable.stack_type": "stacked",
                 "graph.x_axis.title_text": "Franja (hora CR)", "graph.y_axis.title_text": "kWh"}, (12, 8, 12, 8)),
    "atipicos": ({}, (14, 9, 0, 16)),
    "averias": ({"graph.dimensions": ["causa", "tipo"], "graph.metrics": ["averias"], "stackable.stack_type": "stacked",
                 "graph.y_axis.title_text": "Averías"}, (10, 9, 14, 16)),
    "facturacion": ({"graph.dimensions": ["zona", "tarifa"], "graph.metrics": ["monto_crc"], "stackable.stack_type": "stacked",
                     "graph.y_axis.title_text": "Monto facturado (₡)"}, (24, 8, 0, 25)),
}


def call(method, path, body=None, sid=None):
    h = {"Content-Type": "application/json"}
    if sid:
        h["X-Metabase-Session"] = sid
    req = urllib.request.Request(MB + path, method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        r = urllib.request.urlopen(req, timeout=120).read().decode()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode()[:600]}")
    return json.loads(r) if r else None


def leer_tarjetas():
    """Mismo formato que scripts/probar_consultas.py: [{clave, display, titulo, descripcion, sql}]."""
    tarjetas, actual = [], None
    for linea in open(SQL, encoding="utf-8"):
        m = re.match(r"-- @(\w+)\s*(.*)$", linea.rstrip("\n"))
        if m and m.group(1) == "tarjeta":
            actual = {"clave": m.group(2).strip(), "sql": []}
            tarjetas.append(actual)
        elif m and actual is not None and not actual["sql"]:
            actual[m.group(1)] = m.group(2).strip()
        elif actual is not None and not linea.startswith("--"):
            actual["sql"].append(linea)
    for t in tarjetas:
        t["sql"] = "".join(t["sql"]).strip().rstrip(";")
    return tarjetas


def variables_de(sql):
    """Variables {{x}} usadas por la consulta -> definiciones de template-tags."""
    tags = {}
    for _, visible, slug, _, tipo in FILTROS:
        if "{{%s}}" % slug in sql:
            tags[slug] = {"id": "t-" + slug, "name": slug, "display-name": visible, "type": tipo}
    return tags


def login(email, pw):
    return call("POST", "/session", {"username": email, "password": pw})["id"]


def limpiar(sid):
    """Borra lo que creó una ejecución anterior (para poder repetir setup sin duplicar)."""
    if not os.path.exists(ESTADO):
        return
    viejo = json.load(open(ESTADO))
    if viejo.get("dashboard"):
        try:
            call("DELETE", f"/dashboard/{viejo['dashboard']}", sid=sid)
        except RuntimeError:
            pass
    for cid in viejo.get("cards", {}).values():
        try:
            call("PUT", f"/card/{cid}", {"archived": True}, sid=sid)
        except RuntimeError:
            pass


def setup(email, pw):
    props = call("GET", "/session/properties")
    if not props.get("has-user-setup"):
        call("POST", "/setup", {"token": props["setup-token"],
                                "user": {"email": email, "password": pw, "first_name": "Admin", "last_name": "ISW623", "site_name": "ISW-623 G10"},
                                "prefs": {"site_name": "ISW-623 G10", "site_locale": "es", "allow_tracking": False}})
    sid = login(email, pw)
    limpiar(sid)
    detalles = {"host": os.environ.get("DW_HOST", "postgres-dw"), "port": int(os.environ.get("DW_PORT", "5432")), "dbname": "dw",
                "user": os.environ.get("DW_USER", "u_bi"), "password": os.environ.get("DW_PASSWORD", "bi_isw623"), "ssl": False}
    dbs = [d for d in call("GET", "/database", sid=sid)["data"] if d["engine"] == "postgres" and d["name"] == "DW Distribución eléctrica"]
    if dbs:
        db = dbs[0]["id"]
    else:
        db = call("POST", "/database", {"engine": "postgres", "name": "DW Distribución eléctrica", "details": detalles}, sid=sid)["id"]
    ids = {"db": db, "cards": {}}
    tarjetas = leer_tarjetas()
    for t in tarjetas:
        vis, _ = DISENO[t["clave"]]
        card = call("POST", "/card", {"name": t["titulo"], "description": t.get("descripcion"), "display": t["display"],
                                      "visualization_settings": vis,
                                      "dataset_query": {"type": "native", "database": db,
                                                        "native": {"query": t["sql"], "template-tags": variables_de(t["sql"])}}}, sid=sid)
        ids["cards"][t["clave"]] = card["id"]
    dash = call("POST", "/dashboard", {"name": "Distribución eléctrica — San Carlos",
                                       "description": "ISW-623 Grupo 10: picos de demanda, pérdidas por zona y clientes atípicos"}, sid=sid)
    ids["dashboard"] = dash["id"]
    params = []
    for pid, nombre, slug, tipo, _ in FILTROS:
        p = {"id": pid, "name": nombre, "slug": slug, "type": tipo, "sectionId": "date" if tipo.startswith("date") else "string"}
        if slug == "zona":
            p.update({"values_source_type": "static-list", "values_source_config": {"values": ZONAS}})
        params.append(p)
    dcs = []
    for n, t in enumerate(tarjetas):
        _, (sx, sy, col, row) = DISENO[t["clave"]]
        cid = ids["cards"][t["clave"]]
        maps = [{"parameter_id": pid, "card_id": cid, "target": ["variable", ["template-tag", slug]]}
                for pid, _, slug, _, _ in FILTROS if "{{%s}}" % slug in t["sql"]]
        dcs.append({"id": -(n + 1), "card_id": cid, "row": row, "col": col, "size_x": sx, "size_y": sy,
                    "parameter_mappings": maps, "visualization_settings": {}})
    call("PUT", f"/dashboard/{dash['id']}", {"dashcards": dcs, "parameters": params}, sid=sid)
    json.dump(ids, open(ESTADO, "w"), indent=2)
    print(json.dumps(ids, indent=2))
    print(f"\nListo: {MB.replace('/api', '')}/dashboard/{dash['id']}")


def exportar(email, pw):
    sid = login(email, pw)
    ids = json.load(open(ESTADO))
    salida = {"dashboard": call("GET", f"/dashboard/{ids['dashboard']}", sid=sid),
              "tarjetas": {k: call("GET", f"/card/{v}", sid=sid) for k, v in ids["cards"].items()}}
    ruta = os.path.join(AQUI, "dashboard_export.json")
    json.dump(salida, open(ruta, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print("Guardado", ruta)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("setup", "exportar"):
        sys.exit(__doc__)
    {"setup": setup, "exportar": exportar}[sys.argv[1]](sys.argv[2], sys.argv[3])
