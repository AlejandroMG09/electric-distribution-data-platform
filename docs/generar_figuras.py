"""Genera las figuras del informe (docs/informe_img/*.png) desde los CSV de docs/_datos_figuras/ y benchmarks/resultados.csv.
Uso: python docs/generar_figuras.py
"""
import csv, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

AQUI = os.path.dirname(os.path.abspath(__file__))
D = lambda n: os.path.join(AQUI, "_datos_figuras", n)
OUT = os.path.join(AQUI, "informe_img"); os.makedirs(OUT, exist_ok=True)
AZUL, NARANJA, GRIS, VERDE, ROJO = "#1F4E79", "#D9822B", "#8A8F98", "#3B8E5A", "#B23A48"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def leer(n):
    with open(D(n), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def guardar(nombre):
    plt.tight_layout(); plt.savefig(os.path.join(OUT, nombre), dpi=170); plt.close()


def caja(ax, x, y, w, h, texto, color=AZUL, tc="white", fs=8.5):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", fc=color, ec="none", zorder=3))
    ax.text(x + w / 2, y + h / 2, texto, ha="center", va="center", color=tc, fontsize=fs, linespacing=1.25, zorder=4)


def flecha(ax, x1, y1, x2, y2):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="-|>", color=GRIS, lw=1.4))


def arquitectura():
    fig, ax = plt.subplots(figsize=(10, 5.2)); ax.set_xlim(0, 10); ax.set_ylim(0, 5.2); ax.axis("off")
    fuentes = [("PostgreSQL\n5 tablas", 4.2), ("MongoDB\naverías", 3.3), ("CSV\nclima y tarifas", 2.4), ("Kafka\nlecturas 15 min", 1.5)]
    for t, y in fuentes:
        caja(ax, 0.1, y, 1.7, 0.7, t, GRIS)
        flecha(ax, 1.8, y + 0.35, 2.55, 2.95)
    caja(ax, 2.6, 2.4, 1.5, 1.1, "Apache NiFi\n8 flujos", AZUL)
    caja(ax, 4.5, 2.4, 1.6, 1.1, "MinIO\nraw → curated\n/ rejected", NARANJA, "black")
    caja(ax, 6.5, 2.4, 1.5, 1.1, "PostgreSQL DW\nestrella + cubo", AZUL)
    caja(ax, 8.4, 2.4, 1.5, 1.1, "Metabase\n8 tarjetas\n3 filtros", VERDE)
    flecha(ax, 4.1, 2.95, 4.5, 2.95); flecha(ax, 6.1, 2.95, 6.5, 2.95); flecha(ax, 8.0, 2.95, 8.4, 2.95)
    caja(ax, 4.5, 0.7, 1.6, 0.8, "Calidad (DuckDB)\n9 reglas", GRIS)
    flecha(ax, 5.15, 2.4, 5.15, 1.5); flecha(ax, 5.45, 1.5, 5.45, 2.4)
    caja(ax, 6.5, 0.7, 1.5, 0.8, "Airflow DAG\n4 tareas + 1 opcional", GRIS)
    flecha(ax, 7.25, 1.5, 7.25, 2.4)
    caja(ax, 2.6, 0.7, 1.5, 0.8, "Redis\núltima lectura", GRIS)
    flecha(ax, 1.8, 1.6, 2.6, 1.15)
    ax.text(3.35, 0.5, "consumidor a demanda", ha="center", fontsize=7.5, color="#555")
    ax.text(5, 4.9, "Fuentes → ingesta → lago de datos → almacén dimensional → decisión", ha="center", fontsize=10, color="#333")
    guardar("f01_arquitectura.png")


def estrella():
    fig, ax = plt.subplots(figsize=(9, 5.8)); ax.set_xlim(0, 9); ax.set_ylim(0, 5.8); ax.axis("off")
    dims = {"t": ("dim_tiempo\n2 232 horas", 4.4), "z": ("dim_zona\n8 zonas", 3.1),
            "c": ("dim_cliente\n500 (seudónimo)", 1.8), "f": ("dim_tarifa (SCD2)\n6 versiones", 0.5)}
    hechos = [("fact_consumo_hora · 360 000 filas\ngrano: cliente × hora\nkWh aditiva · demanda_max_kw NO aditiva", 4.35, "tzcf", AZUL),
              ("fact_factura · 1 984 filas\ngrano: una factura", 3.05, "tzcf", VERDE),
              ("fact_energia_zona_hora · 5 760 filas\ngrano: zona × hora (pérdidas)", 1.75, "tz", NARANJA),
              ("fact_averia · 233 filas\ngrano: una avería", 0.45, "tz", ROJO)]
    for texto, y in dims.values():
        caja(ax, 0.2, y, 2.0, 0.9, texto, GRIS, fs=9)
    for i, (texto, y, usa, color) in enumerate(hechos):
        caja(ax, 5.4, y, 3.4, 1.0, texto, color, "black" if color == NARANJA else "white", 8)
        for d in usa:
            ax.plot([2.2, 5.4], [dims[d][1] + 0.62 - 0.12 * i, y + 0.5], color=color, lw=1.3, zorder=1)
    ax.text(1.2, 5.55, "Dimensiones", ha="center", fontsize=10, color="#333")
    ax.text(7.1, 5.55, "Hechos", ha="center", fontsize=10, color="#333")
    guardar("f02_estrella.png")


