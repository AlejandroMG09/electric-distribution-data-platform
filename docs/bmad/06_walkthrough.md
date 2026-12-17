# 06 · Walkthrough cruzado (BMAD) — cada uno explica el carril del otro

Preparación para las preguntas individuales de la defensa (P3). Responde cada pregunta **sin mirar**; la respuesta corta es lo que se dice en voz alta, la referencia es dónde comprobarlo.

## Andrey explica el carril de Javier (datos, calidad, DW)
| Pregunta | Respuesta corta | Referencia |
|---|---|---|
| ¿Cómo se midió la pérdida de energía? | Por zona y hora: energía entregada por el medidor de cabecera menos la suma de los clientes; anómala si supera 10 % de lo registrado | `fact_energia_zona_hora`, `v_perdidas_zona_dia` |
| ¿Por qué `demanda_max_kw` no se suma? | Es un pico: sumarlo entre horas inventa una demanda inexistente. Se agrega con MAX, o se suma solo dentro de la misma hora (demanda coincidente, cota superior) | ADR-03 |
| ¿Qué es la granularidad de `fact_consumo_hora`? | Un cliente en una hora; 500 × 30 × 24 = 360 000 filas | `01_ddl.sql` |
| ¿Cómo se evita duplicar al recargar el DW? | `INSERT … ON CONFLICT DO UPDATE` y borrado de lo que ya no está en curated; la huella md5 no cambia | `dags/dw_lib.py` |
| ¿Qué reglas rechazan y cuáles solo marcan? | Rechazan RC-01, 02, 03, 06, 08, 09; marcan RC-04 y RC-07; corrige RC-05 | `calidad/README.md` |
| ¿Qué es SCD tipo 2 en `dim_tarifa`? | Una fila por versión de la tarifa con vigencia; las facturas apuntan a la versión vigente en su fecha | ADR-04 |
| ¿Por qué falla `validar_cuadre` si el DW no cuadra? | Para que el cubo no se refresque con datos que no coinciden con curated | `dag` |

## Javier explica el carril de Andrey (infraestructura, NiFi, respaldo)
| Pregunta | Respuesta corta | Referencia |
|---|---|---|
| ¿Cómo hace NiFi la extracción incremental? | `QueryDatabaseTableRecord` guarda el máximo de `fecha_modificacion` ya leído y solo trae lo mayor; 500 → 0 → 100 filas | `scripts/nifi_flujos.py` |
| ¿Por qué Kafka usa dos listeners? | `kafka:9092` para los contenedores y `localhost:29092` para el productor en el host | `docker-compose.yml` |
| ¿Qué pasa si NiFi se cae unos minutos? | Los eventos quedan en Kafka como retraso (lag); al volver, NiFi sigue desde su último offset | Lab 8 §Parte 1 |
| ¿Cómo se prueba el respaldo? | `pg_dump -Fc`, `sha256sum -c` del archivo, `pg_restore` en una base nueva y `huella.sql` antes y después; deben ser idénticas | `respaldo/` |
| ¿Por qué hay que limpiar `bench` antes del respaldo? | Vive dentro de la base `dw`; si no, el dump pesa 26 MB en vez de 3.3 y falsea RPO/RTO | `benchmarks/README.md` §5 |
| ¿Por qué `up` y `bootstrap` son dos comandos? | `up` crea los servicios; `bootstrap` hace lo que el compose no puede: cargar fuentes, crear flujos y dashboard | `scripts/bootstrap.sh` |
| ¿Por qué Airflow trae las dependencias dentro de la imagen? | Para no descargar paquetes en cada arranque: en la defensa puede no haber internet | ADR-08 |

## Preguntas que cruzan ambos carriles
1. *¿Qué cambiaría si el medidor de cabecera de una zona falla?* La pérdida de esa zona se dispara sin ser real: por eso la hoja de decisiones lo declara como limitación y pide verificar la calibración antes de enviar cuadrillas.
2. *¿Dónde está el dato personal y quién lo ve?* Solo en la fuente y en `raw/`; soporte lo ve enmascarado (`v_clientes_enmascarado`); el analista del lake no lee `raw/`; el DW solo tiene seudónimo.
3. *¿Qué prueba que el DW es correcto?* Seis controles de cuadre contra curated (sumas de kWh, lecturas, montos y conteos) y `verificar_dw.py` contra la verdad de terreno del generador.
4. *Si el docente cambia la granularidad a zona-día, ¿qué haces?* Una vista `GROUP BY zona, fecha`; debe dar 240 filas y la misma suma (439 788.680 kWh). Ensayado en 34 s junto con los otros dos cambios.
