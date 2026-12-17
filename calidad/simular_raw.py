#!/usr/bin/env python3
"""Simula en disco lo que NiFi deja en raw, a partir de datos/ (para desarrollar y probar la calidad sin el stack).

Estructura: <base>/raw/<carpeta>/dt=AAAA-MM-DD/<entidad>_<AAAAMMDD_HHMMSS>.<ext> (convención del curso).
  --fechas iso   : fechas y timestamps como texto ISO  (lo más probable)
  --fechas epoch : fechas y timestamps como epoch en milisegundos (otra posibilidad de NiFi): las reglas deben dar lo mismo
  --segunda-tanda N : una 2ª ingesta (dt siguiente) con N clientes modificados (estado='suspendido', fecha_modificacion posterior):
                      la última versión debe ganar y no deben aparecer filas de más.
Solo para desarrollo: en el stack, raw lo escribe NiFi.
"""
import argparse
import csv
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

TABLAS = {  # tabla -> (carpeta raw, {columna: tipo})
    "zonas": ("postgres_zonas", dict(zona_id="int", nombre="str", canton="str", fecha_modificacion="ts")),
    "tarifas": ("postgres_tarifas", dict(tarifa_id="int", codigo="str", nombre="str", segmento_objetivo="str", fecha_modificacion="ts")),
    "clientes": ("postgres_clientes", dict(cliente_id="int", numero_servicio="str", nombre="str", direccion="str", zona_id="int",
                                           segmento="str", tarifa_id="int", estado="str", fecha_alta="date", fecha_modificacion="ts")),
    "medidores": ("postgres_medidores", dict(medidor_id="int", serie="str", tipo="str", cliente_id="int", zona_id="int",
                                             fecha_instalacion="date", activo="bool", fecha_modificacion="ts")),
    "facturas": ("postgres_facturas", dict(factura_id="int", cliente_id="int", periodo="str", fecha_emision="date",
                                           fecha_vencimiento="date", kwh_facturados="num", monto_energia_crc="num", cargo_fijo_crc="num",
                                           monto_total_crc="num", estado="str", fecha_modificacion="ts")),
}


def a_epoch_ms(texto):
    f = dt.datetime.fromisoformat(texto.replace("Z", "").replace(" ", "T"))
    return int((f - dt.datetime(1970, 1, 1)).total_seconds() * 1000)


def convierte(v, tipo, fechas):
    if v == "":
        return None
    if tipo == "int":
        return int(v)
    if tipo == "num":
        return float(v)
    if tipo == "bool":
        return v.lower() == "true"
    if tipo == "date":
        return a_epoch_ms(v) if fechas == "epoch" else v
    if tipo == "ts":
        return a_epoch_ms(v) if fechas == "epoch" else v.replace(" ", "T") + ".000Z"
    return v


def escribe(dir_raw, carpeta, dtv, entidad, hms, ext, texto):
    d = dir_raw / carpeta / f"dt={dtv}"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{entidad}_{hms}.{ext}").write_text(texto, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", default="datos")
    ap.add_argument("--base", default="datos/lake_prueba", help="carpeta que contendrá raw/ (se borra y se recrea)")
    ap.add_argument("--dt", default="2026-11-27", help="fecha de ingesta simulada")
    ap.add_argument("--fechas", choices=["iso", "epoch"], default="iso")
    ap.add_argument("--segunda-tanda", type=int, default=0)
    a = ap.parse_args()
    datos, base = Path(a.datos), Path(a.base)
    raw = base / "raw"
    shutil.rmtree(base, ignore_errors=True)
    t0 = dt.datetime.fromisoformat(a.dt + "T10:00:00")
    hms = lambda i=0: (t0 + dt.timedelta(seconds=30 * i)).strftime("%Y%m%d_%H%M%S")

    n_archivos = 0
    for tabla, (carpeta, esquema) in TABLAS.items():
        with open(datos / "fuente" / f"{tabla}.csv", encoding="utf-8", newline="") as f:
            filas = [{c: convierte(r[c], t, a.fechas) for c, t in esquema.items()} for r in csv.DictReader(f)]
        escribe(raw, carpeta, a.dt, tabla, hms(), "json", json.dumps(filas, ensure_ascii=False))
        n_archivos += 1
        if tabla == "clientes" and a.segunda_tanda:
            dt2 = (dt.date.fromisoformat(a.dt) + dt.timedelta(days=1)).isoformat()
            paso = max(1, len(filas) // a.segunda_tanda)
            cambios = []
            for r in filas[::paso][:a.segunda_tanda]:
                r = dict(r)
                r["estado"] = "suspendido"
                r["fecha_modificacion"] = a_epoch_ms(dt2 + "T09:00:00") if a.fechas == "epoch" else dt2 + "T09:00:00.000Z"
                cambios.append(r)
            escribe(raw, carpeta, dt2, tabla, hms(), "json", json.dumps(cambios, ensure_ascii=False))
            n_archivos += 1
            print(f"  2ª tanda: {len(cambios)} clientes modificados en dt={dt2}")

    # Mongo (GetMongo): documentos en extended JSON, 100 por archivo
    docs = [json.loads(l) for l in open(datos / "mongo" / "averias.jsonl", encoding="utf-8")]
    if a.fechas == "epoch":
        for d in docs:
            for k in ("reportada_en", "restablecida_en", "fecha_modificacion"):
                if d.get(k):
                    d[k] = {"$date": a_epoch_ms(d[k]["$date"])}
            for r in d.get("reportes_clientes", []):
                r["ts"] = {"$date": a_epoch_ms(r["ts"]["$date"])}
    for i in range(0, len(docs), 100):
        escribe(raw, "mongo_averias", a.dt, "averias", hms(i // 100), "json", json.dumps(docs[i:i + 100], ensure_ascii=False))
        n_archivos += 1

    # CSV tal cual (ListFile/FetchFile)
    for nombre, carpeta in (("clima_diario", "csv_clima"), ("tarifas_vigentes", "csv_tarifas")):
        escribe(raw, carpeta, a.dt, nombre, hms(), "csv", (datos / "entrada" / f"{nombre}.csv").read_text(encoding="utf-8"))
        n_archivos += 1

    # Kafka: micro-lotes de 1000 eventos (JSON por línea)
    lote, n, i = [], 0, 0
    with open(datos / "lecturas" / "lecturas.jsonl", encoding="utf-8") as f:
        for linea in f:
            lote.append(linea)
            if len(lote) == 1000:
                escribe(raw, "kafka_lecturas", a.dt, "lecturas", hms(i), "jsonl", "".join(lote))
                lote, i, n_archivos = [], i + 1, n_archivos + 1
    if lote:
        escribe(raw, "kafka_lecturas", a.dt, "lecturas", hms(i), "jsonl", "".join(lote))
        n_archivos += 1
    print(f"raw simulado en {raw} ({n_archivos} archivos, fechas={a.fechas})")


if __name__ == "__main__":
    sys.exit(main())
