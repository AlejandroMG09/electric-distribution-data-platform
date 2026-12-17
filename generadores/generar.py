#!/usr/bin/env python3
"""Generador determinista de datos sintéticos — ISW-623, Grupo 10 (distribución eléctrica).

Contrato: docs/contratos.md. Mismos --semilla, --escala, --inicio, --dias => salidas idénticas
(con las mismas versiones de numpy y Faker; ver requirements.txt). No usa reloj ni el RNG global.

Salidas (dentro de --salida, por defecto ./datos):
  fuente/{zonas,tarifas,clientes,medidores,facturas}.csv   -> PostgreSQL (COPY)
  mongo/averias.jsonl                                      -> MongoDB (extended JSON)
  entrada/{clima_diario,tarifas_vigentes}.csv              -> NiFi (ListFile/FetchFile)
  lecturas/lecturas.jsonl                                  -> productor Kafka
  verdad_terreno.json                                      -> respuestas correctas (NO se ingesta)
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import resource
import sys
import uuid
from pathlib import Path

import numpy as np

SEMILLA = 417631076  # 208740911 + 208890165
PSEUDO_SALT = os.environ.get("PSEUDO_SALT", "isw623-g10-salt")
NS_LECTURA = uuid.uuid5(uuid.NAMESPACE_DNS, "isw623-g10.lecturas_medidores")
INTERVALOS_DIA = 96
TS_FUENTE = dt.datetime(2026, 10, 1, 0, 0, 0)  # base de fecha_modificacion en la carga inicial

ZONAS = [  # (id, nombre, % de clientes, temp. máx. base °C)
    (1, "Quesada", 25, 29.0), (2, "Florencia", 12, 30.0), (3, "Aguas Zarcas", 14, 30.0),
    (4, "Venecia", 10, 29.5), (5, "Pital", 10, 31.0), (6, "La Fortuna", 14, 30.0),
    (7, "Cutris", 7, 32.0), (8, "Pocosol", 8, 32.0),
]
Z_PITAL, Z_POCOSOL = 5, 8
SEGMENTOS = ["residencial", "comercial", "industrial"]
MIX_SEG = [80, 15, 5]
MEDIA_DIA = np.array([9.0, 40.0, 300.0])           # kWh/día por segmento
FACTOR_LIM = [(0.4, 2.2), (0.4, 2.2), (0.5, 2.0)]  # límites del factor propio de cada cliente
TARIFAS = [(1, "T-RE", "Tarifa residencial", "residencial"),
           (2, "T-CO", "Tarifa comercial", "comercial"),
           (3, "T-IN", "Tarifa industrial", "industrial")]
# (codigo, cargo_fijo, precio_kwh) vigencia anterior y vigente
PRECIOS = {"T-RE": ((3200.0, 105.0), (3400.0, 112.5)),
           "T-CO": ((7500.0, 128.0), (7900.0, 136.0)),
           "T-IN": ((45000.0, 78.0), (47000.0, 83.0))}

ESCALAS = {  # clientes, días por defecto, averías
    "completa": dict(clientes=500, dias=30, averias=240, sobre=7, sub=3),
    "mini": dict(clientes=100, dias=7, averias=36, sobre=1, sub=1),
}
TASAS_LECT = dict(dup=0.005, neg=0.001, nulo=0.001, desconocido=0.0005, voltaje=0.003, kwh_alto=0.0005)
TASAS_FACT = dict(neg=0.005, venc=0.003, monto=0.01)
TASA_AVERIA = 0.03
TASA_CLIMA = dict(temp=0.01, dup=0.01)
PCT_PERDIDA_PITAL, PCT_PERDIDA_POCOSOL = 0.16, 0.12

ALIAS_SEG = {"residencial": ["Residencial", " residencial ", "RESIDENCIAL", "resid", "Resid."],
             "comercial": ["Comercial", "COMERCIAL", "comercial ", "com", "COM"],
             "industrial": ["Industrial", "INDUSTRIAL", " industrial", "ind", "IND."]}
TIPOS_AVERIA = ["falla_transformador", "caida_linea", "sobrecarga", "mantenimiento", "vegetacion", "otro"]
CAUSAS = ["lluvia", "viento", "equipo", "terceros", "desconocida"]
MATERIALES = [("CB-35", "cable 35mm"), ("TR-25", "transformador 25kVA"), ("AI-10", "aislador"),
              ("FU-15", "fusible 15A"), ("PO-12", "poste 12m")]
NOTAS = ["", "Se reemplazó el fusible.", "Árbol sobre la línea, se despejó.", "Revisión preventiva posterior.",
         "Cliente reporta parpadeo previo.", "Se requirió segunda cuadrilla.", "Sin novedad adicional."]


# ----------------------------------------------------------------------------------------- utilidades
def hms(t):  # datetime -> 'YYYY-MM-DD HH:MM:SS'
    return t.strftime("%Y-%m-%d %H:%M:%S")


def iso_z(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def escribir_csv(ruta, cabecera, filas):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cabecera)
        w.writerows(filas)


def normaliza(x):
    return x / x.sum()


def perfiles():
    """Perfiles diarios (96 intervalos de 15 min, hora CR) que suman 1."""
    h = (np.arange(INTERVALOS_DIA) + 0.5) / 4
    g = lambda m, s: np.exp(-0.5 * ((h - m) / s) ** 2)
    sig = lambda x: 1 / (1 + np.exp(-x))
    res_lv = normaliza(0.15 + 1.6 * g(19.5, 1.3) + 0.45 * g(7.0, 1.0))
    res_fs = normaliza(0.18 + 1.6 * g(19.5, 1.4) + 0.3 * g(12.5, 1.8) + 0.25 * g(9.0, 1.5))
    com = normaliza(0.10 + sig((h - 8.5) * 2.5) - sig((h - 17.5) * 2.5))
    ind = normaliza(1 + 0.08 * np.sin((h - 6) / 24 * 2 * np.pi))
    return res_lv, res_fs, com, ind


def calendario(dias):
    """Desfases (días desde --inicio) de los eventos sembrados."""
    if dias >= 30:
        cal = dict(sobre=9, sub=11, pital=14, ola=[11, 12], lluvia=[6, 7, 8, 19, 20, 21])
    elif dias == 7:
        cal = dict(sobre=2, sub=3, pital=4, ola=[4, 5], lluvia=[1, 2, 5])
    else:
        e = lambda o: min(dias - 1, round(o * dias / 30))
        cal = dict(sobre=e(9), sub=e(11), pital=e(14), ola=sorted({e(11), e(12)}),
                   lluvia=sorted({e(o) for o in (6, 7, 8, 19, 20, 21)}))
    return cal


def reparte(total, porcentajes):
    """Método del mayor resto: enteros que suman `total`."""
    exact = [total * p / sum(porcentajes) for p in porcentajes]
    base = [int(math.floor(x)) for x in exact]
    resto = total - sum(base)
    orden = sorted(range(len(exact)), key=lambda i: (-(exact[i] - base[i]), i))
    for i in orden[:resto]:
        base[i] += 1
    return base


def pseudo(numero_servicio):
    return hashlib.sha256((numero_servicio + PSEUDO_SALT).encode()).hexdigest()[:16]


def tasa_n(tasa, total):
    return int(round(tasa * total))


# ----------------------------------------------------------------------------------------- generación
def genera(args):
    semilla = args.semilla
    esc = ESCALAS[args.escala]
    N = esc["clientes"]
    D = args.dias or esc["dias"]
    inicio = dt.date.fromisoformat(args.inicio)
    cal = calendario(D)
    K = D * INTERVALOS_DIA
    nz = len(ZONAS)
    n_av = int(round(esc["averias"] * D / esc["dias"]))
    salida = Path(args.salida)

    rng_f = np.random.default_rng([semilla, 1])   # fuente
    rng_l = np.random.default_rng([semilla, 2])   # lecturas
    rng_a = np.random.default_rng([semilla, 3])   # averías
    rng_c = np.random.default_rng([semilla, 4])   # clima
    rng_d = np.random.default_rng([semilla, 5])   # defectos
    rng_x = np.random.default_rng([semilla, 6])   # facturas

    # ---- tiempo: t0 = medianoche de Costa Rica (UTC-6) del primer día, expresada en UTC
    t0 = dt.datetime(inicio.year, inicio.month, inicio.day, 6, 0, 0)
    ts_k = [iso_z(t0 + dt.timedelta(minutes=15 * k)) for k in range(K)]
    ts_epoch = (t0 - dt.datetime(1970, 1, 1)).total_seconds() + 900 * np.arange(K)
    fechas = [inicio + dt.timedelta(days=d) for d in range(D)]

    # ---- clientes
    from faker import Faker
    Faker.seed(semilla)
    fk = Faker("es_MX")
    cuenta_z = reparte(N, [z[2] for z in ZONAS])
    zona_cli = np.repeat([z[0] for z in ZONAS], cuenta_z)
    rng_f.shuffle(zona_cli)
    cuenta_s = reparte(N, MIX_SEG)
    seg_cli = np.repeat([0, 1, 2], cuenta_s)
    rng_f.shuffle(seg_cli)
    factor = np.array([np.clip(rng_f.lognormal(0, 0.25), *FACTOR_LIM[s]) for s in seg_cli])
    nums = rng_f.choice(9 * 10 ** 9, size=N, replace=False) + 10 ** 9
    numero_servicio = [f"{int(x):010d}" for x in nums]
    series = rng_f.choice(9_000_000, size=N + nz, replace=False) + 1_000_000
    dias_alta = rng_f.integers(0, (dt.date(2026, 6, 30) - dt.date(2015, 1, 1)).days, N)
    dias_inst = rng_f.integers(0, 30, N + nz)
    mod_seg = rng_f.integers(0, 3600, N + 5 * N + nz + 20)  # segundos de fecha_modificacion
    mod_i = iter(mod_seg.tolist())
    nom_z = {z[0]: z[1] for z in ZONAS}
    metros = rng_f.choice([50, 100, 150, 200, 250, 300], N)
    rumbo = rng_f.choice(["norte", "sur", "este", "oeste"], N)
    ref = rng_f.choice(["de la iglesia", "de la escuela", "de la plaza", "de la cancha", "del Ebais", "del cementerio"], N)

    clientes, medidores = [], []
    for i in range(N):
        cid = i + 1
        alta = dt.date(2015, 1, 1) + dt.timedelta(days=int(dias_alta[i]))
        nombre = f"{fk.first_name()} {fk.last_name()} {fk.last_name()}"
        direccion = f"{metros[i]} m {rumbo[i]} {ref[i]}, {nom_z[int(zona_cli[i])]}, San Carlos"
        clientes.append([cid, numero_servicio[i], nombre, direccion, int(zona_cli[i]), SEGMENTOS[seg_cli[i]],
                         int(seg_cli[i]) + 1, "activo", alta.isoformat(),
                         hms(TS_FUENTE + dt.timedelta(seconds=next(mod_i)))])
        inst = alta + dt.timedelta(days=int(dias_inst[i]))
        medidores.append([cid, f"SM-{series[i]}", "cliente", cid, int(zona_cli[i]), inst.isoformat(), "true",
                          hms(TS_FUENTE + dt.timedelta(seconds=next(mod_i)))])
    for j, z in enumerate(ZONAS):
        medidores.append([9000 + z[0], f"SM-{series[N + j]}", "cabecera", "", z[0], "2015-01-01", "true",
                          hms(TS_FUENTE + dt.timedelta(seconds=next(mod_i)))])
    zonas_rows = [[z[0], z[1], "San Carlos", hms(TS_FUENTE)] for z in ZONAS]
    tarifas_rows = [[t[0], t[1], t[2], t[3], hms(TS_FUENTE)] for t in TARIFAS]
    seudo = [pseudo(c[1]) for c in clientes]

    # ---- clientes atípicos (elegidos con rng_d, antes que los defectos)
    res_idx = np.flatnonzero(seg_cli == 0)
    cand_sobre = [i for i in res_idx if 1.1 <= factor[i] <= 1.5]
    sobre = sorted(int(x) for x in rng_d.choice(cand_sobre, esc["sobre"], replace=False))
    cand_sub = [i for i in res_idx if zona_cli[i] == Z_PITAL and i not in sobre]
    sub = sorted(int(x) for x in rng_d.choice(cand_sub, esc["sub"], replace=False))

    # ---- clima (diario por zona)
    es_lluvia = np.zeros(D, bool)
    es_lluvia[cal["lluvia"]] = True
    es_ola = np.zeros(D, bool)
    es_ola[cal["ola"]] = True
    base_t = np.array([z[3] for z in ZONAS])
    tmax = np.round(base_t[None, :] + rng_c.normal(0, 0.9, (D, nz)) - 2.0 * es_lluvia[:, None] + 5.0 * es_ola[:, None], 1)
    tmin = np.round(tmax - rng_c.uniform(6, 10, (D, nz)), 1)
    fuerte = rng_c.uniform(25, 70, (D, nz))
    leve = np.where(rng_c.random((D, nz)) < 0.25, rng_c.uniform(1, 15, (D, nz)), 0.0)
    lluvia_mm = np.round(np.where(es_lluvia[:, None], fuerte, leve), 1)
    humedad = np.clip(np.round(68 + 0.4 * lluvia_mm + rng_c.normal(0, 4, (D, nz))), 50, 100).astype(int)

    # ---- lecturas de clientes (matriz N x K, kWh por intervalo de 15 min)
    res_lv, res_fs, com, ind = perfiles()
    M = np.zeros((N + nz, K))
    sig_ruido = 0.12
    for d in range(D):
        dow = fechas[d].weekday()
        fs = dow >= 5
        mult = np.where(seg_cli == 0, 1.05 if fs else 1.0,
                        np.where(seg_cli == 1, (0.55 if dow == 5 else 0.30) if fs else 1.0, 0.9 if fs else 1.0))
        temp = np.where(seg_cli == 0, 1 + 0.025 * np.maximum(0, tmax[d][zona_cli - 1] - 28), 1.0)
        atip = np.ones(N)
        if d >= cal["sobre"]:
            atip[sobre] = 3.0
        if d >= cal["sub"]:
            atip[sub] = 0.05
        diario = MEDIA_DIA[seg_cli] * factor * mult * temp * atip
        S = np.stack([res_fs if fs else res_lv, com, ind])[seg_cli]
        ruido = rng_l.lognormal(-0.5 * sig_ruido ** 2, sig_ruido, (N, INTERVALOS_DIA))
        M[:N, d * INTERVALOS_DIA:(d + 1) * INTERVALOS_DIA] = np.round(diario[:, None] * S * ruido, 3)

    # ---- averías (y su efecto sobre las lecturas)
    pesos_dia = np.where(es_lluvia, 3.0, 1.0)
    dia_av = rng_a.choice(D, n_av, p=pesos_dia / pesos_dia.sum())
    pesos_z = np.array(cuenta_z, float) * np.array([2.0 if z[0] in (3, 6) else 1.0 for z in ZONAS])
    zona_av = rng_a.choice(nz, n_av, p=pesos_z / pesos_z.sum()) + 1
    min_av = rng_a.integers(0, 1440, n_av)
    dur_av = np.clip(np.round(rng_a.lognormal(math.log(90), 0.6, n_av)), 15, 720).astype(int)
    frac_av = np.clip(rng_a.lognormal(math.log(0.10), 0.7, n_av), 0.02, 0.6)
    u_abierta = rng_a.random(n_av)
    orden = np.lexsort((zona_av, min_av, dia_av))
    averias = []
    t0_epoch = (t0 - dt.datetime(1970, 1, 1)).total_seconds()
    for n, j in enumerate(orden):
        z = int(zona_av[j])
        rep = t0 + dt.timedelta(minutes=int(dia_av[j]) * 1440 + int(min_av[j]))
        abierta = bool(dia_av[j] >= D - 1 and u_abierta[j] < 0.4)
        rest = None if abierta else rep + dt.timedelta(minutes=int(dur_av[j]))
        miembros = np.flatnonzero(zona_cli == z)
        n_aff = max(1, int(round(frac_av[j] * len(miembros))))
        afect = sorted(int(x) for x in rng_a.choice(miembros, min(n_aff, len(miembros)), replace=False))
        k_lo = max(0, int((rep - t0).total_seconds() // 900))
        k_hi = K if rest is None else min(K, int(math.ceil((rest - t0).total_seconds() / 900)))
        if k_hi > k_lo:
            M[np.array(afect), k_lo:k_hi] = 0.0
        averias.append(dict(n=n + 1, zona=z, rep=rep, rest=rest, afect=afect, frac=float(frac_av[j])))

    # ---- cabeceras de zona: Σ clientes de la zona × (1 + pérdida) × ruido
    base_perd = rng_f.uniform(0.04, 0.06, nz)
    k_pital = cal["pital"] * INTERVALOS_DIA
    perdida = np.tile(base_perd[:, None], (1, K))
    perdida[Z_PITAL - 1, k_pital:] = PCT_PERDIDA_PITAL
    perdida[Z_POCOSOL - 1, :] = PCT_PERDIDA_POCOSOL
    for j in range(nz):
        suma = M[:N][zona_cli == j + 1].sum(axis=0)
        M[N + j] = np.round(suma * (1 + perdida[j]) * (1 + rng_l.normal(0, 0.002, K)), 3)
    assert M[:N].max() <= 15, "lectura limpia de cliente > 15 kWh: ajustar perfiles"

    # métricas "verdad" sobre datos limpios
    kwh_dia = M[:N].reshape(N, D, INTERVALOS_DIA).sum(axis=(0, 2))
    top2 = sorted(int(x) for x in np.argsort(-kwh_dia)[:2])
    sistema = M[:N].sum(axis=0)
    pico_hora = {fechas[d].isoformat(): int(np.argmax(sistema[d * 96:(d + 1) * 96].reshape(24, 4).sum(axis=1))) for d in range(D)}

    # ---- facturas (4 periodos: 3 meses previos + mes de --inicio)
    primero = lambda y, m: dt.date(y, m, 1)
    def mes_mas(f, n):
        m = f.month - 1 + n
        return dt.date(f.year + m // 12, m % 12 + 1, 1)
    mes0 = primero(inicio.year, inicio.month)
    periodos = [mes_mas(mes0, -3 + i) for i in range(4)]
    ult = mes0
    dias_mes = lambda f: (mes_mas(f, 1) - f).days
    kwh_oct_cli = M[:N].sum(axis=1)
    facturas = []
    fid = 0
    for pi, pf in enumerate(periodos):
        vig = 1 if pf == ult else 0
        emision = mes_mas(pf, 1).replace(day=5)
        for i in range(N):
            fid += 1
            if pf == ult:
                kwh = kwh_oct_cli[i] * (1 + rng_x.uniform(-0.005, 0.005))
            else:
                kwh = MEDIA_DIA[seg_cli[i]] * factor[i] * dias_mes(pf) * rng_x.lognormal(0, 0.06)
            kwh = round(float(kwh), 2)
            cargo, precio = PRECIOS[TARIFAS[seg_cli[i]][1]][vig]
            m_en = round(kwh * precio, 2)
            u = rng_x.random()
            estado = ("pagada" if u < 0.55 else "pendiente") if pf == ult else ("pagada" if u < 0.88 else "vencida")
            facturas.append([fid, i + 1, pf.strftime("%Y-%m"), emision.isoformat(),
                             (emision + dt.timedelta(days=20)).isoformat(), kwh, m_en, cargo,
                             round(m_en + cargo, 2), estado,
                             hms(TS_FUENTE + dt.timedelta(seconds=next(mod_i)))])
    # defectos de facturas (conjuntos disjuntos)
    nf = len(facturas)
    libres = np.arange(nf)
    def toma(n, libres):
        elegido = np.sort(rng_d.choice(libres, n, replace=False))
        return elegido, np.setdiff1d(libres, elegido, assume_unique=True)
    f_neg, libres = toma(tasa_n(TASAS_FACT["neg"], nf), libres)
    f_venc, libres = toma(tasa_n(TASAS_FACT["venc"], nf), libres)
    f_monto, libres = toma(tasa_n(TASAS_FACT["monto"], nf), libres)
    for i in f_neg:
        facturas[i][5] = -abs(facturas[i][5])
    for i in f_venc:
        facturas[i][4] = (dt.date.fromisoformat(facturas[i][3]) - dt.timedelta(days=5)).isoformat()
    for i in f_monto:
        facturas[i][8] = round(facturas[i][8] + float(rng_d.uniform(100, 5000)), 2)

    # ---- clientes: segmento sucio 5 %
    n_sucio = tasa_n(0.05, N)
    sucios = np.sort(rng_d.choice(N, n_sucio, replace=False))
    for i in sucios:
        clientes[i][5] = str(rng_d.choice(ALIAS_SEG[SEGMENTOS[seg_cli[i]]]))

    # ---- lecturas: filas planas (time-major) y defectos sobre medidores de cliente
    nm = N + nz
    ids_med = np.concatenate([np.arange(1, N + 1), 9000 + np.arange(1, nz + 1)])
    total = K * nm
    med = np.tile(ids_med, K)
    kk = np.repeat(np.arange(K), nm)
    kwh = M.T.ravel().copy()
    dem = np.round(kwh * 4 * (1 + rng_l.uniform(0, 0.25, total)), 3)
    dem = np.maximum(dem, np.round(kwh * 4, 3))
    volt = np.round(np.clip(rng_l.normal(120, 2, total), 112, 128), 1)
    retraso = np.where(rng_l.random(total) < 0.02, rng_l.uniform(1, 7200, total), 0.0)
    es_cli = med < 9000
    n_cli = N * K
    usado = ~es_cli
    atipicos_ids = np.array([i + 1 for i in sobre + sub])
    usado |= np.isin(med, atipicos_ids)  # los atípicos de la verdad de terreno no reciben defectos
    nulo = np.zeros(total, bool)
    def sel(n):
        nonlocal usado
        elegido = np.sort(rng_d.choice(np.flatnonzero(~usado), n, replace=False))
        usado[elegido] = True
        return elegido
    # medidor desconocido: timestamps distintos (evita ambigüedad con RC-02)
    n_unk = tasa_n(TASAS_LECT["desconocido"], n_cli)
    ks = rng_d.choice(K, n_unk, replace=False)
    unk = []
    for k in np.sort(ks):
        while True:
            idx = int(k) * nm + int(rng_d.integers(0, N))
            if not usado[idx]:
                usado[idx] = True
                unk.append(idx)
                break
    unk = np.array(unk)
    r_neg = sel(tasa_n(TASAS_LECT["neg"], n_cli))
    r_nulo = sel(tasa_n(TASAS_LECT["nulo"], n_cli))
    r_volt = sel(tasa_n(TASAS_LECT["voltaje"], n_cli))
    r_alto = sel(tasa_n(TASAS_LECT["kwh_alto"], n_cli))
    r_dup = sel(tasa_n(TASAS_LECT["dup"], n_cli))
    kwh[r_neg] = -np.round(np.abs(kwh[r_neg]) + 0.01, 3)
    nulo[r_nulo] = True
    med[unk] = 99999
    baja = rng_d.random(len(r_volt)) < 0.5
    volt[r_volt] = np.round(np.where(baja, rng_d.uniform(95, 107.5, len(r_volt)), rng_d.uniform(132.5, 145, len(r_volt))), 1)
    kwh_antes = kwh[r_alto].copy()
    kwh[r_alto] = np.round(rng_d.uniform(15.5, 40, len(r_alto)), 3)
    dem[r_alto] = np.round(kwh[r_alto] * 4 * (1 + rng_d.uniform(0, 0.25, len(r_alto))), 3)
    # el pico es consumo real marcado para revisión (no una pérdida): la cabecera de la zona lo ve también
    k_alto = r_alto // nm
    z_alto = zona_cli[med[r_alto] - 1]
    h_idx = k_alto * nm + N + z_alto - 1
    np.add.at(kwh, h_idx, np.round((kwh[r_alto] - kwh_antes) * (1 + perdida[z_alto - 1, k_alto]), 3))
    kwh[h_idx] = np.round(kwh[h_idx], 3)
    dem[h_idx] = np.maximum(dem[h_idx], np.round(kwh[h_idx] * 4, 3))

    # filas duplicadas (misma lectura, llegan más tarde)
    idx_all = np.concatenate([np.arange(total), r_dup])
    emit = np.concatenate([ts_epoch[kk] + retraso, ts_epoch[kk[r_dup]] + rng_d.uniform(60, 10800, len(r_dup))])
    orden_emit = np.argsort(emit, kind="stable")
    stats_lect = dict(base=int(total), duplicadas=int(len(r_dup)), emitidas=int(total + len(r_dup)))

    # ---- averías -> documentos Mongo (con defectos 3 %)
    n_av_mal = tasa_n(TASA_AVERIA, n_av)
    malas = sorted(int(x) for x in rng_d.choice(n_av, n_av_mal, replace=False)) if n_av_mal else []
    docs = []
    for a in averias:
        j = a["n"] - 1
        sev = 4 if a["frac"] > 0.4 else 3 if a["frac"] > 0.2 else 2 if a["frac"] > 0.08 else 1
        tipo = str(rng_a.choice(TIPOS_AVERIA, p=[.22, .26, .18, .10, .16, .08]))
        lluvia_d = es_lluvia[int((a["rep"] - t0).total_seconds() // 86400)]
        causa = str(rng_a.choice(CAUSAS, p=[.60, .15, .10, .07, .08] if lluvia_d else [.10, .20, .35, .15, .20]))
        cuad = f"C-{int(rng_a.integers(1, 6)):02d}"
        integ = int(rng_a.integers(2, 5))
        mats = []
        for _ in range(int(rng_a.integers(0, 4))):
            cod, desc = MATERIALES[int(rng_a.integers(0, len(MATERIALES)))]
            mats.append({"codigo": cod, "descripcion": desc, "cantidad": int(rng_a.integers(1, 100))})
        reps = []
        for _ in range(int(rng_a.integers(0, 4))):
            cli = a["afect"][int(rng_a.integers(0, len(a["afect"])))] + 1
            reps.append({"cliente_id": cli, "canal": str(rng_a.choice(["telefono", "app", "web"])),
                         "ts": {"$date": iso_z(a["rep"] + dt.timedelta(minutes=int(rng_a.integers(1, 30))))}})
        nota = NOTAS[int(rng_a.integers(0, len(NOTAS)))]
        doc = {"_id": f"AV-{a['n']:06d}", "zona_id": a["zona"], "reportada_en": {"$date": iso_z(a["rep"])},
               "restablecida_en": None if a["rest"] is None else {"$date": iso_z(a["rest"])},
               "tipo": tipo, "causa": causa, "severidad": sev, "clientes_afectados": len(a["afect"]),
               "cuadrilla": {"id": cuad, "integrantes": integ}, "materiales": mats, "reportes_clientes": reps,
               "notas": nota,
               "fecha_modificacion": {"$date": iso_z((a["rest"] or a["rep"]) + dt.timedelta(minutes=5))}}
        docs.append(doc)
    defecto_av = {}
    for orden_mal, j in enumerate(malas):
        d_ = docs[j]
        if orden_mal % 2 == 0:  # restablecida antes de reportada
            rep = dt.datetime.strptime(d_["reportada_en"]["$date"], "%Y-%m-%dT%H:%M:%SZ")
            d_["restablecida_en"] = {"$date": iso_z(rep - dt.timedelta(minutes=45))}
            defecto_av[d_["_id"]] = "restablecida_antes_de_reportada"
        else:
            d_["zona_id"] = None
            defecto_av[d_["_id"]] = "zona_nula"

    # ---- clima (filas fecha x zona) y defectos
    clima = []
    for d in range(D):
        for j in range(nz):
            clima.append([fechas[d].isoformat(), j + 1, float(tmax[d, j]), float(tmin[d, j]),
                          float(lluvia_mm[d, j]), int(humedad[d, j])])
    nc = len(clima)
    libres_c = np.arange(nc)
    c_temp, libres_c = toma(tasa_n(TASA_CLIMA["temp"], nc) or 1, libres_c) if nc else (np.array([], int), libres_c)
    c_dup, libres_c = toma(tasa_n(TASA_CLIMA["dup"], nc) or 1, libres_c)
    for i in c_temp:
        clima[i][2] = float(np.round(rng_d.choice([rng_d.uniform(46, 58), rng_d.uniform(-3, 4.5)]), 1))
    clima_dup = [list(clima[i]) for i in c_dup]
    clima_final = clima + clima_dup

    # ---- tarifas vigentes (CSV)
    fin_ant = (ult - dt.timedelta(days=1)).isoformat()
    tv = []
    for _, cod, _, _ in TARIFAS:
        (c0, p0), (c1, p1) = PRECIOS[cod]
        tv.append([cod, periodos[0].isoformat(), fin_ant, c0, p0])
        tv.append([cod, ult.isoformat(), "", c1, p1])

    # ---- escritura
    f_dir = salida / "fuente"
    escribir_csv(f_dir / "zonas.csv", ["zona_id", "nombre", "canton", "fecha_modificacion"], zonas_rows)
    escribir_csv(f_dir / "tarifas.csv", ["tarifa_id", "codigo", "nombre", "segmento_objetivo", "fecha_modificacion"], tarifas_rows)
    escribir_csv(f_dir / "clientes.csv", ["cliente_id", "numero_servicio", "nombre", "direccion", "zona_id", "segmento",
                                          "tarifa_id", "estado", "fecha_alta", "fecha_modificacion"], clientes)
    escribir_csv(f_dir / "medidores.csv", ["medidor_id", "serie", "tipo", "cliente_id", "zona_id", "fecha_instalacion",
                                           "activo", "fecha_modificacion"], medidores)
    escribir_csv(f_dir / "facturas.csv", ["factura_id", "cliente_id", "periodo", "fecha_emision", "fecha_vencimiento",
                                          "kwh_facturados", "monto_energia_crc", "cargo_fijo_crc", "monto_total_crc",
                                          "estado", "fecha_modificacion"], facturas)
    (salida / "mongo").mkdir(parents=True, exist_ok=True)
    with open(salida / "mongo" / "averias.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for d_ in docs:
            f.write(json.dumps(d_, ensure_ascii=False, separators=(",", ":")) + "\n")
    escribir_csv(salida / "entrada" / "clima_diario.csv",
                 ["fecha", "zona_id", "temp_max_c", "temp_min_c", "lluvia_mm", "humedad_pct"], clima_final)
    escribir_csv(salida / "entrada" / "tarifas_vigentes.csv",
                 ["tarifa_codigo", "vigente_desde", "vigente_hasta", "cargo_fijo_crc", "precio_kwh_crc"], tv)

    (salida / "lecturas").mkdir(parents=True, exist_ok=True)
    plantilla = '{"lectura_id":"%s","medidor_id":%d,"ts":"%s","kwh_intervalo":%s,"demanda_kw":%.3f,"voltaje_v":%.1f}\n'
    with open(salida / "lecturas" / "lecturas.jsonl", "w", encoding="ascii", newline="\n") as f:
        for ini in range(0, len(orden_emit), 100_000):
            sl = idx_all[orden_emit[ini:ini + 100_000]]
            m_l, k_l, kw_l, de_l, vo_l, nu_l = (med[sl].tolist(), kk[sl].tolist(), kwh[sl].tolist(),
                                                dem[sl].tolist(), volt[sl].tolist(), nulo[sl].tolist())
            f.write("".join(
                plantilla % (uuid.uuid5(NS_LECTURA, f"{m}|{ts_k[k]}"), m, ts_k[k],
                             "null" if nu else "%.3f" % kw, de, vo)
                for m, k, kw, de, vo, nu in zip(m_l, k_l, kw_l, de_l, vo_l, nu_l)))

    # ---- verdad de terreno
    esp = dict(
        lecturas_emitidas=stats_lect["emitidas"],
        RC01_rechazadas_kwh_invalido=int(len(r_neg) + len(r_nulo)),
        RC02_rechazadas_duplicado=int(len(r_dup)),
        RC03_rechazadas_medidor_desconocido=int(len(unk)),
        RC04_marcadas_voltaje_fuera_rango=int(len(r_volt)),
        RC04_marcadas_kwh_atipico=int(len(r_alto)),
        lecturas_curated=int(total - len(r_neg) - len(r_nulo) - len(unk)),
        RC05_segmento_corregido=int(n_sucio),
        RC06_rechazadas_factura_inconsistente=int(len(f_neg) + len(f_venc)),
        RC07_marcadas_monto_no_cuadra=int(len(f_monto)),
        facturas_curated=int(nf - len(f_neg) - len(f_venc)),
        RC08_rechazadas_averia_invalida=int(n_av_mal),
        averias_curated=int(n_av - n_av_mal),
        RC09_rechazadas_temp_fuera_rango=int(len(c_temp)),
        RC09_rechazadas_duplicado=int(len(c_dup)),
        clima_curated=int(nc - len(c_temp)),
    )
    perd_real = {}
    for j in range(nz):
        suma = M[:N][zona_cli == j + 1].sum(axis=0)
        r = M[N + j] / np.where(suma > 0, suma, np.nan) - 1
        perd_real[str(j + 1)] = dict(nombre=ZONAS[j][1],
                                     pct_antes=round(float(np.nanmean(r[:k_pital])) * 100, 2) if k_pital else None,
                                     pct_desde_fecha_pital=round(float(np.nanmean(r[k_pital:])) * 100, 2))
    verdad = {
        "semilla": semilla, "escala": args.escala, "inicio": inicio.isoformat(), "dias": D,
        "nota_ts": "ts = inicio del intervalo de 15 min, en UTC; la hora de Costa Rica es UTC-6",
        "conteos": {"zonas": nz, "tarifas": 3, "clientes": N, "medidores": nm, "facturas": nf,
                    "averias": n_av, "clima_filas_con_duplicados": len(clima_final), "tarifas_vigentes": len(tv),
                    "lecturas_base": stats_lect["base"], "lecturas_emitidas": stats_lect["emitidas"]},
        "calendario": {"desfases_en_dias": cal,
                       "ola_de_calor": [fechas[d].isoformat() for d in cal["ola"]],
                       "lluvia_fuerte": [fechas[d].isoformat() for d in cal["lluvia"]],
                       "sobreconsumo_desde": fechas[cal["sobre"]].isoformat(),
                       "subregistro_desde": fechas[cal["sub"]].isoformat(),
                       "perdida_pital_desde": fechas[cal["pital"]].isoformat()},
        "clientes_atipicos": (
            [dict(cliente_id=i + 1, cliente_pseudo=seudo[i], zona_id=int(zona_cli[i]), tipo="sobreconsumo",
                  desde=fechas[cal["sobre"]].isoformat(), multiplicador=3.0) for i in sobre] +
            [dict(cliente_id=i + 1, cliente_pseudo=seudo[i], zona_id=int(zona_cli[i]), tipo="subregistro",
                  desde=fechas[cal["sub"]].isoformat(), multiplicador=0.05) for i in sub]),
        "zonas_con_perdida_anomala": [
            dict(zona_id=Z_PITAL, nombre="Pital", desde=fechas[cal["pital"]].isoformat(), pct_pactado=16.0),
            dict(zona_id=Z_POCOSOL, nombre="Pocosol", desde=inicio.isoformat(), pct_pactado=12.0)],
        "perdida_real_media_pct_por_zona": perd_real,
        "dias_mayor_demanda_clientes_kwh": [fechas[d].isoformat() for d in top2],
        "hora_pico_cr_por_dia": pico_hora,
        "averias_defectuosas": defecto_av,
        "defectos_inyectados": {
            "lecturas": dict(duplicadas=len(r_dup), kwh_negativo=len(r_neg), kwh_nulo=len(r_nulo),
                             medidor_99999=len(unk), voltaje_fuera_rango=len(r_volt), kwh_mayor_15=len(r_alto)),
            "clientes": dict(segmento_sucio=n_sucio),
            "facturas": dict(kwh_negativo=len(f_neg), vencimiento_antes_de_emision=len(f_venc), monto_no_cuadra=len(f_monto)),
            "averias": dict(invalidas=n_av_mal),
            "clima": dict(temp_fuera_rango=len(c_temp), duplicadas=len(c_dup))},
        "esperado_calidad": esp,
        "pseudo": {"salt_por_defecto": "isw623-g10-salt", "formula": "sha256(numero_servicio||salt)[:16]"},
    }
    with open(salida / "verdad_terreno.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(verdad, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return verdad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--escala", choices=list(ESCALAS), default="completa")
    ap.add_argument("--semilla", type=int, default=SEMILLA)
    ap.add_argument("--inicio", default="2026-10-01", help="primer día (hora de Costa Rica), AAAA-MM-DD")
    ap.add_argument("--dias", type=int, default=0, help="por defecto 30 (completa) o 7 (mini)")
    ap.add_argument("--salida", default="datos")
    args = ap.parse_args()
    v = genera(args)
    c = v["conteos"]
    print(f"escala={v['escala']} semilla={v['semilla']} inicio={v['inicio']} dias={v['dias']}")
    print("conteos:", json.dumps(c, ensure_ascii=False))
    print("defectos:", json.dumps(v["defectos_inyectados"], ensure_ascii=False))
    print("dias de mayor demanda:", v["dias_mayor_demanda_clientes_kwh"], "| ola de calor:", v["calendario"]["ola_de_calor"])
    print("perdida media % por zona:", {z: (d["pct_antes"], d["pct_desde_fecha_pital"]) for z, d in v["perdida_real_media_pct_por_zona"].items()})
    print(f"memoria pico: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
    print(f"salida: {Path(args.salida).resolve()}")


if __name__ == "__main__":
    sys.exit(main())
