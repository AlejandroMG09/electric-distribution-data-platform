#!/usr/bin/env python3
"""Verifica que los datos generados cumplen el contrato (docs/contratos.md) contra verdad_terreno.json.

Aplica, de forma independiente y simple, las reglas de calidad y las tres preguntas del caso
(picos, pérdidas por zona, clientes atípicos). No necesita servicios: solo numpy.
Uso: python generadores/verificar_datos.py [--datos datos]    (código de salida 1 si algo falla)
"""
import argparse
import csv
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ok_global = True


def chk(nombre, real, esperado, tol=0, blando=False):
    """blando=True: solo informa (no afecta el resultado); se usa en la escala mini."""
    global ok_global
    bien = abs(real - esperado) <= tol if isinstance(real, (int, float)) else real == esperado
    if not blando:
        ok_global &= bool(bien)
    marca = "OK   " if bien else ("INFO " if blando else "FALLA")
    print(f"  [{marca}] {nombre}: {real}" + ("" if bien else f"  (esperado {esperado})"))


def filas(ruta):
    with open(ruta, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--datos", default="datos")
    a = ap.parse_args()
    d = Path(a.datos)
    v = json.load(open(d / "verdad_terreno.json", encoding="utf-8"))
    c, esp = v["conteos"], v["esperado_calidad"]
    D, inicio = v["dias"], v["inicio"]
    d0 = dt.date.fromisoformat(inicio)

    print("== Conteos de archivos")
    for t in ("zonas", "tarifas", "clientes", "medidores", "facturas"):
        chk(t, len(filas(d / "fuente" / f"{t}.csv")), c[t])
    chk("averias (Mongo)", sum(1 for _ in open(d / "mongo" / "averias.jsonl", encoding="utf-8")), c["averias"])
    clima = filas(d / "entrada" / "clima_diario.csv")
    chk("clima (con duplicados)", len(clima), c["clima_filas_con_duplicados"])
    chk("tarifas_vigentes", len(filas(d / "entrada" / "tarifas_vigentes.csv")), c["tarifas_vigentes"])

    medidores = filas(d / "fuente" / "medidores.csv")
    zona_med = {int(m["medidor_id"]): int(m["zona_id"]) for m in medidores}
    es_cli = {int(m["medidor_id"]): m["tipo"] == "cliente" for m in medidores}
    print("== Lecturas: reglas RC-01..RC-04")
    n = 0
    vistos, rc01, rc02, rc03, volt, alto = set(), 0, 0, 0, 0, 0
    kwh_zd = defaultdict(float)          # (zona, día) -> kWh de clientes
    cab_zd = defaultdict(float)          # (zona, día) -> kWh de cabecera
    kwh_cd = defaultdict(float)          # (cliente, día)
    kwh_h = defaultdict(float)           # (día, hora CR) -> kWh de clientes
    bruto = 0
    idx_dia = {}
    with open(d / "lecturas" / "lecturas.jsonl", encoding="utf-8") as f:
        for linea in f:
            e = json.loads(linea)
            bruto += 1
            m, ts, kw = e["medidor_id"], e["ts"], e["kwh_intervalo"]
            if kw is None or kw < 0:
                rc01 += 1
                continue
            if m not in zona_med:
                rc03 += 1
                continue
            if (m, ts) in vistos:
                rc02 += 1
                continue
            vistos.add((m, ts))
            n += 1
            # hora de Costa Rica = UTC-6; el inicio de CR del día 0 es 06:00Z
            h_utc = int(ts[11:13])
            fecha_utc = ts[:10]
            cr_h = (h_utc - 6) % 24
            if fecha_utc not in idx_dia:
                idx_dia[fecha_utc] = (dt.date.fromisoformat(fecha_utc) - d0).days
            dia = idx_dia[fecha_utc] - (1 if h_utc < 6 else 0)
            if es_cli[m]:
                if not (108 <= e["voltaje_v"] <= 132):
                    volt += 1
                if kw > 15:
                    alto += 1
                kwh_zd[(zona_med[m], dia)] += kw
                kwh_cd[(m, dia)] += kw
                kwh_h[(dia, cr_h)] += kw
            else:
                cab_zd[(zona_med[m], dia)] += kw
    chk("filas emitidas", bruto, esp["lecturas_emitidas"])
    chk("RC-01 rechazadas (kwh nulo o negativo)", rc01, esp["RC01_rechazadas_kwh_invalido"])
    chk("RC-03 rechazadas (medidor desconocido)", rc03, esp["RC03_rechazadas_medidor_desconocido"])
    chk("RC-02 rechazadas (duplicado)", rc02, esp["RC02_rechazadas_duplicado"])
    chk("lecturas curated", n, esp["lecturas_curated"])
    chk("RC-04 marcadas voltaje", volt, esp["RC04_marcadas_voltaje_fuera_rango"])
    chk("RC-04 marcadas kwh > 15", alto, esp["RC04_marcadas_kwh_atipico"])

    print("== Pregunta 1: picos de demanda (hora CR del máximo de cada día)")
    horas = [int(np.argmax([kwh_h[(dd, h)] for h in range(24)])) for dd in range(D)]
    mini = v["escala"] == "mini"
    if mini:
        print("  (escala mini: 100 clientes y 7 días; las comprobaciones estadísticas de picos, pérdidas y atípicos son solo informativas)")
    chk("días con pico entre 18 y 21 h", sum(18 <= h <= 21 for h in horas), D, blando=mini)
    fuera = {str(d0 + dt.timedelta(days=dd)): h for dd, h in enumerate(horas) if not 18 <= h <= 21}
    if fuera:
        print("     días fuera de 18-21 h (fecha: hora):", fuera)
    tot_dia = [sum(kwh_h[(dd, h)] for h in range(24)) for dd in range(D)]
    top2 = sorted(str(d0 + dt.timedelta(days=int(i))) for i in np.argsort(tot_dia)[::-1][:2])
    chk("2 días de mayor demanda = ola de calor", top2, sorted(v["calendario"]["ola_de_calor"]), blando=mini)

    print("== Pregunta 2: pérdidas por zona/día (> 10 % = anómala)")
    anom = defaultdict(list)
    for (z, dd), cab in cab_zd.items():
        cl = kwh_zd.get((z, dd), 0)
        if cl > 0 and (cab / cl - 1) * 100 > 10:
            anom[z].append(dd)
    esperado = {z["zona_id"]: z["desde"] for z in v["zonas_con_perdida_anomala"]}
    chk("zonas marcadas", sorted(anom), sorted(esperado))
    for z, desde in esperado.items():
        dd0 = (dt.date.fromisoformat(desde) - dt.date.fromisoformat(inicio)).days
        chk(f"zona {z}: días marcados = desde {desde}", sorted(anom[z]), list(range(dd0, D)))

    print("== Pregunta 3: clientes atípicos (últimos 14 días vs mediana del segmento)")
    cli = filas(d / "fuente" / "clientes.csv")
    seg_ok = {"residencial": "residencial", "comercial": "comercial", "industrial": "industrial"}
    seg_de = {}
    alias = {"resid": "residencial", "resid.": "residencial", "com": "comercial", "ind": "industrial", "ind.": "industrial"}
    for r in cli:
        s = r["segmento"].strip().lower()
        seg_de[int(r["cliente_id"])] = alias.get(s, s)
    w = range(max(0, D - 14), D)
    prom = {i: np.mean([kwh_cd.get((i, dd), 0) for dd in w]) for i in seg_de}
    med_seg = {s: np.median([p for i, p in prom.items() if seg_de[i] == s]) for s in set(seg_de.values())}
    marcados = {i for i, p in prom.items() if p / med_seg[seg_de[i]] > 2.5 or p / med_seg[seg_de[i]] < 0.2}
    verdad = {x["cliente_id"] for x in v["clientes_atipicos"]}
    chk("atípicos detectados", len(verdad & marcados), len(verdad), blando=mini)
    for x in v["clientes_atipicos"]:
        i = x["cliente_id"]
        print(f"     cliente {i} ({x['tipo']}): razon vs mediana del segmento = {prom[i] / med_seg[seg_de[i]]:.2f}")
    chk("falsos positivos (<= 2)", len(marcados - verdad), 0, tol=2)
    if D < 14 or v["escala"] == "mini":
        print("  (escala mini: la ventana de 14 días cubre solo parte del periodo posterior a los eventos)")

    print("== Fuentes limpias/sucias")
    sucios = sum(r["segmento"] not in seg_ok for r in cli)
    chk("RC-05 segmentos a corregir", sucios, esp["RC05_segmento_corregido"])
    fac = filas(d / "fuente" / "facturas.csv")
    rc06 = sum(float(r["kwh_facturados"]) < 0 or r["fecha_vencimiento"] < r["fecha_emision"] for r in fac)
    rc07 = sum(abs(float(r["monto_total_crc"]) - float(r["monto_energia_crc"]) - float(r["cargo_fijo_crc"])) > 0.01 for r in fac)
    chk("RC-06 facturas a rechazar", rc06, esp["RC06_rechazadas_factura_inconsistente"])
    chk("RC-07 facturas a marcar", rc07, esp["RC07_marcadas_monto_no_cuadra"])
    temp = sum(not (5 <= float(r["temp_max_c"]) <= 45) for r in clima)
    dup = len(clima) - len({(r["fecha"], r["zona_id"]) for r in clima})
    chk("RC-09 temperatura fuera de rango", temp, esp["RC09_rechazadas_temp_fuera_rango"])
    chk("RC-09 duplicados", dup, esp["RC09_rechazadas_duplicado"])
    av = [json.loads(l) for l in open(d / "mongo" / "averias.jsonl", encoding="utf-8")]
    def malo(x):
        if x["zona_id"] is None:
            return True
        r = x["restablecida_en"]
        return r is not None and r["$date"] < x["reportada_en"]["$date"]
    chk("RC-08 averías a rechazar", sum(malo(x) for x in av), esp["RC08_rechazadas_averia_invalida"])

    print("\nRESULTADO:", "TODO CUMPLE EL CONTRATO" if ok_global else "HAY FALLAS")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
