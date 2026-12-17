"""DAG `dw_distribucion_electrica`: curated (Parquet en MinIO) -> DW PostgreSQL -> cubo OLAP.

  [calidad_a_curated (opcional)] -> cargar_dimensiones -> cargar_hechos -> validar_cuadre -> refrescar_cubo

Sin horario (se dispara a mano o con el disparador del lake). Idempotente: se puede ejecutar N veces. Si validar_cuadre falla,
el DW queda cargado pero el cubo NO se refresca (el dashboard sigue mostrando el último estado coherente).
La lógica vive en dw_lib.py (misma carpeta) para poder probarla sin Airflow.

Variables de entorno (las define el servicio airflow del compose): DW_DSN, CURATED_GLOB, S3_ENDPOINT, S3_KEY, S3_SECRET.
Opcional: CALIDAD_CMD = comando que reconstruye curated desde raw (p. ej. "python /opt/airflow/calidad/ejecutar_calidad.py ...");
si no está definido, la tarea calidad_a_curated no hace nada y se asume que curated ya está listo.
"""
import os
import sys
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator
from airflow.operators.python import PythonOperator

sys.path.insert(0, os.path.dirname(__file__))
import dw_lib  # noqa: E402


def _log(msg):
    print(msg, flush=True)


def t_dimensiones():
    dw_lib.cargar_dimensiones(log=_log)


def t_hechos():
    dw_lib.cargar_hechos(log=_log)


def t_cuadre():
    dw_lib.validar_cuadre(log=_log)


def t_cubo():
    dw_lib.refrescar_cubo(log=_log)


with DAG(
    dag_id="dw_distribucion_electrica",
    description="Carga el DW estrella desde curated, valida el cuadre y refresca el cubo",
    start_date=datetime(2026, 11, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    default_args={"owner": "grupo10", "retries": 1, "retry_delay": timedelta(minutes=1)},
    tags=["isw623", "dw", "electrica"],
) as dag:
    calidad = BashOperator(
        task_id="calidad_a_curated",
        bash_command='if [ -n "${CALIDAD_CMD:-}" ]; then echo "Ejecutando: $CALIDAD_CMD"; bash -c "$CALIDAD_CMD"; '
                     'else echo "CALIDAD_CMD no definido: se asume curated ya generado"; fi',
        env={"CALIDAD_CMD": os.environ.get("CALIDAD_CMD", "")},
        append_env=True,
    )
    dims = PythonOperator(task_id="cargar_dimensiones", python_callable=t_dimensiones)
    hechos = PythonOperator(task_id="cargar_hechos", python_callable=t_hechos)
    cuadre = PythonOperator(task_id="validar_cuadre", python_callable=t_cuadre, retries=0)
    cubo = PythonOperator(task_id="refrescar_cubo", python_callable=t_cubo)

    calidad >> dims >> hechos >> cuadre >> cubo
