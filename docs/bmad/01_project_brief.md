# 01 · Project Brief (agente Analista — BMAD)

**Proyecto:** Plataforma de datos para una distribuidora eléctrica · ISW-623 · Grupo 10 (Javier Mendoza, Andrey Hernández)
**Entrega:** 8-dic-2026 23:59 (meta interna: 7-dic) · **Defensa:** Semana 13, 15 min, en el equipo de Andrey

## Problema
Una distribuidora eléctrica de San Carlos (Alajuela) recibe cada 15 minutos la lectura de ~500 medidores inteligentes, más facturas, averías y clima, en **cuatro fuentes distintas** (PostgreSQL, MongoDB, CSV y un flujo de eventos). Hoy nadie puede responder con un solo dato:

1. **¿Cuándo se dispara la demanda?** (para dimensionar capacidad y diseñar tarifas por franja)
2. **¿En qué zonas se pierde energía de forma anómala?** (para enviar cuadrillas a donde más rinde)
3. **¿Qué clientes consumen de forma atípica?** (medidores dañados, fraude, errores de facturación)

## Interesados
| Rol | Necesita |
|---|---|
| Jefatura de operaciones | Pico de demanda y zonas con pérdidas, con una cifra y una acción |
| Inspección y cuadrillas | Lista priorizada (zona, clientes) y causa de las averías |
| Atención al cliente (soporte) | Ver al cliente **enmascarado**, sin datos personales completos |
| Auditoría / cumplimiento | Que el tratamiento de datos personales cumpla la Ley N.º 8968 |

## Alcance (lo que el enunciado exige)
Fuentes propias → ingesta con NiFi a un data lake (raw / curated / rejected) → calidad con ≥ 6 reglas → DW dimensional → DAG de Airflow → cubo OLAP (ROLLUP, CUBE, vista materializada) → dashboard (≥ 5 gráficos, ≥ 2 filtros) → hoja de decisiones → matriz de SGBD con mediciones propias → seguridad, respaldo y retención → todo con `docker compose` y README.

**Fuera de alcance:** datos reales de clientes (todo es sintético), alta disponibilidad, más de un nodo por servicio, el Reglamento de la Ley 8968 (no revisado).

## Restricciones
- Una sola PC de 15.8 GB; a Docker se le asignan 7.6 GB → presupuesto de ≈ 9.3 GB en límites de contenedor (no todo está al tope a la vez).
- Sin internet en la defensa: imágenes y dependencias ya descargadas (Airflow con dependencias "horneadas").
- `docker compose up -d` debe levantar todo desde cero; si no, la nota se topa en 60.
- Datos sintéticos con semilla derivada de los carnés (417631076 = 208740911 + 208890165).

## Preguntas guía → medidas de éxito
| Pregunta | Cómo sabremos que está respondida |
|---|---|
| ¿Cuándo se dispara la demanda? | Pico 18–21 h en 30 de 30 días; los 2 días de mayor demanda son la ola de calor (12 y 13-oct) |
| ¿Dónde hay pérdidas anómalas? | Pocosol (todo el mes) y Pital (desde el 15-oct) con pérdida > 10 %; las otras 6 zonas entre 4.5 y 5.7 % |
| ¿Quién consume de forma atípica? | Los 10 clientes sembrados detectados, 0 falsos positivos |

## Riesgos principales
Que el stack no levante desde cero (tope 60), que falten patrones sembrados (sin hallazgos) y que el DW no cuadre con curated. Los tres se cubren con pruebas automáticas (`validar_cuadre`, `verificar_dw.py`, prueba desde cero repetida).
