#!/usr/bin/env python3
"""Ejecuta cada tarjeta de docs/dashboard_consultas.sql contra el DW (como lo hace Metabase) y comprueba que cada título dice la verdad.

Expande los bloques opcionales `[[AND ... {{var}}]]` igual que Metabase: se incluyen solo si hay valor.
Uso: python scripts/probar_consultas.py [--sql docs/dashboard_consultas.sql] [--dsn "host=localhost port=5434 dbname=dw user=u_bi password=bi_isw623"]
"""
import argparse
import re
import sys

ok_global = True


def leer_tarjetas(ruta):
    """-> [{clave, display, titulo, descripcion, sql}] en el orden del archivo."""
    tarjetas, actual = [], None
    for linea in open(ruta, encoding="utf-8"):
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


def expandir(sql, valores):
    """Imita las variables opcionales de Metabase. Devuelve (sql, parámetros) con parámetros posicionales %s."""
    params = []

    def bloque(m):
        cuerpo = m.group(1)
        nombres = re.findall(r"\{\{(\w+)\}\}", cuerpo)
        if all(valores.get(n) is not None for n in nombres):
            for n in nombres:
                params.append(valores[n])
            return re.sub(r"\{\{\w+\}\}", "%s", cuerpo)
        return ""
    out = re.sub(r"\[\[(.*?)\]\]", bloque, sql)
    return out.replace("%", "%%").replace("%%s", "%s"), params


def chk(nombre, real, esperado):
    global ok_global
    bien = real == esperado
    ok_global &= bien
    print(f"    [{'OK   ' if bien else 'FALLA'}] {nombre}: {real}" + ("" if bien else f"  (esperado {esperado})"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sql", default="docs/dashboard_consultas.sql")
    ap.add_argument("--dsn", default="host=localhost port=5434 dbname=dw user=u_bi password=bi_isw623")
    a = ap.parse_args()
    import psycopg2
    con = psycopg2.connect(a.dsn)
    cur = con.cursor()
    tarjetas = leer_tarjetas(a.sql)
    print(f"{len(tarjetas)} tarjetas en {a.sql}")

    def correr(clave, **valores):
        t = next(x for x in tarjetas if x["clave"] == clave)
        sql, p = expandir(t["sql"], valores)
        cur.execute(sql, p)
        return [d[0] for d in cur.description], cur.fetchall()

    print("== Sin filtros: cada tarjeta responde y tiene datos")
    for t in tarjetas:
        cols, filas = correr(t["clave"])
        chk(f"{t['clave']} ({t['display']}): filas", len(filas) > 0, True)

    print("== Pregunta 1 (picos)")
    cols, f = correr("picos")
    semana = {int(h): float(k) for h, tipo, k in f if tipo == "entre semana"}
    finde = {int(h): float(k) for h, tipo, k in f if tipo == "fin de semana"}
    chk("hora pico entre semana", max(semana, key=semana.get), 19)
    chk("entre semana > fin de semana en la hora pico", semana[19] > finde[19], True)
    cols, f = correr("franjas")
    kwh = {}
    for fr, seg, k in f:
        kwh.setdefault(seg, {})[fr] = float(k)
    chk("residencial: franja mayor", max(kwh["residencial"], key=kwh["residencial"].get), "noche")
    chk("comercial: franja mayor", max(kwh["comercial"], key=kwh["comercial"].get), "tarde")
    chk("industrial: casi plano (máx/mín < 1.3)", max(kwh["industrial"].values()) / min(kwh["industrial"].values()) < 1.3, True)
    chk("residencial: la noche pesa ~50 %", 45 <= 100 * kwh["residencial"]["noche"] / sum(kwh["residencial"].values()) <= 55, True)

    print("== Pregunta 2 (pérdidas)")
    cols, f = correr("perdida_zona")
    pct = {z: float(p) for z, p in f}
    chk("zonas > 10 %", sorted(z for z, p in pct.items() if p > 10), ["Pital", "Pocosol"])
    chk("las demás zonas entre 4 y 6 %", all(4 <= p <= 6 for z, p in pct.items() if z not in ("Pital", "Pocosol")), True)
    cols, f = correr("perdida_dia", zona="Pital")
    chk("Pital: primer día > 10 %", str(next(d for d, z, p in f if float(p) > 10)), "2026-10-15")
    chk("Pital: ningún día > 10 % antes del 15-oct", all(float(p) <= 10 for d, z, p in f if str(d) < "2026-10-15"), True)
    chk("Pital: todos los días >= 15-oct superan 10 %", all(float(p) > 10 for d, z, p in f if str(d) >= "2026-10-15"), True)
    cols, f = correr("kpi_perdida", zona="Pocosol")
    chk("Pocosol: KPI entre 11 y 14 %", 11 <= float(f[0][0]) <= 14, True)

    print("== Pregunta 3 (atípicos)")
    cols, f = correr("atipicos")
    chk("clientes marcados", len(f), 10)
    chk("clasificaciones", sorted({r[-1] for r in f}), ["sobreconsumo", "subregistro"])
    cols, f2 = correr("atipicos", zona="Pital")
    chk("filtro zona: solo Pital", {r[2] for r in f2} <= {"Pital"}, True)

    print("== Averías")
    cols, f = correr("averias")
    por_causa = {}
    for causa, tipo, n in f:
        por_causa[causa] = por_causa.get(causa, 0) + int(n)
    total = sum(por_causa.values())
    chk("causa principal", max(por_causa, key=por_causa.get), "lluvia")
    chk("lluvia ~30 %", 28 <= 100 * por_causa["lluvia"] / total <= 32, True)
    chk("lluvia + viento ~ la mitad (48-54 %)", 48 <= 100 * (por_causa["lluvia"] + por_causa["viento"]) / total <= 54, True)

    print("== Facturación")
    cols, f = correr("facturacion")
    cur.execute("SELECT SUM(monto_total_crc) FROM dw.v_facturacion")
    chk("el monto de la tarjeta suma lo facturado (±₡100 por redondeo)", abs(sum(float(r[2]) for r in f) - float(cur.fetchone()[0])) <= 100, True)
    cols, g = correr("facturacion", zona="Pital")
    chk("filtro zona: solo Pital", {r[0] for r in g}, {"Pital"})

    print("== Filtros")
    cols, f = correr("franjas", zona="Pital", desde="2026-10-20", hasta="2026-10-22")
    cols, g = correr("franjas")
    chk("zona+fechas reduce el total", sum(float(r[2]) for r in f) < sum(float(r[2]) for r in g) / 10, True)
    cols, f = correr("averias", zona="Pital", desde="2026-10-01", hasta="2026-10-30")
    cols, g = correr("averias")
    chk("averías de una zona < averías totales", sum(r[2] for r in f) < sum(r[2] for r in g), True)
    cols, f = correr("atipicos", hasta="2026-10-20")
    chk("atípicos con ventana terminada el 20-oct responde", len(f) >= 0, True)

    print("\nRESULTADO:", "TODO CUMPLE" if ok_global else "HAY FALLAS")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
