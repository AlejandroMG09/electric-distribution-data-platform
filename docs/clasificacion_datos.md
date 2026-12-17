# Clasificación de datos y protección de datos personales (Ley N.º 8968)

Texto de referencia verificado: *Ley N.º 8968, Protección de la Persona frente al tratamiento de sus datos personales* (7-jul-2011, La Gaceta N.º 170 del 5-sep-2011), copia en el sitio de [SUTEL](https://www.sutel.go.cr/sites/default/files/normativas/ley_proteccion_de_la_persona_frente_al_tratamiento_de_sus_ley_8968.pdf). Los artículos citados abajo se leyeron en ese texto; no se citan de memoria. Existe además el Reglamento (Decreto 37554-JP), que **no** se revisó para este documento. Hay un proyecto de ley (expediente 23097) que propone sustituir la Ley 8968; no se confirmó su estado, así que esta clasificación se basa en la ley vigente al redactar.

## 1. Qué datos del caso son personales
El art. 3 b) define *datos personales* como "cualquier dato relativo a una persona física identificada o identificable". Por eso **nombre, dirección y número de servicio** de `clientes` lo son: identifican a la persona titular del servicio. El proyecto usa solo datos sintéticos, pero se trata como si fueran reales.

El consumo eléctrico por cliente no es un dato sensible en la lista del art. 3 e) (origen racial, opiniones, convicciones, salud, vida sexual, "condición socioeconómica", entre otros), pero un perfil de 15 minutos revela horarios y hábitos del hogar. Se clasifica como **confidencial** y se protege de más con seudonimización y roles; es una decisión de diseño del grupo, no una exigencia que la ley fije en esos términos.

## 2. Clasificación

| Dato | Nivel | Dónde vive | Control aplicado | Justificación |
|---|---|---|---|---|
| Nombre, dirección, número de servicio | **dato personal** | Fuente PostgreSQL y `raw/` | Solo `rol_admin`/dueño de la fuente; `rol_soporte` ve `v_clientes_enmascarado`; en MinIO, `raw/` negado a `u_lake_analista` | Art. 3 b); art. 10 (medidas técnicas y de organización contra acceso no autorizado) |
| `cliente_pseudo` (hash con sal del número de servicio) | confidencial | curated, DW (`dim_cliente`) | Seudonimización; el DW no tiene nombre, dirección ni número de servicio | Reduce el riesgo si se filtra el DW; ver límites en §3 |
| Consumo y facturas por cliente (con seudónimo) | confidencial | curated, DW | `rol_analista`/`rol_bi` solo ven vistas y cubo, no `fact_*` | Art. 10; principio de mínimo privilegio |
| Lecturas de cabecera, pérdidas por zona, averías | interno | curated, DW | `rol_analista` | Agregados sin identificar personas |
| Clima, tarifas vigentes | público | raw, curated, DW | sin restricción | No describen personas |

## 3. Límites que se declaran
- **Seudonimizar no es anonimizar.** Quien conozca la sal (`PSEUDO_SALT`) y el número de servicio puede recalcular el seudónimo. Mientras exista esa posibilidad, el seudónimo sigue siendo un dato relativo a una persona *identificable* (art. 3 b)). La sal se mantiene fuera del DW y del lake analítico.
- **Enmascarado:** `nombre` queda en iniciales con `***`, `direccion` en zona y cantón, `numero_servicio` en `*******` + últimos 3 dígitos. Es una vista; el control real es que `rol_soporte` no tiene permiso sobre `clientes`.
- **Entorno de desarrollo:** MongoDB sin autenticación, sin cifrado en reposo, contraseñas de desarrollo en archivos. No son aptas para datos reales (art. 10 exige seguridad "física y lógica" adecuada al desarrollo tecnológico).

## 4. Qué otros artículos tocan al sistema (y qué NO resuelve el proyecto)
| Art. | Contenido (resumido del texto) | Relación con el proyecto |
|---|---|---|
| 5 | Informar y obtener consentimiento expreso por escrito para recolectar | Fuera del alcance técnico: se asume que la distribuidora ya lo obtuvo al contratar el servicio |
| 6 | Datos actuales, veraces, exactos y adecuados al fin; eliminar lo que deje de ser pertinente | Base de la política de retención ([politica_retencion.md](politica_retencion.md)) y de las reglas de calidad RC-xx |
| 7 | Acceso, rectificación y supresión; respuesta en 5 días hábiles | No implementado: el flujo "supresión de un cliente" se describe en la política de retención como trabajo futuro |
| 10 | Medidas técnicas y de organización contra alteración, pérdida y acceso no autorizado | Roles de mínimo privilegio, enmascarado, políticas de MinIO, respaldo con checksum |
| 11 | Confidencialidad de quienes intervienen en el tratamiento | Responsabilidad organizacional; en el proyecto, `u_soporte` y `u_analista` no pueden leer datos personales |
| 14 | Transferir datos solo con autorización expresa del titular | El DW y el dashboard no reciben datos personales, así que no hay transferencia de ellos |
