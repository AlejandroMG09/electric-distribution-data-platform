# Seguridad, privacidad, retención y respaldo

Contrato de `sql/fuente/02_seguridad_fuente.sql`, `sql/dw/03_seguridad.sql`, `sql/dw/retencion.sql`, `docs/clasificacion_datos.md`, `docs/politica_retencion.md` y `respaldo/`.

## 1. Datos personales del caso
Nombre, dirección y número de servicio (`clientes`). Viven **solo** en la fuente PostgreSQL y en raw (acceso restringido). Curated y DW usan `cliente_pseudo` (hash con sal) y nunca contienen esos tres campos.

## 2. Roles (mínimo privilegio)

| Rol | Base | Permisos |
|---|---|---|
| `rol_admin_dw` | dw | dueño de los objetos; DDL |
| `rol_etl` | dw | `SELECT/INSERT/UPDATE/DELETE` en tablas `dim_*` y `fact_*`; `EXECUTE` de `dw.refrescar_cubo()` (función `SECURITY DEFINER`: `REFRESH` exige ser dueño de la vista) y `SELECT` del cubo; no es dueño de nada, no puede borrar tablas ni crear objetos |
| `rol_analista` | dw | `SELECT` solo en `v_*` y `mv_*` |
| `rol_bi` (usuario de Metabase) | dw | igual que `rol_analista`; sin `CREATE` |
| `rol_auditor` | dw | `SELECT` en todo el esquema `dw`, solo lectura |
| `rol_soporte` | fuente | `SELECT` en `v_clientes_enmascarado` y tablas no personales; **sin** acceso directo a `clientes` |

`PUBLIC` pierde `CREATE` en el esquema; los roles son `NOLOGIN` y se asignan a usuarios (`u_etl`, `u_analista`, `u_bi`, `u_auditor`, `u_soporte`) con clave propia de desarrollo. El demo prueba que `u_analista` **falla** al leer `fact_*` o crear tablas, y que `u_soporte` falla al leer `clientes`.

## 3. Enmascarado (`fuente.public.v_clientes_enmascarado`)

| Campo | Enmascarado |
|---|---|
| `nombre` | iniciales + `***` (ej. `J*** M***`) |
| `direccion` | solo zona y cantón |
| `numero_servicio` | `*******` + últimos 3 dígitos |

El resto de columnas pasa sin cambios.

## 4. Clasificación de datos (Ley N.º 8968) — `docs/clasificacion_datos.md`

Tabla con columnas: dato · nivel (público / interno / confidencial / dato personal) · zona del lake (raw / curated / DW) · control (rol, enmascarado, seudonimización) · justificación.

| Dato | Nivel | Control |
|---|---|---|
| Nombre, dirección, número de servicio | dato personal | solo en fuente/raw; vista enmascarada; curated/DW seudonimizado |
| Consumo y facturas por cliente (con `cliente_pseudo`) | confidencial | DW con roles; sin PII |
| Lecturas y pérdidas agregadas por zona, averías | interno | `rol_analista` |
| Clima, tarifas vigentes | público | sin restricción |

La justificación legal se redacta **verificando el texto de la Ley N.º 8968** (qué categorías y artículos aplican a nombre, dirección y número de servicio y a su tratamiento); no se citan artículos de memoria.

## 5. Retención — `docs/politica_retencion.md` + `sql/dw/retencion.sql`

Propuesta (se justifica en el informe):

| Dato | Plazo | Acción al vencer |
|---|---|---|
| raw con datos personales | 90 días | anonimizar identificadores (reemplazar por `cliente_pseudo`) o eliminar |
| curated y DW (seudonimizados) | 24 meses | eliminar |
| lecturas de 15 min | 12 meses | conservar solo agregado horario (`fact_consumo_hora`) |

`retencion.sql` implementa la purga/anonimización con un parámetro de fecha de corte y deja conteos antes/después, para demostrarla en vivo.

## 6. Respaldo y restauración con checksum

- **PostgreSQL DW:** `pg_dump -Fc`, `sha256sum` del archivo, verificación **antes** de restaurar, restauración en base nueva (`dw_restaurada`) y comparación con `sql/dw/huella.sql` (conteo + `md5` por tabla, `ORDER BY` determinista) antes/después. Resultado esperado: `RESTAURACION IDENTICA`.
- **MongoDB:** `mongodump --archive --gzip`, `sha256sum`, `mongorestore` en base nueva y comparación de conteos y de una huella (`md5` de los `_id` ordenados).
- Se miden y reportan tamaño, tiempo de respaldo y de restauración (base del RPO/RTO del informe).

## 7. Políticas de acceso en MinIO *(prioridad baja; se recorta si el calendario aprieta)*

`scripts/minio_seguridad.sh` crea, con `mc admin`, estas políticas y usuarios; `root` queda solo para administración:

| Usuario | Política | Efecto |
|---|---|---|
| `u_nifi` | escribe en `raw/*` | NiFi aterriza datos; no lee curated |
| `u_calidad` | lee `raw/*`; escribe `curated/*` y `rejected/*` | scripts de calidad |
| `u_lake_analista` | lee solo `curated/*` | acceso analítico; recibe `AccessDenied` sobre `raw/` (donde está la PII) |

Verificación: con `u_lake_analista`, `mc ls lake/datalake/curated` funciona y `mc ls lake/datalake/raw` da `AccessDenied`. Los usuarios de política no reemplazan las credenciales fijas del compose (esas siguen siendo las de `root`); NiFi puede migrarse a `u_nifi` al final.

## 8. Limitaciones que se documentan
MongoDB corre sin autenticación en el entorno de desarrollo (valor fijo del compose). No hay cifrado en reposo ni réplicas.
