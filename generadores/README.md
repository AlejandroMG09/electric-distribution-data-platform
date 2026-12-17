# Generadores de datos (entrega J1)

Datos **sintéticos y deterministas** del caso *Distribución eléctrica* (Grupo 10). Semilla por defecto
`417631076` (= 208740911 + 208890165). Contrato completo: [`docs/contratos.md`](../docs/contratos.md).

| Script | Qué hace |
|---|---|
| `generar.py` | Crea todos los datos en `datos/` (sin servicios; solo numpy y Faker) |
| `verificar_datos.py` | Comprueba que los datos cumplen el contrato (reglas de calidad y las 3 preguntas del caso) |
| `cargar_fuentes.py` | Aplica `sql/fuente/01_ddl.sql`, carga PostgreSQL (`COPY`) y MongoDB. Idempotente |
| `productor_kafka.py` | Publica lecturas en el tópico `lecturas_medidores` (`historico` o `vivo`) |
| `simular_cambios.py` | Cambia N filas de la fuente con `fecha_modificacion = now()` (prueba del incremental de NiFi) |

## Comandos (desde la raíz del repo, con el stack levantado)

```bash
docker compose build tools                                   # una vez (trae numpy y Faker)
docker compose run --rm tools python generadores/generar.py --escala completa      # ≈ 10 s, ≈ 250 MB de RAM
docker compose run --rm tools python generadores/verificar_datos.py                # debe terminar en TODO CUMPLE EL CONTRATO
docker compose run --rm tools python generadores/cargar_fuentes.py                 # PostgreSQL + MongoDB
docker compose run --rm tools python generadores/productor_kafka.py --modo historico --eventos-por-seg 5000
docker compose run --rm tools python generadores/productor_kafka.py --modo vivo --cada 5
docker compose run --rm tools python generadores/simular_cambios.py --n 100 --tabla clientes
```

Con `--escala mini` (100 clientes, 7 días) todo corre en segundos; sirve para depurar sin cargar el stack.
Sin Docker: `pip install -r generadores/requirements.txt` y los mismos scripts con `python` (usa `localhost` y los puertos del compose:
PostgreSQL fuente 5433, MongoDB 27017, Kafka 29092).

## Qué se obtiene

| | `completa` | `mini` |
|---|---|---|
| Clientes / medidores (cliente + 8 de cabecera) | 500 / 508 | 100 / 108 |
| Días (desde 2026-10-01, lecturas cada 15 min) | 30 | 7 |
| Lecturas base (sin duplicados) | **1 463 040** | **72 576** |
| Líneas en `lecturas.jsonl` (con duplicados inyectados) | 1 470 240 | 72 912 |
| Facturas / averías / filas de clima | 2 000 / 240 / 242 | 400 / 36 / 57 |

Archivos creados en `datos/` (está en `.gitignore`):
`fuente/*.csv` (5 tablas), `mongo/averias.jsonl`, `entrada/clima_diario.csv`, `entrada/tarifas_vigentes.csv`
(estos dos los toma NiFi desde `/data/entrada`), `lecturas/lecturas.jsonl` y `verdad_terreno.json`.

`verdad_terreno.json` **no se ingesta**: guarda las respuestas correctas (zonas con pérdidas anómalas, clientes atípicos,
ola de calor, conteos exactos de defectos y los resultados esperados de cada regla de calidad) para validar la calidad y el dashboard.

## Reproducibilidad

Mismos `--semilla`, `--escala`, `--inicio` y `--dias` ⇒ archivos idénticos byte a byte (comprobado con `sha256sum`, en Python 3.12 y 3.14).
Por eso `requirements.txt` y `Dockerfile.tools` fijan `numpy==2.5.5` y `Faker==40.63.0`. Otra semilla produce otros datos con los mismos patrones.

## Resultado de la verificación (escala completa)

Pico diario entre 18 y 21 h en 30 de 30 días · los 2 días de mayor demanda son la ola de calor (12 y 13-oct) ·
pérdidas > 10 % solo en Pital (desde el 15-oct) y Pocosol (todo el periodo) · los 10 clientes atípicos detectados y 0 falsos positivos ·
conteos de RC-01…RC-09 iguales a `verdad_terreno.json`.

## Caché de última lectura en Redis (`cache_ultima_lectura.py`)
Mantiene `ultima_lectura:<medidor_id>` con el evento más reciente de cada medidor. Es "último por `ts`", no por llegada: un evento atrasado no pisa a uno más nuevo (Lua atómico). Ignora kwh nulo/negativo y el medidor 99999.
```bash
docker compose run --rm tools python generadores/cache_ultima_lectura.py                     # lee de Kafka (grupo redis-cache) y queda corriendo
docker compose run --rm tools python generadores/cache_ultima_lectura.py --salir-si-vacio 15 # termina tras 15 s sin mensajes (útil en pruebas)
docker compose run --rm tools python generadores/cache_ultima_lectura.py --archivo datos/lecturas/lecturas.jsonl   # sin Kafka
docker compose exec redis redis-cli GET ultima_lectura:1
```
Resultado esperado tras reproducir el histórico: **508 claves** (500 clientes + 8 cabeceras), sin `ultima_lectura:99999`. Con el productor en modo `vivo`, el `ts` de cada clave avanza cada intervalo. Probado contra Kafka 3.8 real (histórico y vivo) y con el archivo completo (1 470 240 eventos en ~30 s).

## Si algo falla

| Síntoma | Causa probable |
|---|---|
| `could not connect to server` en `cargar_fuentes.py` | `docker compose ps`: `postgres-fuente` y `mongo` deben estar `healthy`/`running` |
| `NoBrokersAvailable` en `productor_kafka.py` | Kafka aún arrancando, o `--bootstrap` incorrecto: dentro de `tools` es `kafka:9092`; desde el host `localhost:29092` |
| `verificar_datos.py` marca FALLA | No edites los archivos de `datos/`; regenera con `generar.py` y avísame con la salida completa |
| `FileNotFoundError: datos/...` | Ejecuta `generar.py` primero y corre los comandos desde la raíz del repo |
