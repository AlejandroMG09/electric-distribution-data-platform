# Contratos de las fuentes y del generador

Contrato que implementa `generadores/` y que consumen NiFi, calidad y DW.

## 1. Escala y reproducibilidad

| Parámetro | `--escala completa` | `--escala mini` |
|---|---|---|
| Clientes / medidores de cliente | 500 / 500 | 100 / 100 |
| Medidores de cabecera (1 por zona) | 8 | 8 |
| Días (desde `--inicio`, default `2026-10-01`) | 30 | 7 |
| Intervalo de lectura | 15 min (96/día) | 15 min |
| Lecturas totales | **1 463 040** | **72 576** |
| Facturas (periodos 2026-07…2026-10) | 2 000 | 400 |
| Averías | ≈ 240 | ≈ 36 |
| Atípicos | 7 sobreconsumo + 3 subregistro | 1 + 1 |

- **Semilla:** `417631076` (= 208740911 + 208890165). Mismo `--semilla` + `--escala` + `--inicio` ⇒ salidas idénticas byte a byte (excepto `simular_cambios.py`, que usa `now()`). Usa `random.Random(semilla)`, `numpy.random.default_rng(semilla)` y `Faker.seed(semilla)`; nada de `random` global ni `datetime.now()` al generar.
- **Memoria:** escala completa en ≤ 1 GB de RAM (medido: ≈ 240 MB, ≈ 7 s).
- **Tiempo:** `ts` = **inicio** del intervalo de 15 min, en UTC; hora de Costa Rica = UTC−6, y la medianoche de CR del primer día es `06:00Z`. Los días van de `--inicio` a `--inicio + dias − 1` en hora de CR (completa: 2026-10-01 … 2026-10-30). Facturas del último periodo = kWh medidos en ese rango (±0.5 %).
- **Mini:** como 7 días no alcanzan para los eventos de octubre, se comprimen (sobreconsumo día 3, subregistro día 4, pérdida de Pital y ola de calor desde el día 5; ver `verdad_terreno.json → calendario`). Sus comprobaciones estadísticas (picos, atípicos) son solo informativas.

## 2. Catálogos fijos

| zona_id | nombre | % clientes |   | tarifa_id | codigo | segmento |
|---|---|---|---|---|---|---|
| 1 | Quesada | 25 |   | 1 | T-RE | residencial |
| 2 | Florencia | 12 |   | 2 | T-CO | comercial |
| 3 | Aguas Zarcas | 14 |   | 3 | T-IN | industrial |
| 4 | Venecia | 10 |   |  |  |  |
| 5 | Pital | 10 |   | Segmentos: 80 % residencial · 15 % comercial · 5 % industrial |  |  |
| 6 | La Fortuna | 14 |   |  |  |  |
| 7 | Cutris | 7 |   |  |  |  |
| 8 | Pocosol | 8 |   |  |  |  |

IDs: `cliente_id = medidor_id = 1..N` para medidores de cliente; medidor de cabecera `= 9000 + zona_id` (9001…9008). `medidor_id = 99999` solo se usa como defecto inyectado.

## 3. PostgreSQL `fuente` (esquema `public`) — `sql/fuente/01_ddl.sql`

Todas las tablas llevan `fecha_modificacion TIMESTAMP NOT NULL` (clave de la extracción incremental). Carga inicial: `fecha_modificacion = '2026-10-01 00:00:00'` (+ offset determinista < 1 h). **Sin `CHECK` sobre `segmento`/`estado`**: la fuente es "sucia" a propósito.

