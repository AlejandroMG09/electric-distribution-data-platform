#!/usr/bin/env python3
"""Verifica el DW cargado contra datos/verdad_terreno.json: estructura, SCD2, medidas, cubo y las 3 preguntas del caso.

Uso: python scripts/verificar_dw.py [--datos datos] [--dsn "host=localhost port=5434 dbname=dw user=estudiante password=isw623"]
(dentro del contenedor tools: --dsn "host=postgres-dw dbname=dw user=estudiante password=isw623")
"""
import argparse
import json
import sys

ok_global = True


def chk(nombre, real, esperado):
    global ok_global
    bien = real == esperado
    ok_global &= bien
    print(f"  [{'OK   ' if bien else 'FALLA'}] {nombre}: {real}" + ("" if bien else f"  (esperado {esperado})"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--datos", default="datos")
    ap.add_argument("--dsn", default="host=localhost port=5434 dbname=dw user=estudiante password=isw623")
    a = ap.parse_args()
    import psycopg2
    v = json.load(open(f"{a.datos}/verdad_terreno.json", encoding="utf-8"))
    con = psycopg2.connect(a.dsn)
    cur = con.cursor()
    q1 = lambda sql: (cur.execute(sql), cur.fetchone()[0])[1]
    qa = lambda sql: (cur.execute(sql), cur.fetchall())[1]
    esp, cnt = v["esperado_calidad"], v["conteos"]

    print("== Estructura y conteos")
    chk("dim_zona", q1("SELECT count(*) FROM dw.dim_zona"), 8)
    chk("dim_cliente", q1("SELECT count(*) FROM dw.dim_cliente"), cnt["clientes"])
    chk("dim_tarifa (SCD2: 3 códigos x 2 vigencias)", q1("SELECT count(*) FROM dw.dim_tarifa"), 6)
    chk("dim_tarifa vigentes (hasta IS NULL)", q1("SELECT count(*) FROM dw.dim_tarifa WHERE es_vigente"), 3)
    chk("fact_consumo_hora = clientes x horas", q1("SELECT count(*) FROM dw.fact_consumo_hora"), cnt["clientes"] * v["dias"] * 24)
    chk("fact_energia_zona_hora = zonas x horas", q1("SELECT count(*) FROM dw.fact_energia_zona_hora"), 8 * v["dias"] * 24)
    chk("fact_factura", q1("SELECT count(*) FROM dw.fact_factura"), esp["facturas_curated"])
    chk("fact_averia", q1("SELECT count(*) FROM dw.fact_averia"), esp["averias_curated"])
    chk("lecturas representadas (suma de lecturas_n)", int(q1("SELECT sum(lecturas_n) FROM dw.fact_consumo_hora")),
        esp["lecturas_curated"] - int(q1("SELECT COALESCE(sum(kwh_entregados),0)*0 FROM dw.fact_energia_zona_hora")) - cnt["zonas"] * v["dias"] * 96)
    chk("horas de dim_tiempo sin duplicar", q1("SELECT count(*) - count(DISTINCT ts_hora_cr) FROM dw.dim_tiempo"), 0)

    print("== SCD2: cada hecho apunta a la tarifa vigente en su fecha")
    chk("consumo del periodo medido usa SOLO la vigencia nueva",
        q1("SELECT count(DISTINCT t.vigente_desde) FROM dw.fact_consumo_hora f JOIN dw.dim_tarifa t USING (tarifa_key)"), 1)
    chk("facturas jul-sep con la vigencia anterior",
        q1("SELECT count(*) FROM dw.fact_factura f JOIN dw.dim_tarifa t USING (tarifa_key) WHERE f.periodo < '2026-10' AND t.vigente_hasta IS NOT NULL"),
        q1("SELECT count(*) FROM dw.fact_factura WHERE periodo < '2026-10'"))
    chk("monto_energia = kWh x precio de SU vigencia (±0.011)",
        q1("SELECT count(*) FROM dw.fact_factura f JOIN dw.dim_tarifa t USING (tarifa_key) "
           "WHERE abs(f.monto_energia_crc - f.kwh_facturados * t.precio_kwh_crc) > 0.011"), 0)

    print("== Medidas aditivas / no aditivas")
    chk("cubo: total general (nivel 15) = SUM(kwh) del hecho",
        float(q1("SELECT kwh FROM dw.mv_cubo_consumo WHERE nivel = 15")), float(q1("SELECT sum(kwh) FROM dw.fact_consumo_hora")))
    chk("cubo: demanda del total = MAX (no SUM) de la demanda",
        float(q1("SELECT demanda_max_kw FROM dw.mv_cubo_consumo WHERE nivel = 15")), float(q1("SELECT max(demanda_max_kw) FROM dw.fact_consumo_hora")))
    chk("cubo: SUM por zona (nivel 7) = total",
        round(float(q1("SELECT sum(kwh) FROM dw.mv_cubo_consumo WHERE nivel = 7")), 2), round(float(q1("SELECT kwh FROM dw.mv_cubo_consumo WHERE nivel = 15")), 2))
    chk("cubo: filas de detalle (nivel 0) = combinaciones zona x segmento x tarifa x franja presentes",
        q1("SELECT count(*) FROM dw.mv_cubo_consumo WHERE nivel = 0"),
        q1("SELECT count(*) FROM (SELECT DISTINCT z.nombre, c.segmento, tf.tarifa_codigo, t.franja FROM dw.fact_consumo_hora f "
           "JOIN dw.dim_tiempo t USING (tiempo_key) JOIN dw.dim_cliente c USING (cliente_key) JOIN dw.dim_zona z USING (zona_key) "
           "JOIN dw.dim_tarifa tf USING (tarifa_key)) x"))
    chk("ROLLUP: total general = SUM(kwh)", round(float(q1("SELECT kwh FROM dw.v_rollup_tiempo WHERE nivel = 15")), 2),
        round(float(q1("SELECT sum(kwh) FROM dw.fact_consumo_hora")), 2))

    print("== Pregunta 1: picos de demanda")
    chk("días cuyo pico (rank 1) cae entre 18 y 21 h",
        q1("SELECT count(*) FROM dw.v_pico_demanda WHERE rank_hora_en_dia = 1 AND hora_cr BETWEEN 18 AND 21"), v["dias"])
    top2 = [str(r[0]) for r in qa("SELECT fecha_cr FROM (SELECT fecha_cr, sum(kwh) k FROM dw.v_pico_demanda GROUP BY 1 ORDER BY 2 DESC LIMIT 2) x")]
    chk("2 días de mayor consumo = ola de calor", sorted(top2), sorted(v["calendario"]["ola_de_calor"]))
    chk("la hora pico global cae en la franja noche", q1("SELECT franja FROM dw.v_pico_demanda WHERE rank_global = 1 LIMIT 1"), "noche")

    print("== Pregunta 2: zonas con pérdidas anómalas (> 10 % de lo registrado por los clientes)")
    zonas = {r[0]: r[1] for r in qa("SELECT zona, count(*) FROM dw.v_perdidas_zona_dia WHERE anomala GROUP BY 1")}
    esperadas = {z["nombre"] for z in v["zonas_con_perdida_anomala"]}
    chk("zonas marcadas como anómalas", sorted(zonas), sorted(esperadas))
    dias_pital = q1("SELECT min(fecha_cr) FROM dw.v_perdidas_zona_dia WHERE anomala AND zona = 'Pital'")
    chk("Pital se vuelve anómala el", str(dias_pital), v["calendario"]["perdida_pital_desde"])
    chk("Pital: todos los días desde esa fecha", zonas.get("Pital"), q1(f"SELECT count(*) FROM dw.v_perdidas_zona_dia WHERE zona = 'Pital' AND fecha_cr >= '{dias_pital}'"))
    chk("Pocosol: todos los días", zonas.get("Pocosol"), v["dias"])
    pct = {r[0]: float(r[1]) for r in qa("SELECT zona, round(avg(pct_perdida), 1) FROM dw.v_perdidas_zona_dia GROUP BY 1")}
    print("     pérdida media por zona (% sobre lo registrado):", pct)

    print("== Pregunta 3: clientes con consumo atípico")
    verdad = {x["cliente_pseudo"]: x["tipo"] for x in v["clientes_atipicos"]}
    marcados = {r[0]: r[1] for r in qa("SELECT cliente_pseudo, clasificacion FROM dw.v_clientes_atipicos WHERE clasificacion IS NOT NULL")}
    chk("atípicos detectados con su tipo correcto", sum(marcados.get(p) == t for p, t in verdad.items()), len(verdad))
    chk("falsos positivos", len(set(marcados) - set(verdad)), 0)

    print("== Privacidad del DW")
    cols = {r[0] for r in qa("SELECT column_name FROM information_schema.columns WHERE table_schema = 'dw' AND table_name = 'dim_cliente'")}
    chk("dim_cliente solo tiene seudónimo y atributos no personales", sorted(cols), ["cliente_key", "cliente_pseudo", "estado", "segmento"])
    chk("ninguna columna del DW se llama numero_servicio, direccion o nombre de persona",
        q1("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'dw' AND (column_name IN ('numero_servicio', 'direccion') "
           "OR (column_name = 'nombre' AND table_name NOT IN ('dim_zona', 'dim_tarifa')))"), 0)

    print("\nRESULTADO:", "TODO CUMPLE" if ok_global else "HAY FALLAS")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
