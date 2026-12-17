#!/usr/bin/env python3
"""Ejecuta la calidad de TODAS las entidades en orden (raw -> curated / rejected) y genera el reporte.

Orden: zonas, tarifas, clientes, medidores, tarifas_vigentes, clima, averias, facturas, lecturas
(averias necesita zonas y lecturas necesita medidores en curated).
Reporte: JSON + Markdown en --reporte-dir y en <curated-base>/_calidad/reporte_<AAAAMMDD_HHMMSS>.{json,md}.

Local:    python calidad/ejecutar_calidad.py --base datos/lake_prueba
MinIO:    python calidad/ejecutar_calidad.py --raw-base s3://datalake/raw --curated-base s3://datalake/curated \\
              --rejected-base s3://datalake/rejected --s3-endpoint minio:9000
"""
import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import limpiar_a_curated as lc  # noqa: E402


def corre(raw_base, curated_base, rejected_base, corte, s3_endpoint=None, entidades=None, memoria="1GB", log=print):
    con = lc.conectar(s3_endpoint, memoria)
    alm = lc.Almacen(s3_endpoint)
    resultados = []
    for ent in [e for e in lc.ORDEN if not entidades or e in entidades]:
        carpeta, _fmt, _ext, _refs = lc.ENTIDADES[ent]
        t = time.time()
        r = lc.procesar(con, alm, ent, f"{raw_base}/{carpeta}/*/*.json", f"{curated_base}/{ent}", f"{rejected_base}/{carpeta}", corte)
        r["segundos"] = round(time.time() - t, 1)
        resultados.append(r)
        log(f"  {ent:<17} raw={r['raw']:>8} curated={r['curated']:>8} rechazadas={r['rechazadas']:>6} "
            f"versiones_ant={r['versiones_anteriores']:>4} part={r['particiones_curated']:>3} ({r['segundos']} s)")
    return resultados


def reporte_md(rep):
    L = [f"# Reporte de calidad — corte {rep['corte']}", "", f"Ejecutado: {rep['ejecutado_en']} (UTC)", "",
         "## Resumen por entidad", "", "| Entidad | Raw | Curated | Rechazadas | Versiones anteriores | Particiones | Cuadre |",
         "|---|---:|---:|---:|---:|---:|:--:|"]
    for r in rep["entidades"]:
        ok = "✅" if r["cuadre_raw_igual_a_curated_mas_rechazadas_mas_versiones"] and r["curated_releido"] == r["curated"] else "❌"
        L.append(f"| {r['entidad']} | {r['raw']} | {r['curated']} | {r['rechazadas']} | {r['versiones_anteriores']} | {r['particiones_curated']} | {ok} |")
    L += ["", "## Reglas", "", "| Regla | Entidad | Acción | Afectados | % de raw | Detalle |", "|---|---|:--:|---:|---:|---|"]
    for r in rep["entidades"]:
        for regla, d in r["reglas"].items():
            pct = 100 * d["afectados"] / r["raw"] if r["raw"] else 0
            L.append(f"| {regla} | {r['entidad']} | {d['accion']} | {d['afectados']} | {pct:.2f} | {d['descripcion']}"
                     f"{' — ' + ', '.join(f'{k}: {v}' for k, v in d['motivos'].items()) if d['motivos'] else ''} |")
    L += ["", "Acción: **R** rechazar (va a `rejected` con motivo) · **C** corregir · **M** marcar (se conserva con `dq_marca`).", "",
          "Cuadre: raw = curated + rechazadas + versiones anteriores (catálogos con varias ingestas), y lo escrito se releyó con el mismo conteo."]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="atajo local: usa <base>/raw, <base>/curated y <base>/rejected")
    ap.add_argument("--raw-base", default="s3://datalake/raw")
    ap.add_argument("--curated-base", default="s3://datalake/curated")
    ap.add_argument("--rejected-base", default="s3://datalake/rejected")
    ap.add_argument("--s3-endpoint", default=None)
    ap.add_argument("--corte", default=dt.date.today().isoformat())
    ap.add_argument("--entidades", nargs="*", choices=list(lc.ORDEN))
    ap.add_argument("--reporte-dir", default="datos/reportes")
    ap.add_argument("--memoria", default="1GB")
    a = ap.parse_args()
    if not a.s3_endpoint and a.raw_base.startswith("s3://") and not a.base:
        import os
        a.s3_endpoint = os.environ.get("S3_ENDPOINT")
    if a.base:
        a.raw_base, a.curated_base, a.rejected_base = f"{a.base}/raw", f"{a.base}/curated", f"{a.base}/rejected"
    print(f"Calidad: corte={a.corte}  raw={a.raw_base}  curated={a.curated_base}")
    res = corre(a.raw_base, a.curated_base, a.rejected_base, a.corte, a.s3_endpoint, a.entidades, a.memoria)
    ahora = dt.datetime.now(dt.timezone.utc)
    rep = dict(corte=a.corte, ejecutado_en=ahora.strftime("%Y-%m-%d %H:%M:%S"), entidades=res)
    sello = ahora.strftime("%Y%m%d_%H%M%S")
    alm = lc.Almacen(a.s3_endpoint)
    txt_json, txt_md = json.dumps(rep, ensure_ascii=False, indent=2), reporte_md(rep)
    for destino in (f"{a.reporte_dir}/reporte_{sello}", f"{a.curated_base}/_calidad/reporte_{sello}"):
        alm.escribir_texto(destino + ".json", txt_json)
        alm.escribir_texto(destino + ".md", txt_md)
    print(f"Reporte: {a.reporte_dir}/reporte_{sello}.md (y copia en {a.curated_base}/_calidad/)")
    mal = [r["entidad"] for r in res if not r["cuadre_raw_igual_a_curated_mas_rechazadas_mas_versiones"] or r["curated_releido"] != r["curated"]]
    if mal:
        print("ATENCIÓN: no cuadra en", mal)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
