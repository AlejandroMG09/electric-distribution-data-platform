-- ============================================================================================================
-- Consultas del dashboard "Distribución eléctrica — San Carlos" (Metabase, base `dw`, usuario `u_bi`).
-- Cada bloque `-- @tarjeta` es UNA tarjeta (pregunta SQL nativa). `metabase/crear_dashboard.py` lee este archivo,
-- y `scripts/probar_consultas.py` lo ejecuta contra el DW y comprueba las conclusiones de los títulos.
--
-- FILTROS DEL DASHBOARD (se conectan a las 8 tarjetas; cada consulta los recibe como `[[AND ... {{var}}]]`, opcionales):
--   zona   (lista: las 8 zonas)    Filtra por zona.
--   hasta  (fecha)                 Fecha máxima (incluida). En "clientes atípicos" es el FIN de la ventana de 14 días.
--   desde  (fecha)                 Fecha mínima (incluida). En "clientes atípicos" NO aplica: la ventana es siempre de 14 días
--                                  terminando en `hasta` (o en el último día cargado si no se elige).
-- Sin ningún filtro, cada tarjeta muestra los 30 días y las 8 zonas.
-- Marcadores: @tarjeta clave · @display tipo de gráfico de Metabase · @titulo (dice la conclusión) · @descripcion
-- ============================================================================================================

-- @tarjeta kpi_perdida
-- @display scalar
-- @titulo Pérdida de energía sobre lo registrado (%)
-- @descripcion Energía entregada por los medidores de cabecera menos la registrada por los clientes, en %. Normal: 4 a 6 %.
SELECT ROUND(100 * SUM(kwh_perdida) / NULLIF(SUM(kwh_clientes), 0), 1) AS pct_perdida
FROM dw.v_perdidas_zona_dia
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]];

-- @tarjeta picos
-- @display line
-- @titulo La demanda llega a su pico a las 19 h
-- @descripcion Pregunta 1: ¿cuándo ocurren los picos? Demanda coincidente media (kW) por hora de Costa Rica, separando fines de semana.
WITH h AS (
  SELECT fecha_cr, hora_cr, es_fin_semana, SUM(demanda_coincidente_kw) AS kw
  FROM dw.v_consumo_zona_hora
  WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
  GROUP BY fecha_cr, hora_cr, es_fin_semana)
SELECT hora_cr, CASE WHEN es_fin_semana THEN 'fin de semana' ELSE 'entre semana' END AS tipo_dia, ROUND(AVG(kw)) AS demanda_kw
FROM h GROUP BY hora_cr, es_fin_semana ORDER BY hora_cr, tipo_dia;

-- @tarjeta franjas
-- @display bar
-- @titulo Cada segmento tiene su franja fuerte
-- @descripcion Energía (kWh) por franja horaria y segmento. Sin filtros: el residencial consume más de noche, el comercial de tarde y el industrial casi no varía.
SELECT franja, segmento, ROUND(SUM(kwh)) AS kwh
FROM dw.v_consumo_zona_hora
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
GROUP BY franja, segmento
ORDER BY CASE franja WHEN 'madrugada' THEN 1 WHEN 'manana' THEN 2 WHEN 'tarde' THEN 3 ELSE 4 END, segmento;

-- @tarjeta perdida_zona
-- @display bar
-- @titulo Pocosol y Pital pierden más de 10 %
-- @descripcion Pregunta 2: ¿qué zonas tienen pérdidas anómalas? Línea de meta en 10 %.
SELECT zona, ROUND(100 * SUM(kwh_perdida) / NULLIF(SUM(kwh_clientes), 0), 1) AS pct_perdida
FROM dw.v_perdidas_zona_dia
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
GROUP BY zona ORDER BY pct_perdida DESC;

-- @tarjeta perdida_dia
-- @display line
-- @titulo Pital salta el 15-oct; Pocosol, siempre
-- @descripcion Pérdida diaria (%) por zona. Línea de meta en 10 %.
SELECT fecha_cr, zona, pct_perdida
FROM dw.v_perdidas_zona_dia
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
ORDER BY fecha_cr, zona;

-- @tarjeta atipicos
-- @display table
-- @titulo Consumo atípico: 14 días vs. su segmento
-- @descripcion Pregunta 3: consumo diario medio de los últimos 14 días frente a la mediana de su segmento (cliente seudonimizado).
WITH fin AS (
  SELECT MAX(fecha_cr) AS f FROM dw.v_consumo_cliente_dia WHERE 1 = 1 [[AND fecha_cr <= {{hasta}}]]),
c AS (
  SELECT v.cliente_pseudo, v.segmento, v.zona, SUM(v.kwh) / COUNT(DISTINCT v.fecha_cr) AS kwh_dia
  FROM dw.v_consumo_cliente_dia v, fin
  WHERE v.fecha_cr > fin.f - 14 AND v.fecha_cr <= fin.f
  GROUP BY v.cliente_pseudo, v.segmento, v.zona),
m AS (
  SELECT segmento, percentile_cont(0.5) WITHIN GROUP (ORDER BY kwh_dia) AS mediana FROM c GROUP BY segmento)
SELECT c.cliente_pseudo, c.segmento, c.zona, ROUND(c.kwh_dia::NUMERIC, 2) AS kwh_dia, ROUND(m.mediana::NUMERIC, 2) AS mediana_segmento,
       ROUND((c.kwh_dia / NULLIF(m.mediana, 0))::NUMERIC, 2) AS razon,
       CASE WHEN c.kwh_dia / NULLIF(m.mediana, 0) > 2.5 THEN 'sobreconsumo' ELSE 'subregistro' END AS clasificacion
FROM c JOIN m USING (segmento)
WHERE (c.kwh_dia / NULLIF(m.mediana, 0) > 2.5 OR c.kwh_dia / NULLIF(m.mediana, 0) < 0.2) [[AND c.zona = {{zona}}]]
ORDER BY razon DESC;

-- @tarjeta averias
-- @display bar
-- @titulo Averías por causa y tipo
-- @descripcion Averías por causa y tipo (fuente MongoDB). Sin filtros: lluvia (30 %) y viento (21 %) suman la mitad.
SELECT causa, tipo, SUM(averias) AS averias
FROM dw.v_averias_zona
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
GROUP BY causa, tipo ORDER BY SUM(averias) DESC;

-- @tarjeta facturacion
-- @display bar
-- @titulo Monto facturado por zona y tarifa (₡)
-- @descripcion Facturas por fecha de emisión (agosto a noviembre de 2026, que cobran de julio a octubre), con la tarifa vigente de cada una.
SELECT zona, tarifa, ROUND(SUM(monto_total_crc)) AS monto_crc
FROM dw.v_facturacion_dia
WHERE 1 = 1 [[AND zona = {{zona}}]] [[AND fecha_cr >= {{desde}}]] [[AND fecha_cr <= {{hasta}}]]
GROUP BY zona, tarifa ORDER BY zona, tarifa;