```sql
CREATE TABLE zonas (
  zona_id            SMALLINT PRIMARY KEY,
  nombre             VARCHAR(40) NOT NULL UNIQUE,
  canton             VARCHAR(30) NOT NULL DEFAULT 'San Carlos',
  fecha_modificacion TIMESTAMP NOT NULL
);
CREATE TABLE tarifas (
  tarifa_id          SMALLINT PRIMARY KEY,
  codigo             VARCHAR(10) NOT NULL UNIQUE,      -- T-RE, T-CO, T-IN
  nombre             VARCHAR(60) NOT NULL,
  segmento_objetivo  VARCHAR(15) NOT NULL,
  fecha_modificacion TIMESTAMP NOT NULL
);
CREATE TABLE clientes (
  cliente_id         INT PRIMARY KEY,
  numero_servicio    CHAR(10) NOT NULL UNIQUE,          -- PII
  nombre             VARCHAR(80),                       -- PII
  direccion          VARCHAR(150),                      -- PII
  zona_id            SMALLINT NOT NULL REFERENCES zonas,
  segmento           VARCHAR(20),                       -- puede venir sucio (RC-05)
  tarifa_id          SMALLINT NOT NULL REFERENCES tarifas,
  estado             VARCHAR(12) NOT NULL DEFAULT 'activo',   -- activo | suspendido
  fecha_alta         DATE NOT NULL,
  fecha_modificacion TIMESTAMP NOT NULL
);
CREATE TABLE medidores (
  medidor_id         INT PRIMARY KEY,
  serie              VARCHAR(20) NOT NULL UNIQUE,       -- 'SM-' + 7 dígitos
  tipo               VARCHAR(10) NOT NULL,              -- cliente | cabecera
  cliente_id         INT REFERENCES clientes,           -- NULL en cabecera
  zona_id            SMALLINT NOT NULL REFERENCES zonas,
  fecha_instalacion  DATE NOT NULL,
  activo             BOOLEAN NOT NULL DEFAULT TRUE,
  fecha_modificacion TIMESTAMP NOT NULL
);
CREATE TABLE facturas (
  factura_id         BIGINT PRIMARY KEY,
  cliente_id         INT NOT NULL REFERENCES clientes,
  periodo            CHAR(7) NOT NULL,                  -- 'YYYY-MM'
  fecha_emision      DATE NOT NULL,                     -- día 5 del mes siguiente
  fecha_vencimiento  DATE NOT NULL,                     -- emisión + 20 días
  kwh_facturados     NUMERIC(10,2) NOT NULL,
  monto_energia_crc  NUMERIC(12,2) NOT NULL,
  cargo_fijo_crc     NUMERIC(10,2) NOT NULL,
  monto_total_crc    NUMERIC(12,2) NOT NULL,
  estado             VARCHAR(10) NOT NULL,              -- pagada | pendiente | vencida
  fecha_modificacion TIMESTAMP NOT NULL,
  UNIQUE (cliente_id, periodo)
);
CREATE INDEX ix_facturas_modif ON facturas (fecha_modificacion);
-- (igual para las demás tablas: índice sobre fecha_modificacion)
```

Reglas de coherencia del generador: `kwh_facturados` del periodo 2026-10 = Σ `kwh_intervalo` del cliente en octubre (±0.5 % de ajuste); los periodos 07–09 se simulan a nivel mensual. `monto_energia = kwh × precio_kwh` de la tarifa vigente en el periodo; `monto_total = monto_energia + cargo_fijo`. Estado: periodos 07–09 → 88 % pagada / 12 % vencida; periodo 10 → 55 % pagada / 45 % pendiente.

Nombres con `Faker` (locale `es_MX` o `es_ES`); direcciones al estilo "200 m norte de la iglesia, <zona>, San Carlos".

## 4. MongoDB — base `electrica`, colección `averias`

```json
{
  "_id": "AV-000123",
  "zona_id": 6,
  "reportada_en": {"$date": "2026-10-08T14:32:00Z"},
  "restablecida_en": {"$date": "2026-10-08T17:05:00Z"},
  "tipo": "caida_linea",
  "causa": "lluvia",
  "severidad": 3,
  "clientes_afectados": 42,
  "cuadrilla": {"id": "C-02", "integrantes": 3},
  "materiales": [{"codigo": "CB-35", "descripcion": "cable 35mm", "cantidad": 80}],
  "reportes_clientes": [{"cliente_id": 17, "canal": "telefono", "ts": {"$date": "2026-10-08T14:35:00Z"}}],
  "notas": "texto libre",
  "fecha_modificacion": {"$date": "2026-10-08T17:10:00Z"}
}
```

- `tipo` ∈ `falla_transformador | caida_linea | sobrecarga | mantenimiento | vegetacion | otro`; `causa` ∈ `lluvia | viento | equipo | terceros | desconocida`; `severidad` 1–4; `restablecida_en` puede ser `null` (sin cerrar); `materiales` y `reportes_clientes` son arreglos de 0–3 elementos.
- Duración lognormal (mediana 90 min). Frecuencia ×3 en días de lluvia; zonas 6 y 3 con el doble de probabilidad.
- Durante una avería, los medidores de cliente afectados (`clientes_afectados` de la zona) generan lecturas `kwh_intervalo = 0` en ese rango.

