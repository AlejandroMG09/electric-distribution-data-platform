#!/usr/bin/env python3
"""Recalcula las cifras de docs/hoja_decisiones.md contra el DW y avisa de las que difieran (tolerancia 1 %).

Uso: python scripts/cifras_hoja.py [--dsn "host=localhost port=5434 dbname=dw user=u_bi password=bi_isw623"]
Sale con código 1 si alguna cifra no coincide: en ese caso se corrige la hoja (no el script).
"""
import argparse
import sys

ok_global = True


def comparar(nombre, real, esperado, tol=0.01):
    global ok_global
    real = float(real)
    bien = abs(real - esperado) <= max(abs(esperado) * tol, 0.051)
    ok_global &= bien
    print(f"  [{'OK   ' if bien else 'FALLA'}] {nombre}: {real:g}" + ("" if bien else f"  (hoja: {esperado:g})"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dsn", default="host=localhost port=5434 dbname=dw user=u_bi password=bi_isw623")
    a = ap.parse_args()
    import psycopg2
    cur = psycopg2.connect(a.dsn).cursor()

    def uno(sql):
        cur.execute(sql)
        return cur.fetchone()

    print("== Hallazgo 1: picos")
    base = ("WITH h AS (SELECT fecha_cr, hora_cr, es_fin_semana, SUM(demanda_coincidente_kw) kw FROM dw.v_consumo_zona_hora GROUP BY 1, 2, 3) ")
    comparar("kW a las 19 h entre semana", uno(base + "SELECT AVG(kw) FROM h WHERE hora_cr = 19 AND NOT es_fin_semana")[0], 1301)
    comparar("kW a las 3 h entre semana", uno(base + "SELECT AVG(kw) FROM h WHERE hora_cr = 3 AND NOT es_fin_semana")[0], 501)
    comparar("kW a las 19 h en la ola de calor", uno(base + "SELECT AVG(kw) FROM h WHERE hora_cr = 19 AND fecha_cr IN ('2026-10-12', '2026-10-13')")[0], 1425)
    comparar("kW a las 19 h, día normal entre semana", uno(base + "SELECT AVG(kw) FROM h WHERE hora_cr = 19 AND NOT es_fin_semana AND fecha_cr NOT IN ('2026-10-12', '2026-10-13')")[0], 1289)
    comparar("máximo horario (kW)", uno(base + "SELECT MAX(kw) FROM h")[0], 1444)
    comparar("% de la energía entre 18 y 20 h", uno("SELECT 100.0 * SUM(kwh) FILTER (WHERE hora_cr BETWEEN 18 AND 20) / SUM(kwh) FROM dw.v_consumo_zona_hora")[0], 18.6)
    comparar("% más de kWh en día de ola de calor", uno(
        "WITH d AS (SELECT fecha_cr, SUM(kwh) k FROM dw.v_consumo_zona_hora GROUP BY 1) SELECT 100 * (AVG(k) FILTER (WHERE fecha_cr IN ('2026-10-12', '2026-10-13')) "
        "/ AVG(k) FILTER (WHERE fecha_cr NOT IN ('2026-10-12', '2026-10-13')) - 1) FROM d")[0], 8.6)

    print("== Hallazgo 2: pérdidas")
    pz = {z: (float(p), float(e)) for z, p, e in (lambda c: (c.execute("""SELECT zona, 100 * SUM(kwh_perdida) / SUM(kwh_clientes), SUM(kwh_perdida) - 0.05 * SUM(kwh_clientes)
        FROM dw.v_perdidas_zona_dia GROUP BY 1"""), c.fetchall())[1])(cur)}
    comparar("Pocosol % de pérdida", pz["Pocosol"][0], 12.3)
    comparar("Pocosol exceso sobre 5 % (kWh)", pz["Pocosol"][1], 2255)
    comparar("Pital exceso sobre 5 % (kWh)", pz["Pital"][1], 2475)
    comparar("las otras 6 zonas, mínimo %", min(p for z, (p, e) in pz.items() if z not in ("Pital", "Pocosol")), 4.5)
    comparar("las otras 6 zonas, máximo %", max(p for z, (p, e) in pz.items() if z not in ("Pital", "Pocosol")), 5.7)
    comparar("Pital % antes del 15-oct", uno("SELECT 100 * SUM(kwh_perdida) / SUM(kwh_clientes) FROM dw.v_perdidas_zona_dia WHERE zona = 'Pital' AND fecha_cr < '2026-10-15'")[0], 4.8)
    comparar("Pital % desde el 15-oct", uno("SELECT 100 * SUM(kwh_perdida) / SUM(kwh_clientes) FROM dw.v_perdidas_zona_dia WHERE zona = 'Pital' AND fecha_cr >= '2026-10-15'")[0], 16.3)
    try:
        cur.execute("SELECT SUM(monto_energia_crc) / SUM(kwh_facturados) FROM dw.fact_factura")
        precio = cur.fetchone()[0]
        comparar("precio medio de energía (₡/kWh)", precio, 96.97)
        comparar("exceso total en colones", (pz["Pocosol"][1] + pz["Pital"][1]) * float(precio), 458668, 0.02)
    except Exception:
        print("  [AVISO] u_bi no puede leer fact_factura; para validar el precio medio use --dsn con u_auditor (password=auditor_isw623)")
        cur.connection.rollback()

    print("== Hallazgo 3: atípicos")
    cur.execute("""WITH c AS (SELECT cliente_pseudo, segmento, zona, SUM(kwh) / COUNT(DISTINCT fecha_cr) kwh_dia FROM dw.v_consumo_cliente_dia
        WHERE fecha_cr > (SELECT MAX(fecha_cr) FROM dw.v_consumo_cliente_dia) - 14 GROUP BY 1, 2, 3),
        m AS (SELECT segmento, percentile_cont(0.5) WITHIN GROUP (ORDER BY kwh_dia) med FROM c GROUP BY 1),
        x AS (SELECT c.zona, c.kwh_dia, m.med, c.kwh_dia / m.med r FROM c JOIN m USING (segmento) WHERE c.kwh_dia / m.med > 2.5 OR c.kwh_dia / m.med < 0.2)
        SELECT COUNT(*) FILTER (WHERE r > 2.5), MIN(r) FILTER (WHERE r > 2.5), MAX(r) FILTER (WHERE r > 2.5), SUM(kwh_dia) FILTER (WHERE r > 2.5), SUM(med) FILTER (WHERE r > 2.5),
               COUNT(*) FILTER (WHERE r < 0.2), MIN(r) FILTER (WHERE r < 0.2), MAX(r) FILTER (WHERE r < 0.2), SUM(kwh_dia) FILTER (WHERE r < 0.2), SUM(med) FILTER (WHERE r < 0.2),
               COUNT(*) FILTER (WHERE r < 0.2 AND zona = 'Pital') FROM x""")
    n1, a1, b1, k1, m1, n2, a2, b2, k2, m2, pit = cur.fetchone()
    comparar("clientes en sobreconsumo", n1, 7); comparar("razón mínima sobreconsumo", a1, 2.97); comparar("razón máxima sobreconsumo", b1, 4.00)
    comparar("kWh/día de los 7", k1, 239.4); comparar("kWh/día típicos de los 7", m1, 71.8)
    comparar("clientes en subregistro", n2, 3); comparar("razón mínima subregistro", a2, 0.03); comparar("razón máxima subregistro", b2, 0.07)
    comparar("kWh/día de los 3", k2, 1.6, 0.05); comparar("kWh/día típicos de los 3", m2, 30.8); comparar("de los 3, cuántos están en Pital", pit, 3)

    print("== Hallazgo 4: averías")
    comparar("averías", uno("SELECT SUM(averias) FROM dw.v_averias_zona")[0], 233)
    comparar("clientes afectados", uno("SELECT SUM(clientes_afectados) FROM dw.v_averias_zona")[0], 2178)
    comparar("duración media (min)", uno("SELECT AVG(duracion_media_min) FROM dw.v_averias_zona")[0], 113, 0.03)
    cur.execute("SELECT causa, SUM(averias), SUM(clientes_afectados * duracion_media_min) / NULLIF(SUM(clientes_afectados), 0) FROM dw.v_averias_zona GROUP BY 1")
    ca = {c: (float(n), float(d)) for c, n, d in cur.fetchall()}
    comparar("averías por lluvia", ca["lluvia"][0], 70); comparar("averías por viento", ca["viento"][0], 49)
    comparar("duración ponderada, desconocida (min)", ca["desconocida"][1], 132, 0.03); comparar("duración ponderada, viento (min)", ca["viento"][1], 84, 0.03)
    cur.execute("SELECT zona, SUM(averias) FROM dw.v_averias_zona GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
    top = cur.fetchall()
    comparar("La Fortuna (mayor número de averías)", [n for z, n in top if z == "La Fortuna"][0] if any(z == "La Fortuna" for z, n in top) else 0, 57)

    print("\nRESULTADO:", "TODAS LAS CIFRAS COINCIDEN" if ok_global else "HAY CIFRAS QUE NO COINCIDEN: corrija docs/hoja_decisiones.md")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
