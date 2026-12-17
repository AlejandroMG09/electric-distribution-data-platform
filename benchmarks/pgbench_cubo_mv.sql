-- La misma respuesta leída de la vista materializada (nivel 6 = zona y franja)
SELECT zona, franja, kwh FROM dw.mv_cubo_consumo WHERE nivel = 6;