## 5. CSV (`datos/entrada/`, UTF-8, separador coma, encabezado)

**`clima_diario.csv`** — `fecha, zona_id, temp_max_c, temp_min_c, lluvia_mm, humedad_pct` · 8 zonas × días. Ola de calor 2026-10-12 y 13: `temp_max_c` +5 °C. Lluvia fuerte 07–09 y 20–22 de octubre.

**`tarifas_vigentes.csv`** — `tarifa_codigo, vigente_desde, vigente_hasta, cargo_fijo_crc, precio_kwh_crc` · `vigente_hasta` vacío = vigente.

| codigo | desde | hasta | cargo fijo | precio kWh |
|---|---|---|---|---|
| T-RE | 2026-07-01 | 2026-09-30 | 3 200 | 105.00 |
| T-RE | 2026-10-01 | | 3 400 | 112.50 |
| T-CO | 2026-07-01 | 2026-09-30 | 7 500 | 128.00 |
| T-CO | 2026-10-01 | | 7 900 | 136.00 |
| T-IN | 2026-07-01 | 2026-09-30 | 45 000 | 78.00 |
| T-IN | 2026-10-01 | | 47 000 | 83.00 |

(Valores sintéticos con forma realista.)

## 6. Evento Kafka — tópico `lecturas_medidores`

Un JSON por mensaje (clave Kafka = `medidor_id`):

```json
{"lectura_id":"3f6c…uuid5","medidor_id":17,"ts":"2026-10-05T20:15:00Z","kwh_intervalo":0.412,"demanda_kw":1.85,"voltaje_v":121.3}
```

- `lectura_id = uuid5(NAMESPACE, f"{medidor_id}|{ts}")`. Clave de idempotencia: `(medidor_id, ts)`.
- `kwh_intervalo` ≥ 0 en datos limpios, 3 decimales; `demanda_kw` = máxima del intervalo (≥ `kwh_intervalo × 4`); `voltaje_v` ~ N(120, 2).
- Cabecera de zona `z`: `kwh_intervalo = Σ kWh **reportados** por los clientes de z × (1 + pérdida(z, t)) × (1 + N(0, 0.2 %))`. La pérdida pactada ya es la total (incluye el efecto de los subregistros).
- Duplicados inyectados repiten el mismo `lectura_id` en otro momento del stream; los eventos tardíos llegan fuera de orden (hasta 2 h).

## 7. Patrones sembrados (lo que el dashboard debe encontrar)

| Patrón | Definición | Responde |
|---|---|---|
| Perfil diario | Residencial: pico 18–21 h (y menor 6–8 h), fin de semana más alto al mediodía. Comercial: 9–17 h L–V. Industrial: casi plano. Consumo diario medio: residencial 9 kWh, comercial 40, industrial 300 | Picos de demanda |
| Ola de calor | 2026-10-12 y 13: +5 °C ⇒ +2.5 % de kWh residencial por °C sobre 28 °C | Picos de demanda |
| Pérdidas | Base 4–6 % en todas las zonas. **Zona 5 Pital**: ≈ 16 % desde 2026-10-15 (antes 5 %). **Zona 8 Pocosol**: ≈ 12 % todo el periodo | Zonas con pérdidas anómalas |
| Sobreconsumo | 7 clientes residenciales (factor propio 1.1–1.5) ×3 su perfil desde 2026-10-10 | Clientes atípicos |
| Subregistro | 3 clientes residenciales de Pital ×0.05 desde 2026-10-12 (posible manipulación) | Clientes atípicos / pérdidas |
| Averías y lluvia | Más averías y más clientes afectados en lluvia, zonas 6 y 3 | Averías |

`datos/verdad_terreno.json` lista: IDs atípicos (`cliente_id` **y** `cliente_pseudo`, calculado con la misma sal), zonas anómalas y fechas, ola de calor y **conteos exactos de defectos inyectados** por entidad y regla. No se ingesta; sirve para verificar reportes y dashboard.

## 8. Defectos inyectados (alimentan las reglas de `lake-y-calidad.md`)

