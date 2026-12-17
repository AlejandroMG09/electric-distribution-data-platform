# Hoja de decisiones — Distribución eléctrica, San Carlos

**ISW-623 · Grupo 10 · Javier Mendoza y Andrey Hernández.** Escala completa: 500 clientes y 8 medidores de cabecera, 30 días desde el 1 de octubre de 2026, semilla 417631076.
Los datos son **sintéticos**: las cifras demuestran el método y no sirven para decidir sobre una red real.

Las tarjetas citadas están en el dashboard de Metabase (consultas en `docs/dashboard_consultas.sql`).

---

## Hallazgo 1 — La demanda se concentra de 18 a 21 h y la ola de calor la eleva un 10 %
| | |
|---|---|
| **Cifra** | Entre semana, la demanda coincidente media a las 19 h es **1 301 kW**, 2.6 veces la de las 3 h (501 kW). Las tres horas 18–20 h concentran el **18.6 %** de la energía del día (serían 12.5 % si fuera plana). Durante la ola de calor del 12–13 oct la hora de las 19 h llegó a **1 425 kW** (+10.6 % sobre los 1 289 kW de un día normal entre semana) y el máximo horario del mes fue **1 444 kW** (12-oct, 19 h). Ese día de calor consumió 8.6 % más energía que un día normal. |
| **Dónde verlo** | Tarjeta *La demanda llega a su pico a las 19 h* y *Cada segmento tiene su franja fuerte*. Filtro `Hasta` = 11-oct frente a 13-oct. |
| **Acción recomendada** | Dimensionar la capacidad de la cabecera para el pico de 18–21 h más un margen de **11 %** por ola de calor, y estudiar una tarifa por franja horaria para trasladar consumo residencial fuera de ese bloque. |
| **Limitación** | La "demanda coincidente" suma la demanda máxima de cada cliente dentro de la hora, así que es una **cota superior** del pico simultáneo real. Solo hay 30 días y una ola de calor, por lo que el margen del 11 % se apoya en un único evento. |

## Hallazgo 2 — Pital y Pocosol pierden energía fuera de lo normal: unos 4 700 kWh al mes sobre el nivel esperado
| | |
|---|---|
| **Cifra** | Seis zonas pierden entre **4.5 % y 5.7 %** de lo que registran sus clientes. **Pocosol** pierde **12.3 %** todo el mes. **Pital** pasó de **4.8 %** a **16.3 %** desde el **15 de octubre** y no volvió a bajar. Sobre un nivel normal del 5 %, el exceso es de **2 255 kWh** (Pocosol) y **2 475 kWh** (Pital): **4 730 kWh**, unos **₡459 mil** al precio medio de energía facturada de ₡96.97/kWh. |
| **Dónde verlo** | Tarjetas *Pocosol y Pital pierden más de 10 %* y *Pital salta el 15-oct…*. Filtro `Zona` = Pital. |
| **Acción recomendada** | Enviar una cuadrilla de inspección a **Pital** primero: un cambio brusco en una fecha concreta apunta a un evento (conexión irregular, falla de equipo o medidor), no a desgaste gradual. En **Pocosol**, que pierde siempre, revisar el estado de la línea y los transformadores, y verificar la calibración del medidor de cabecera. |
| **Limitación** | La pérdida es entregado menos registrado: mezcla pérdidas técnicas (inevitables) y no técnicas (fraude, fallas de medición), y el dato no las separa. El 5 % de referencia sale de las demás zonas, no de una norma. El ahorro en colones es de una **muestra de 500 clientes**; no se debe extrapolar sin conocer el total de la red. |

## Hallazgo 3 — Diez clientes (2 %) consumen de forma atípica; tres están en Pital
| | |
|---|---|
| **Cifra** | En los últimos 14 días, **7 clientes residenciales** consumen entre **2.97 y 4.00 veces** la mediana de su segmento (239 kWh/día entre los siete, frente a 72 kWh/día si fueran típicos). Otros **3** registran entre **0.03 y 0.07 veces** la mediana (1.6 kWh/día entre los tres frente a 31 kWh/día típicos) y **los tres están en Pital**. |
| **Dónde verlo** | Tarjeta *Consumo atípico: 14 días vs. su segmento*. Filtro `Zona` = Pital (4 filas). |
| **Acción recomendada** | Visitar a los tres de subregistro: un consumo casi nulo en un hogar con servicio activo sugiere medidor dañado o manipulado. Incluirlos en la misma inspección que Pital por coincidir en la zona. Para los siete de sobreconsumo, avisar al cliente y revisar si hay un equipo defectuoso o un error de facturación. |
| **Limitación** | Que los tres estén en Pital es una **coincidencia geográfica**; el dato no demuestra que expliquen la pérdida de la zona. La regla (razón > 2.5 o < 0.2 frente a la mediana del segmento, ventana de 14 días) es un umbral fijo: un cliente nuevo o con vacaciones puede marcarse sin ser anomalía. Los clientes aparecen seudonimizados; para contactarlos hace falta un acceso autorizado a la fuente. |

## Hallazgo 4 — Lluvia y viento causan la mitad de las 233 averías
| | |
|---|---|
| **Cifra** | **233 averías** en 30 días afectaron a **2 178 clientes** con una duración media de **113 min**. La **lluvia** causó el **30 %** (70) y el **viento** el **21 %** (49): **51 %** entre ambas. **La Fortuna** (57) y **Quesada** (52) concentran más averías. Las de causa desconocida duran más (**132 min** ponderados por clientes) que las de viento (**84 min**). |
| **Dónde verlo** | Tarjeta *Averías por causa y tipo*. Filtro `Zona`. |
| **Acción recomendada** | Prealistar cuadrillas en La Fortuna y Quesada cuando el pronóstico traiga lluvia o viento, y priorizar la poda en los tramos con más averías. Registrar mejor la causa: el 16 % se clasifica como "desconocida" y tarda más en resolverse. |
| **Limitación** | La causa es la que reportó la cuadrilla; el dashboard **no cruza** las averías con el clima diario del DW, así que no se prueba que llueva el día de la avería. Con 30 días no se puede separar la estación lluviosa de la variación normal. |

---

## Cómo se obtuvieron las cifras
`python scripts/cifras_hoja.py` ejecuta las consultas contra el almacén y compara el resultado con los valores de esta hoja (tolerancia del 1 %).
