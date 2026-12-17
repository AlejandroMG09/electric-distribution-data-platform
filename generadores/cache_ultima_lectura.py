#!/usr/bin/env python3
"""Mantiene en Redis la ÚLTIMA lectura de cada medidor: clave `ultima_lectura:<medidor_id>` = JSON del evento más reciente.

Consume el tópico `lecturas_medidores` de Kafka (grupo `redis-cache`) o, sin Kafka, reproduce un archivo JSONL (--archivo).
"Última" es por `ts`, no por orden de llegada: los eventos llegan con retraso y duplicados, y un evento más viejo NO pisa a uno más nuevo
(comparación y escritura atómicas con un script Lua). Se ignoran los eventos con kwh nulo o negativo (RC-01) y los medidores de --ignorar
(el generador emite algunos con id 99999, desconocidos). No aplica el resto de reglas de calidad: esto es una caché, no el curated.

Desde el servicio tools:   python generadores/cache_ultima_lectura.py                  # Kafka, queda corriendo
                           python generadores/cache_ultima_lectura.py --salir-si-vacio 15   # termina tras 15 s sin mensajes
                           python generadores/cache_ultima_lectura.py --archivo datos/lecturas/lecturas.jsonl   # sin Kafka
Desde el host: --bootstrap localhost:29092 --redis-host localhost.
Variables: KAFKA_BOOTSTRAP, KAFKA_TOPIC, REDIS_HOST.
"""
import argparse
import json
import os
import sys
import time

LUA = """
local actual = redis.call('GET', KEYS[1])
if actual then
  local ts = cjson.decode(actual)['ts']
  if ts >= ARGV[2] then return 0 end
end
redis.call('SET', KEYS[1], ARGV[1])
return 1
"""


def valido(ev, ignorar):
    kwh = ev.get("kwh_intervalo")
    return ev.get("medidor_id") is not None and ev.get("ts") and kwh is not None and kwh >= 0 and ev["medidor_id"] not in ignorar


class Cache:
    def __init__(self, r, prefijo="ultima_lectura:", ignorar=()):
        self.r, self.prefijo, self.ignorar = r, prefijo, set(ignorar)
        self.script = r.register_script(LUA)
        self.vistos = self.escritos = self.descartados = 0

    def aplicar(self, lineas):
        """Procesa una lista de eventos (cadenas JSON) en un solo viaje a Redis."""
        pipe = self.r.pipeline(transaction=False)
        n = 0
        for linea in lineas:
            self.vistos += 1
            try:
                ev = json.loads(linea)
            except ValueError:
                self.descartados += 1
                continue
            if not valido(ev, self.ignorar):
                self.descartados += 1
                continue
            self.script(keys=[f"{self.prefijo}{ev['medidor_id']}"], args=[linea if isinstance(linea, str) else json.dumps(ev), ev["ts"]], client=pipe)
            n += 1
        if n:
            self.escritos += sum(pipe.execute())


def desde_archivo(cache, ruta, lote, limite):
    buf, leidos = [], 0
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            linea = linea.strip()
            if not linea:
                continue
            buf.append(linea)
            leidos += 1
            if len(buf) >= lote:
                cache.aplicar(buf)
                buf = []
            if limite and leidos >= limite:
                break
    cache.aplicar(buf)


def desde_kafka(cache, a):
    from kafka import KafkaConsumer
    c = KafkaConsumer(a.topic, bootstrap_servers=a.bootstrap, group_id=a.grupo, auto_offset_reset="earliest", enable_auto_commit=True,
                      value_deserializer=lambda b: b.decode("utf-8"), max_poll_records=a.lote)
    print(f"Consumiendo {a.topic} en {a.bootstrap} (grupo {a.grupo}) -> Redis {a.redis_host}")
    total, ultimo_msg, ultimo_aviso = 0, time.time(), 0
    try:
        while not (a.limite and total >= a.limite):
            lote = c.poll(timeout_ms=1000, max_records=a.lote)
            msgs = [m.value for ms in lote.values() for m in ms]
            if msgs:
                cache.aplicar(msgs)
                total += len(msgs)
                ultimo_msg = time.time()
                if total - ultimo_aviso >= 50000:
                    ultimo_aviso = total
                    print(f"  {total} eventos; {cache.escritos} actualizaciones")
            elif a.salir_si_vacio and time.time() - ultimo_msg >= a.salir_si_vacio:
                break
    except KeyboardInterrupt:
        print("Interrumpido.")
    finally:
        c.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--archivo", help="reproduce este JSONL en vez de leer de Kafka")
    ap.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "localhost:29092"))
    ap.add_argument("--topic", default=os.environ.get("KAFKA_TOPIC", "lecturas_medidores"))
    ap.add_argument("--grupo", default="redis-cache")
    ap.add_argument("--redis-host", default=os.environ.get("REDIS_HOST", "redis"))
    ap.add_argument("--prefijo", default="ultima_lectura:", help="prefijo de las claves (los benchmarks usan bench:ultima_lectura:)")
    ap.add_argument("--ignorar", default="99999", help="medidor_id a ignorar, separados por coma")
    ap.add_argument("--lote", type=int, default=1000)
    ap.add_argument("--limite", type=int, default=0, help="máximo de eventos, 0 = sin límite")
    ap.add_argument("--salir-si-vacio", type=int, default=0, metavar="SEG", help="terminar tras SEG segundos sin mensajes (0 = esperar siempre)")
    a = ap.parse_args()
    import redis
    r = redis.Redis(host=a.redis_host, decode_responses=True)
    cache = Cache(r, a.prefijo, [int(x) for x in a.ignorar.split(",") if x])
    t0 = time.time()
    if a.archivo:
        desde_archivo(cache, a.archivo, a.lote, a.limite)
    else:
        desde_kafka(cache, a)
    n = sum(1 for _ in r.scan_iter(f"{a.prefijo}*"))
    print(f"Eventos leídos: {cache.vistos}; descartados: {cache.descartados}; actualizaciones: {cache.escritos}; "
          f"medidores en Redis: {n}; {time.time() - t0:.1f} s")


if __name__ == "__main__":
    sys.exit(main())