Los defectos de lecturas se inyectan **solo en medidores de cliente** (la cabecera queda limpia) y **nunca sobre los 10 atípicos** de la verdad de terreno. Las filas con `medidor_id = 99999` caen en timestamps distintos y su `lectura_id` se calcula con el id final. El `kwh_intervalo > 15` es un pico real marcado (no se rechaza): se suma también a la cabecera de su zona para que no distorsione la pérdida. RC-04 (`kwh > 15`) aplica solo a medidores de cliente.

| Entidad | Defecto | Tasa |
|---|---|---|
| lecturas | duplicado (mismo `lectura_id`) | 0.5 % |
| lecturas | `kwh_intervalo` negativo / nulo | 0.1 % / 0.1 % |
| lecturas | `medidor_id = 99999` | 0.05 % |
| lecturas | `voltaje_v` fuera de [108, 132] | 0.3 % |
| lecturas | `kwh_intervalo` > 15 en un intervalo | 0.05 % |
| clientes | `segmento` sucio (mayúsculas, espacios, alias `resid`/`com`/`ind`) | 5 % |
| facturas | `kwh_facturados` negativo | 0.5 % |
| facturas | `fecha_vencimiento` < `fecha_emision` | 0.3 % |
| facturas | `monto_total` ≠ energía + cargo fijo | 1 % |
| averías | `restablecida_en` < `reportada_en` o `zona_id` nulo | 3 % |
| clima | `temp_max_c` fuera de [5, 45] | 1 % |
| clima | fila duplicada (`fecha`, `zona_id`) | 1 % |

## 9. Interfaz de `generadores/`

| Script | Uso | Efecto |
|---|---|---|
| `generar.py` | `--escala {mini,completa} [--semilla N] [--inicio AAAA-MM-DD] [--dias N] [--salida datos]` | Escribe `datos/fuente/*.csv`, `datos/mongo/averias.jsonl`, `datos/entrada/*.csv`, `datos/lecturas/lecturas.jsonl`, `datos/verdad_terreno.json` e imprime conteos y defectos |
| `cargar_fuentes.py` | `[--datos datos] [--ddl sql/fuente/01_ddl.sql] [--solo pg\|mongo]` | Aplica `sql/fuente/01_ddl.sql`, carga PostgreSQL (`COPY`) y MongoDB (`drop` + `insert_many`) de forma idempotente. Conexiones por variables `PG_*`, `MONGO_URI` (ver compose, servicio `tools`) |
| `productor_kafka.py` | `--modo {historico,vivo} [--archivo datos/lecturas/lecturas.jsonl] [--eventos-por-seg 5000] [--cada 5] [--limite N] [--limite-intervalos N] [--bootstrap localhost:29092] [--topic lecturas_medidores] [--dry-run]` (en el contenedor `tools`: `--bootstrap kafka:9092`, que toma de `KAFKA_BOOTSTRAP`) | `historico`: publica `lecturas.jsonl` completo. `vivo`: cada `--cada` s publica un intervalo de 15 min simulado (ts avanza 15 min) para todos los medidores |
| `simular_cambios.py` | `[--n 100] [--tabla clientes\|medidores\|facturas]` | Actualiza `n` filas (cambia `estado` o equivalente) con `fecha_modificacion = now()` |
| `verificar_datos.py` | `[--datos datos]` | Aplica de forma independiente las reglas RC-01…RC-09 y las 3 preguntas del caso contra `verdad_terreno.json`; sale con código 1 si algo no cumple. Es también la referencia para J2 |
| `cache_ultima_lectura.py` | `[--archivo JSONL] [--bootstrap] [--topic] [--grupo redis-cache] [--redis-host] [--salir-si-vacio SEG] [--limite N]` | Consumidor del tópico (grupo `redis-cache`) o reproducción de un archivo: `SET ultima_lectura:<medidor_id>` con el evento de mayor `ts` (Lua atómico; un evento atrasado no pisa a uno nuevo). Ignora kwh nulo/negativo y el medidor 99999 |

- Todos aceptan modo local (sin Docker) para la PC ligera: `generar.py` no requiere servicios; los demás leen `PG_*`/`MONGO_URI`/`KAFKA_BOOTSTRAP` del entorno.
- Un `generadores/README.md` documenta los comandos exactos y los conteos esperados por escala.
