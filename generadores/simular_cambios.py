#!/usr/bin/env python3
"""Simula cambios en la fuente PostgreSQL para probar la extracción incremental de NiFi.

Actualiza N filas al azar de una tabla y fija fecha_modificacion = now(). NiFi (QueryDatabaseTableRecord con
Maximum-value Column = fecha_modificacion) debe traer exactamente esas N filas en la siguiente corrida.
Uso: python generadores/simular_cambios.py [--n 100] [--tabla clientes|medidores|facturas]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cargar_fuentes import pg_dsn  # noqa: E402

CAMBIO = {  # tabla -> (columna, SQL del nuevo valor)
    "clientes": ("estado", "CASE WHEN estado = 'activo' THEN 'suspendido' ELSE 'activo' END"),
    "medidores": ("activo", "NOT activo"),
    "facturas": ("estado", "CASE WHEN estado = 'pagada' THEN 'pendiente' ELSE 'pagada' END"),
}
PK = {"clientes": "cliente_id", "medidores": "medidor_id", "facturas": "factura_id"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--tabla", choices=list(CAMBIO), default="clientes")
    a = ap.parse_args()
    import psycopg2
    col, nuevo = CAMBIO[a.tabla]
    pk = PK[a.tabla]
    con = psycopg2.connect(**pg_dsn())
    with con, con.cursor() as cur:
        cur.execute(f"""UPDATE {a.tabla} SET {col} = {nuevo}, fecha_modificacion = now()
                        WHERE {pk} IN (SELECT {pk} FROM {a.tabla} ORDER BY random() LIMIT %s)""", (a.n,))
        print(f"{a.tabla}: {cur.rowcount} filas actualizadas ({col} cambiado, fecha_modificacion = now())")
    con.close()


if __name__ == "__main__":
    sys.exit(main())
