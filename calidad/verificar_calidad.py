#!/usr/bin/env python3
"""Prueba de extremo a extremo de la calidad, sin servicios: simula raw -> corre la calidad DOS veces -> compara.

Comprueba: (1) cada regla da exactamente lo que dice datos/verdad_terreno.json, (2) la 2ª corrida deja los mismos conteos
y la misma huella de contenido (idempotencia), (3) raw = curated + rechazadas + versiones anteriores, (4) curated y rejected
no contienen datos personales, (5) los clientes atípicos de la verdad de terreno existen en curated.
Uso: python calidad/verificar_calidad.py [--datos datos] [--base datos/lake_prueba] [--fechas iso|epoch] [--segunda-tanda 100]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ejecutar_calidad as ec  # noqa: E402
import limpiar_a_curated as lc  # noqa: E402

ok_global = True


def chk(nombre, real, esperado):
    global ok_global
    bien = real == esperado
    ok_global &= bien
    print(f"  [{'OK   ' if bien else 'FALLA'}] {nombre}: {real}" + ("" if bien else f"  (esperado {esperado})"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--datos", default="datos")
    ap.add_argument("--base", default="datos/lake_prueba")
    ap.add_argument("--fechas", choices=["iso", "epoch"], default="iso")
    ap.add_argument("--segunda-tanda", type=int, default=100)
    ap.add_argument("--corte", default="2026-11-28")
    a = ap.parse_args()
    v = json.load(open(Path(a.datos) / "verdad_terreno.json", encoding="utf-8"))
    esp, cnt = v["esperado_calidad"], v["conteos"]

    print(f"== Preparación: raw simulado (fechas={a.fechas}, 2ª tanda de {a.segunda_tanda} clientes)")
    subprocess.run([sys.executable, str(Path(__file__).parent / "simular_raw.py"), "--datos", a.datos, "--base", a.base,
                    "--fechas", a.fechas, "--segunda-tanda", str(a.segunda_tanda)], check=True)
    args = (f"{a.base}/raw", f"{a.base}/curated", f"{a.base}/rejected", a.corte)
    print("== Corrida 1")
    r1 = {r["entidad"]: r for r in ec.corre(*args)}
    print("== Corrida 2 (mismos raw)")
    r2 = {r["entidad"]: r for r in ec.corre(*args)}

    print("== Idempotencia")
    for ent in lc.ORDEN:
        a1, a2 = r1[ent], r2[ent]
        igual = all(a1[k] == a2[k] for k in ("raw", "curated", "rechazadas", "versiones_anteriores", "huella_curated", "huella_rejected"))
        chk(f"{ent}: conteos y huella idénticos", igual, True)

    print("== Cuadre raw = curated + rechazadas + versiones anteriores (y lo escrito se releyó igual)")
    for ent in lc.ORDEN:
        chk(ent, r1[ent]["cuadre_raw_igual_a_curated_mas_rechazadas_mas_versiones"] and r1[ent]["curated_releido"] == r1[ent]["curated"], True)

    print("== Reglas contra verdad_terreno.json")
    af = lambda ent, regla: r1[ent]["reglas"].get(regla, {}).get("afectados", 0)
    mo = lambda ent, regla, mot: r1[ent]["reglas"].get(regla, {}).get("motivos", {}).get(mot, 0)
    chk("lecturas raw", r1["lecturas"]["raw"], esp["lecturas_emitidas"])
    chk("RC-01 lecturas rechazadas", af("lecturas", "RC-01"), esp["RC01_rechazadas_kwh_invalido"])
    chk("RC-02 lecturas rechazadas (duplicado)", af("lecturas", "RC-02"), esp["RC02_rechazadas_duplicado"])
    chk("RC-03 lecturas rechazadas (medidor desconocido)", af("lecturas", "RC-03"), esp["RC03_rechazadas_medidor_desconocido"])
    chk("RC-04 lecturas marcadas", af("lecturas", "RC-04"), esp["RC04_marcadas_voltaje_fuera_rango"] + esp["RC04_marcadas_kwh_atipico"])
    chk("lecturas curated", r1["lecturas"]["curated"], esp["lecturas_curated"])
    chk("RC-05 clientes corregidos", af("clientes", "RC-05"), esp["RC05_segmento_corregido"])
    chk("clientes curated (la última versión gana, sin filas de más)", r1["clientes"]["curated"], cnt["clientes"])
    chk("clientes: versiones anteriores descartadas", r1["clientes"]["versiones_anteriores"], a.segunda_tanda)
    chk("RC-06 facturas rechazadas", af("facturas", "RC-06"), esp["RC06_rechazadas_factura_inconsistente"])
    chk("RC-07 facturas marcadas", af("facturas", "RC-07"), esp["RC07_marcadas_monto_no_cuadra"])
    chk("facturas curated", r1["facturas"]["curated"], esp["facturas_curated"])
    chk("RC-08 averías rechazadas", af("averias", "RC-08"), esp["RC08_rechazadas_averia_invalida"])
    chk("averías curated", r1["averias"]["curated"], esp["averias_curated"])
    chk("RC-09 clima fuera de rango", mo("clima", "RC-09", "temp_fuera_rango"), esp["RC09_rechazadas_temp_fuera_rango"])
    chk("RC-09 clima duplicados", mo("clima", "RC-09", "duplicado"), esp["RC09_rechazadas_duplicado"])
    chk("clima curated", r1["clima"]["curated"], esp["clima_curated"])
    for ent, clave in (("zonas", "zonas"), ("tarifas", "tarifas"), ("medidores", "medidores"), ("tarifas_vigentes", "tarifas_vigentes")):
        chk(f"{ent} curated", r1[ent]["curated"], cnt[clave])
    chk("rechazos con RC-00 (claves nulas) en todo el lake", sum(af(e, "RC-00") for e in lc.ORDEN), 0)

    print("== Privacidad y contenido")
    con = lc.conectar()
    cols = lambda ruta: {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{ruta}')").fetchall()}
    cc = cols(f"{a.base}/curated/clientes/dt=*/part.parquet")
    chk("curated/clientes sin nombre, dirección ni número de servicio", bool(cc & {"nombre", "direccion", "numero_servicio"}), False)
    chk("curated/clientes tiene cliente_pseudo", "cliente_pseudo" in cc, True)
    seudos = {x[0] for x in con.execute(f"SELECT cliente_pseudo FROM read_parquet('{a.base}/curated/clientes/dt=*/part.parquet')").fetchall()}
    chk("los 10 atípicos de la verdad de terreno existen en curated (mismo seudónimo)",
        sum(x["cliente_pseudo"] in seudos for x in v["clientes_atipicos"]), len(v["clientes_atipicos"]))
    chk("segmentos en curated/clientes", sorted(x[0] for x in con.execute(
        f"SELECT DISTINCT segmento FROM read_parquet('{a.base}/curated/clientes/dt=*/part.parquet')").fetchall()),
        ["comercial", "industrial", "residencial"])
    chk("estados suspendidos tras la 2ª tanda", con.execute(
        f"SELECT count(*) FROM read_parquet('{a.base}/curated/clientes/dt=*/part.parquet') WHERE estado='suspendido'").fetchone()[0], a.segunda_tanda)
    chk("curated/lecturas particionado por día de Costa Rica (dt=)", r1["lecturas"]["particiones_curated"], v["dias"])
    n_hora = con.execute(f"SELECT count(*) FROM read_parquet('{a.base}/curated/lecturas/dt=*/part.parquet') WHERE hora_cr NOT BETWEEN 0 AND 23").fetchone()[0]
    chk("lecturas con hora_cr fuera de 0-23", n_hora, 0)
    rej_pii = con.execute(f"SELECT count(*) FROM read_parquet('{a.base}/rejected/*/dt=*/rechazados.parquet') "
                          f"WHERE entidad='clientes' AND registro_json ILIKE '%numero_servicio%'").fetchone()[0]
    chk("rejected/clientes sin datos personales", rej_pii, 0)

    print("\nRESULTADO:", "TODO CUMPLE" if ok_global else "HAY FALLAS")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
