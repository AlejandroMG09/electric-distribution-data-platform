-- kWh por zona y franja calculado en el momento: join de estrella sobre fact_consumo_hora (misma consulta que medir.py, A1 directo)
SELECT z.nombre, t.franja, SUM(f.kwh)
FROM dw.fact_consumo_hora f JOIN dw.dim_tiempo t USING (tiempo_key) JOIN dw.dim_zona z USING (zona_key)
GROUP BY 1, 2;
