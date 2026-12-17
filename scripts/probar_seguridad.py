#!/usr/bin/env python3
"""Demuestra la seguridad: qué puede y qué NO puede hacer cada usuario (DW y fuente). Para la defensa.

Uso: python scripts/probar_seguridad.py [--host localhost] [--puerto-dw 5434] [--puerto-fuente 5433]
(dentro de tools: --host postgres-dw --host-fuente postgres-fuente --puerto-dw 5432 --puerto-fuente 5432)
Sale con código 1 si algún resultado no es el esperado.
"""
import argparse
import sys

ok_global = True


def intenta(dsn, sql, debe_funcionar, etiqueta):
    """Ejecuta `sql` con el usuario del dsn en una transacción que se deshace siempre."""
    global ok_global
    import psycopg2
    try:
        con = psycopg2.connect(dsn, connect_timeout=8)
    except Exception as e:
        resultado, detalle = False, "no conecta: " + str(e).strip().splitlines()[0]
        funciono = False
    else:
        try:
            cur = con.cursor()
            cur.execute(sql)
            if cur.description:
                cur.fetchmany(1)
            funciono, detalle = True, "permitido"
        except Exception as e:
            funciono, detalle = False, str(e).strip().splitlines()[0]
        finally:
            con.rollback()
            con.close()
    bien = funciono == debe_funcionar
    ok_global &= bien
    print(f"  [{'OK   ' if bien else 'FALLA'}] {etiqueta:<62} -> {'PERMITIDO' if funciono else 'DENEGADO '}  {'' if funciono else '(' + detalle + ')'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--host-fuente", default=None)
    ap.add_argument("--puerto-dw", type=int, default=5434)
    ap.add_argument("--puerto-fuente", type=int, default=5433)
    a = ap.parse_args()
    dw = lambda u, p: f"host={a.host} port={a.puerto_dw} dbname=dw user={u} password={p}"
    fu = lambda u, p: f"host={a.host_fuente or a.host} port={a.puerto_fuente} dbname=fuente user={u} password={p}"

    print("== DW: u_analista (rol_analista)")
    d = dw("u_analista", "analista_isw623")
    intenta(d, "SELECT * FROM dw.v_perdidas_zona_dia LIMIT 1", True, "leer la vista v_perdidas_zona_dia")
    intenta(d, "SELECT * FROM dw.mv_cubo_consumo LIMIT 1", True, "leer el cubo mv_cubo_consumo")
    intenta(d, "SELECT * FROM dw.fact_consumo_hora LIMIT 1", False, "leer la tabla de hechos fact_consumo_hora")
    intenta(d, "SELECT * FROM dw.dim_cliente LIMIT 1", False, "leer la dimensión dim_cliente")
    intenta(d, "CREATE TABLE dw.prueba (x int)", False, "crear una tabla en el esquema dw")
    intenta(d, "DELETE FROM dw.fact_consumo_hora", False, "borrar hechos")
    print("== DW: u_bi (Metabase)")
    d = dw("u_bi", "bi_isw623")
    intenta(d, "SELECT * FROM dw.v_pico_demanda LIMIT 1", True, "leer la vista v_pico_demanda")
    intenta(d, "SELECT * FROM dw.fact_factura LIMIT 1", False, "leer la tabla fact_factura")
    intenta(d, "CREATE TABLE dw.prueba (x int)", False, "crear objetos")
    print("== DW: u_etl (carga)")
    d = dw("u_etl", "etl_isw623")
    intenta(d, "SELECT count(*) FROM dw.fact_consumo_hora", True, "leer hechos")
    intenta(d, "UPDATE dw.dim_zona SET canton = canton", True, "actualizar una dimensión")
    intenta(d, "SELECT dw.refrescar_cubo()", True, "pedir el refresco del cubo (función SECURITY DEFINER)")
    intenta(d, "REFRESH MATERIALIZED VIEW dw.mv_cubo_consumo", False, "refrescar el cubo directamente (no es dueño)")
    intenta(d, "DROP TABLE dw.fact_consumo_hora", False, "borrar una tabla de hechos")
    intenta(d, "CREATE TABLE dw.prueba (x int)", False, "crear tablas")
    print("== DW: u_auditor")
    d = dw("u_auditor", "auditor_isw623")
    intenta(d, "SELECT * FROM dw.fact_consumo_hora LIMIT 1", True, "leer cualquier tabla")
    intenta(d, "UPDATE dw.dim_zona SET canton = canton", False, "modificar datos (solo lectura)")
    print("== Fuente: u_soporte (rol_soporte)")
    d = fu("u_soporte", "soporte_isw623")
    intenta(d, "SELECT * FROM clientes LIMIT 1", False, "leer la tabla clientes (datos personales)")
    intenta(d, "SELECT numero_servicio, nombre, direccion FROM v_clientes_enmascarado LIMIT 1", True, "leer clientes enmascarados")
    intenta(d, "SELECT * FROM facturas LIMIT 1", True, "leer facturas (sin datos personales)")
    intenta(d, "UPDATE zonas SET canton = canton", False, "modificar datos")
    print("== Sin credenciales válidas")
    intenta(dw("u_analista", "clave_incorrecta"), "SELECT 1", False, "conectar con contraseña incorrecta")

    # muestra del enmascarado
    import psycopg2
    try:
        cur = psycopg2.connect(fu("u_soporte", "soporte_isw623")).cursor()
        cur.execute("SELECT cliente_id, nombre, direccion, numero_servicio FROM v_clientes_enmascarado ORDER BY cliente_id LIMIT 3")
        print("\n  Muestra de lo que ve soporte:")
        for r in cur.fetchall():
            print("   ", r)
    except Exception:
        pass
    print("\nRESULTADO:", "TODO CUMPLE" if ok_global else "HAY FALLAS")
    return 0 if ok_global else 1


if __name__ == "__main__":
    sys.exit(main())