def horas():
    r = leer("horas.csv"); h = [int(x["hora_cr"]) for x in r]; k = [float(x["kwh"]) for x in r]
    fig, ax = plt.subplots(figsize=(8.5, 3.8))
    ax.bar(h, k, color=[NARANJA if 18 <= x <= 20 else AZUL for x in h])
    ax.set_xlabel("Hora del día (Costa Rica)"); ax.set_ylabel("kWh promedio por hora (entre semana)"); ax.set_xticks(range(0, 24, 2))
    ax.annotate("pico 19 h", xy=(19, max(k)), xytext=(14, max(k) * 0.97), arrowprops=dict(arrowstyle="->", color=GRIS))
    guardar("f03_picos.png")


def perdida_zona():
    r = leer("perdida_zona.csv")
    fig, ax = plt.subplots(figsize=(8.5, 3.8))
    ax.bar([x["zona"] for x in r], [float(x["pct"]) for x in r], color=[ROJO if float(x["pct"]) > 10 else AZUL for x in r])
    ax.axhline(10, ls="--", color=GRIS); ax.text(7.45, 10.3, "umbral 10 %", ha="right", color="#555", fontsize=9)
    ax.set_ylabel("Pérdida sobre lo registrado (%)"); plt.setp(ax.get_xticklabels(), rotation=25, ha="right")
    guardar("f04_perdida_zona.png")


def perdida_dia():
    r = leer("perdida_dia.csv"); fechas = sorted({x["fecha_cr"] for x in r}); idx = {f: i for i, f in enumerate(fechas)}
    fig, ax = plt.subplots(figsize=(8.5, 3.8))
    for z, c, lw in (("Pital", ROJO, 2.2), ("Pocosol", NARANJA, 2.2)):
        s = sorted((x for x in r if x["zona"] == z), key=lambda x: x["fecha_cr"])
        ax.plot([idx[x["fecha_cr"]] for x in s], [float(x["pct"]) for x in s], color=c, lw=lw, label=z)
    otras = {}
    for x in r:
        if x["zona"] not in ("Pital", "Pocosol"):
            otras.setdefault(x["fecha_cr"], []).append(float(x["pct"]))
    ax.plot([idx[f] for f in fechas], [sum(otras[f]) / len(otras[f]) for f in fechas], color=GRIS, lw=1.6, label="promedio de las otras 6 zonas")
    ax.axhline(10, ls="--", color=GRIS, lw=0.8)
    ax.set_xticks(range(0, len(fechas), 5)); ax.set_xticklabels([fechas[i][5:] for i in range(0, len(fechas), 5)])
    ax.set_xlabel("Fecha (octubre 2026, mes-día)"); ax.set_ylabel("Pérdida diaria (%)"); ax.legend(frameon=False)
    guardar("f05_perdida_dia.png")


def atipicos():
    r = leer("atipicos.csv")
    fig, ax = plt.subplots(figsize=(8.5, 3.8))
    ax.barh(range(len(r)), [float(x["razon_vs_segmento"]) for x in r], color=[NARANJA if x["clasificacion"] == "sobreconsumo" else ROJO for x in r])
    ax.set_yticks(range(len(r))); ax.set_yticklabels([f"{x['cliente_pseudo'][:6]}… {x['zona']}" for x in r], fontsize=8); ax.invert_yaxis()
    ax.axvline(1, color=GRIS, lw=1); ax.set_xlabel("Consumo diario ÷ mediana del segmento (1 = típico)")
    guardar("f06_atipicos.png")


def benchmarks():
    filas = list(csv.DictReader(open(os.path.join(AQUI, "..", "benchmarks", "resultados.csv"), encoding="utf-8")))
    sel = [f for f in filas if f["componente"].startswith("A") and f["consulta"] == "kwh_por_zona_y_franja" and f["motor"] in ("postgresql_directo", "postgresql_vista_mat", "duckdb_parquet", "mongodb")]
    etq = {"postgresql_directo": "PostgreSQL\ndirecto", "postgresql_vista_mat": "PostgreSQL\nvista mat.", "duckdb_parquet": "DuckDB\nParquet", "mongodb": "MongoDB"}
    fig, ax = plt.subplots(figsize=(8, 3.8))
    v = [float(f["mediana_ms"]) for f in sel]
    ax.bar([etq[f["motor"]] for f in sel], v, color=[AZUL, VERDE, NARANJA, GRIS]); ax.set_yscale("log")
    for i, x in enumerate(v):
        ax.text(i, x * 1.15, f"{x:.2f} ms", ha="center", fontsize=9)
    ax.set_ylabel("Mediana de 3 corridas (ms, escala log)")
    guardar("f07_benchmark_cubo.png")


def calidad():
    reglas = [("RC-02 duplicado", 7200), ("RC-04 voltaje/kWh (marca)", 5040), ("RC-01 kWh inválido", 2880), ("RC-03 medidor inexistente", 720),
              ("RC-05 segmento (corrige)", 25), ("RC-07 monto no cuadra (marca)", 20), ("RC-06 factura inconsistente", 16),
              ("RC-08 avería inválida", 7), ("RC-09 clima", 4)]
    fig, ax = plt.subplots(figsize=(8.5, 3.9))
    ax.barh([r[0] for r in reglas], [r[1] for r in reglas], color=AZUL); ax.invert_yaxis(); ax.set_xscale("log")
    for i, r in enumerate(reglas):
        ax.text(r[1] * 1.1, i, f"{r[1]:,}".replace(",", " "), va="center", fontsize=8.5)
    ax.set_xlabel("Registros afectados (escala log)")
    guardar("f08_calidad.png")


if __name__ == "__main__":
    for f in (arquitectura, estrella, horas, perdida_zona, perdida_dia, atipicos, benchmarks, calidad):
        f()
    print("figuras en", OUT)
