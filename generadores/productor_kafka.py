#!/usr/bin/env python3
"""Productor de lecturas de medidores hacia Kafka (tópico `lecturas_medidores`).

  --modo historico : publica datos/lecturas/lecturas.jsonl completo, en el orden del archivo
                     (con retrasos, duplicados y defectos inyectados). Clave Kafka = medidor_id.
  --modo vivo      : cada --cada segundos publica un intervalo de 15 min simulado para TODOS los medidores;
                     el ts continúa justo después de la última lectura del histórico. El patrón de consumo se toma
                     del último día del histórico (solo filas sin defectos) con ruido leve.
Los eventos se envían como JSON (un objeto por mensaje). Sin Kafka: use --dry-run.

Uso (desde el servicio tools):  python generadores/productor_kafka.py --modo historico --eventos-por-seg 5000
        (desde el host, Kafka expone localhost:29092:  --bootstrap localhost:29092)
"""
import argparse
import datetime as dt
import json
import os
import random
import sys
import time
import uuid

NS_LECTURA = uuid.uuid5(uuid.NAMESPACE_DNS, "isw623-g10.lecturas_medidores")
FMT = "%Y-%m-%dT%H:%M:%SZ"


def productor(bootstrap, dry):
    if dry:
        return None
    from kafka import KafkaProducer
    return KafkaProducer(bootstrap_servers=bootstrap, linger_ms=50, batch_size=65536, acks=1,
                         key_serializer=lambda k: str(k).encode(), value_serializer=lambda v: v.encode())


def historico(a, prod):
    t_ini, enviados, ultimo = time.time(), 0, time.time()
    with open(a.archivo, encoding="utf-8") as f:
        for linea in f:
            linea = linea.rstrip("\n")
            if not linea:
                continue
            if a.limite and enviados >= a.limite:
                break
            if prod is None:
                if enviados < 3:
                    print("  ejemplo:", linea)
            else:
                m = linea.split('"medidor_id":', 1)[1].split(",", 1)[0]
                prod.send(a.topic, key=m, value=linea)
            enviados += 1
            if a.eventos_por_seg and enviados % 1000 == 0:  # control de caudal
                esperado = enviados / a.eventos_por_seg
                dormir = esperado - (time.time() - t_ini)
                if dormir > 0:
                    time.sleep(dormir)
            if time.time() - ultimo >= 5:
                print(f"  {enviados:>9} eventos ({enviados / (time.time() - t_ini):,.0f}/s)")
                ultimo = time.time()
    if prod:
        prod.flush()
    print(f"Histórico terminado: {enviados} eventos en {time.time() - t_ini:.1f} s")


def patron_ultimo_dia(archivo):
    """Último día del histórico: {medidor_id: [(kwh, demanda, voltaje)] x 96} y el último ts."""
    filas, ultimo = [], None
    with open(archivo, encoding="utf-8") as f:
        for l in f:
            e = json.loads(l)
            if e["kwh_intervalo"] is None or e["kwh_intervalo"] < 0 or e["medidor_id"] == 99999:
                continue
            filas.append(e)
            if ultimo is None or e["ts"] > ultimo:
                ultimo = e["ts"]
    t_fin = dt.datetime.strptime(ultimo, FMT)
    t_ini = t_fin - dt.timedelta(minutes=15 * 95)
    patron = {}
    for e in filas:
        t = dt.datetime.strptime(e["ts"], FMT)
        if t_ini <= t <= t_fin and 108 <= e["voltaje_v"] <= 132 and e["kwh_intervalo"] <= 15 or (
                t_ini <= t <= t_fin and e["medidor_id"] >= 9000):
            patron.setdefault(e["medidor_id"], {})[int((t - t_ini).total_seconds() // 900)] = (
                e["kwh_intervalo"], e["demanda_kw"], e["voltaje_v"])
    return patron, t_fin


def vivo(a, prod):
    rnd = random.Random(a.semilla)
    patron, t_fin = patron_ultimo_dia(a.archivo)
    print(f"Modo vivo: {len(patron)} medidores, el primer ts nuevo es {(t_fin + dt.timedelta(minutes=15)).strftime(FMT)}")
    k = 0
    while not a.limite_intervalos or k < a.limite_intervalos:
        t = t_fin + dt.timedelta(minutes=15 * (k + 1))
        ts = t.strftime(FMT)
        n = 0
        for m, dia in patron.items():
            kwh, dem, vol = dia.get(k % 96, (0.0, 0.0, 120.0))
            kwh = round(max(0.0, kwh * rnd.uniform(0.9, 1.1)), 3)
            ev = {"lectura_id": str(uuid.uuid5(NS_LECTURA, f"{m}|{ts}")), "medidor_id": m, "ts": ts,
                  "kwh_intervalo": kwh, "demanda_kw": round(max(dem, kwh * 4), 3), "voltaje_v": vol}
            linea = json.dumps(ev, separators=(",", ":"))
            if prod:
                prod.send(a.topic, key=m, value=linea)
            elif n < 2 and k < 2:
                print("  ejemplo:", linea)
            n += 1
        if prod:
            prod.flush()
        print(f"  intervalo {ts}: {n} eventos")
        k += 1
        time.sleep(a.cada)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modo", choices=["historico", "vivo"], required=True)
    ap.add_argument("--archivo", default="datos/lecturas/lecturas.jsonl")
    ap.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "localhost:29092"))
    ap.add_argument("--topic", default=os.environ.get("KAFKA_TOPIC", "lecturas_medidores"))
    ap.add_argument("--eventos-por-seg", type=int, default=5000, help="0 = sin límite (modo histórico)")
    ap.add_argument("--cada", type=float, default=5.0, help="segundos entre intervalos (modo vivo)")
    ap.add_argument("--limite", type=int, default=0, help="máximo de eventos (histórico), 0 = todo")
    ap.add_argument("--limite-intervalos", type=int, default=0, help="máximo de intervalos (vivo), 0 = infinito")
    ap.add_argument("--semilla", type=int, default=417631076)
    ap.add_argument("--dry-run", action="store_true", help="no conecta a Kafka; muestra ejemplos y cuenta")
    a = ap.parse_args()
    prod = productor(a.bootstrap, a.dry_run)
    print(f"Tópico {a.topic} en {a.bootstrap}" + (" [dry-run]" if a.dry_run else ""))
    try:
        (historico if a.modo == "historico" else vivo)(a, prod)
    except KeyboardInterrupt:
        print("Interrumpido.")
        if prod:
            prod.flush()


if __name__ == "__main__":
    sys.exit(main())
