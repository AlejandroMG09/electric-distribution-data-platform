# Mediciones para la matriz de SGBD

Compara los motores sobre **los datos eléctricos del proyecto** (no los de Bluesky de los Labs 9 y 10), con el mismo método: 1 corrida de calentamiento, **mediana de 3** corridas, memoria del contenedor y `pgbench` con 1/4/8/16 clientes.

| Componente | Qué se compara | Consultas |
|---|---|---|
| **A. Servir el cubo** | PostgreSQL (directo y vista materializada) · DuckDB (Parquet) · MongoDB | kWh por zona y franja · cubo de 4 dimensiones · 10 horas de mayor demanda |
| **B. Guardar averías** | MongoDB · PostgreSQL JSONB (200 000 documentos con arreglos anidados) | conteo por causa y tipo · zona + rango de fechas · búsqueda por id · reportes por canal (arreglo anidado) · insertar 20 000 |
| **C. Última lectura / caché** | Redis · PostgreSQL (tabla de caché y índice sobre 1.4 M lecturas) | un medidor · todos los medidores · actualizar |

`medir.py` verifica además que **todos los motores devuelven el mismo resultado** en cada consulta (columna `notas`, `huella=`). Si alguno difiere, lo marca `RESULTADO DIFERENTE ENTRE MOTORES` y termina con código 1: una comparación de velocidad entre respuestas distintas no vale.

## 0. Condiciones (importan para que sea justo)
- En el equipo de pruebas, con las demás aplicaciones cerradas.
- Servicios encendidos: solo `postgres-dw`, `mongo`, `redis` y `minio` (este último solo para el paso 1). Apaga el resto: `docker compose stop nifi kafka airflow metabase postgres-fuente`.
- El DW debe estar **cargado** (DAG ejecutado) y con `sql/dw/01..04` aplicados.
- Anota los límites de memoria del `docker-compose.yml` de cada contenedor medido: `medir.py` escribe `benchmarks/hardware.txt` con CPU, núcleos y RAM, pero los `mem_limit` los copias tú.

## 1. Preparar los datos (una vez; ~1 min)
```bash
docker compose up -d postgres-dw mongo redis minio
docker compose run --rm tools python benchmarks/preparar.py
```
Crea el esquema `bench` en el DW, la base `bench` en MongoDB y las claves `bench:ultima_lectura:*` en Redis, con los mismos datos del proyecto. No toca `electrica.averias` ni `ultima_lectura:*`. Se puede repetir.

## 2. Medir (componentes A, B y C; ~1–2 min)
```bash
docker compose run --rm -v /var/run/docker.sock:/var/run/docker.sock tools python benchmarks/medir.py
```
El socket de Docker permite leer la memoria de cada contenedor (como `docker stats`). Sin él, la columna `memoria_mb` queda vacía. DuckDB corre dentro del proceso Python, así que su memoria es el pico de ese proceso (se indica en `notas`).
Escribe `benchmarks/resultados.csv` con las columnas `componente,motor,consulta,mediana_ms,memoria_mb,notas`. Para repetir solo un componente: `--componentes A`. Para más corridas: `--corridas 5`.

## 3. pgbench (consulta directa frente a vista materializada)
```bash
bash benchmarks/pgbench.sh            # 15 s por prueba y por número de clientes; DURACION=30 bash ... para más
```
Se ejecuta en el **host** (usa `docker compose exec` y `docker stats`) y **agrega** 8 filas a `resultados.csv`. pgbench informa latencia **media**, no mediana: así queda anotado en `notas`, junto con los `tps`.

## 4. Resultado
`benchmarks/resultados.csv` y `benchmarks/hardware.txt`. Con eso se arma la matriz ponderada del informe.

## 5. Limpiar (OBLIGATORIO antes del respaldo)
El esquema `bench` vive dentro de la base `dw` y `pg_dump` respalda toda la base: con `bench` el respaldo pesa **26 MB en vez de 3.3 MB** (medido) y los tiempos de respaldo/restauración, y con ellos el RPO/RTO del informe, quedarían inflados.
```bash
docker compose exec -T postgres-dw psql -U estudiante -d dw -c "DROP SCHEMA bench CASCADE"
docker compose exec mongo mongosh --quiet --eval 'db.getSiblingDB("bench").dropDatabase()'
docker compose exec redis sh -c 'redis-cli --scan --pattern "bench:*" | xargs -r redis-cli del'
```

## Cómo leer los resultados con honestidad
- **Las diferencias de tamaño importan más que las decimales:** la vista materializada responde en una fracción de milisegundo y la consulta directa en decenas o cientos; eso es una conclusión. 0.19 ms frente a 0.15 ms no lo es.
- **Redis frente a PostgreSQL en "todos los medidores"** puede salir al revés de lo esperado: Redis hace 508 lecturas en un pipeline y PostgreSQL una sola consulta sobre una tabla de 508 filas. Se informa tal cual.
- **Las averías de B son 200 000 documentos clonados de las 233 reales** (con ids nuevos y zonas al azar en las copias): sirven para medir, no para sacar conclusiones del negocio.
- **Insertar 20 000** incluye borrarlos; pgbench y `medir.py` usan lotes de 5 000.
- Una sola PC y un solo tamaño de datos: se anotan como limitación en el informe.
