#!/usr/bin/env bash
# Políticas de acceso al lake (MinIO): usuarios de mínimo privilegio. Prioridad baja del proyecto (se puede omitir).
#   u_nifi           escribe en raw/*             (NiFi aterriza datos; no lee curated)
#   u_calidad        lee raw/*, escribe curated/* y rejected/*   (scripts de calidad)
#   u_lake_analista  lee SOLO curated/*           (acceso analítico; raw/ tiene los datos personales)
# Se ejecuta DESDE EL HOST, en la carpeta del compose, con el stack levantado (la imagen de mc no tiene shell):
#   bash scripts/minio_seguridad.sh
# Las credenciales root (lakeadmin) del compose NO cambian; esto solo añade usuarios. Clave de desarrollo, datos sintéticos.
# MC_CMD (opcional, sin espacios en rutas) cambia cómo se invoca mc, para probar fuera del compose.
set -u
cd "$(dirname "$0")/.."
POL="$PWD/scripts/minio_politicas"
ROOT_USER="${MINIO_ROOT_USER:-lakeadmin}"; ROOT_PASS="${MINIO_ROOT_PASSWORD:-lakepass123}"
PASS_NIFI="nifi_isw623_pw"; PASS_CAL="calidad_isw623_pw"; PASS_AN="analista_isw623_pw"
if [ -n "${MC_CMD:-}" ]; then read -ra MC_ARR <<< "$MC_CMD"; else
  MC_ARR=(docker compose run --rm -T -v "$POL:/pol:ro"
          -e "MC_HOST_unifi=http://u_nifi:$PASS_NIFI@minio:9000" -e "MC_HOST_ucal=http://u_calidad:$PASS_CAL@minio:9000"
          -e "MC_HOST_uana=http://u_lake_analista:$PASS_AN@minio:9000" --entrypoint mc minio-init)
fi
mc() { "${MC_ARR[@]}" "$@"; }
poner() { printf 'x' | mc pipe "$1"; }      # escribe un objeto de prueba en la ruta dada
fallas=0

echo "== Políticas y usuarios"
for par in "nifi:u_nifi:$PASS_NIFI" "calidad:u_calidad:$PASS_CAL" "lake_analista:u_lake_analista:$PASS_AN"; do
  pol="pol_${par%%:*}"; resto="${par#*:}"; usr="${resto%%:*}"; pw="${resto#*:}"
  mc admin policy create lake "$pol" "/pol/$pol.json" >/dev/null || { echo "  no pude crear la política $pol"; exit 1; }
  mc admin user add lake "$usr" "$pw" >/dev/null || { echo "  no pude crear el usuario $usr"; exit 1; }
  mc admin policy attach lake "$pol" --user "$usr" >/dev/null 2>&1 || true   # ya asociada = no es error
  echo "  $usr  <-  $pol"
done

# semilla mínima para poder probar (idempotente)
mc mb --ignore-existing lake/datalake >/dev/null
poner lake/datalake/curated/_prueba_acceso/dt=2026-01-01/part.txt >/dev/null
poner lake/datalake/raw/_prueba_acceso/dt=2026-01-01/dato.txt >/dev/null

prueba() {  # prueba "<descripcion>" <debe_funcionar 1|0> comando...
  local desc="$1" espera="$2"; shift 2
  if "$@" >/dev/null 2>&1; then real=1; else real=0; fi
  if [ "$real" = "$espera" ]; then r="OK   "; else r="FALLA"; fallas=$((fallas+1)); fi
  printf '  [%s] %-62s -> %s\n' "$r" "$desc" "$([ $real = 1 ] && echo PERMITIDO || echo DENEGADO)"
}
echo "== Verificación"
prueba "u_lake_analista lista curated/"                      1 mc ls uana/datalake/curated/
prueba "u_lake_analista lee un objeto de curated/"           1 mc cat uana/datalake/curated/_prueba_acceso/dt=2026-01-01/part.txt
prueba "u_lake_analista lista raw/ (datos personales)"       0 mc ls uana/datalake/raw/
prueba "u_lake_analista lee un objeto de raw/"               0 mc cat uana/datalake/raw/_prueba_acceso/dt=2026-01-01/dato.txt
prueba "u_lake_analista escribe en curated/"                 0 poner uana/datalake/curated/_prueba_acceso/no.txt
prueba "u_nifi escribe en raw/"                              1 poner unifi/datalake/raw/_prueba_acceso/dt=2026-01-01/nifi.txt
prueba "u_nifi escribe en curated/"                          0 poner unifi/datalake/curated/_prueba_acceso/no.txt
prueba "u_nifi lee curated/"                                 0 mc cat unifi/datalake/curated/_prueba_acceso/dt=2026-01-01/part.txt
prueba "u_calidad lee raw/"                                  1 mc cat ucal/datalake/raw/_prueba_acceso/dt=2026-01-01/dato.txt
prueba "u_calidad escribe en curated/"                       1 poner ucal/datalake/curated/_prueba_acceso/dt=2026-01-01/calidad.txt
prueba "u_calidad escribe en rejected/"                      1 poner ucal/datalake/rejected/_prueba_acceso/dt=2026-01-01/r.txt
prueba "u_calidad escribe en raw/ (no debe)"                 0 poner ucal/datalake/raw/_prueba_acceso/dt=2026-01-01/no.txt

mc rm --recursive --force lake/datalake/curated/_prueba_acceso >/dev/null 2>&1
mc rm --recursive --force lake/datalake/raw/_prueba_acceso >/dev/null 2>&1
mc rm --recursive --force lake/datalake/rejected/_prueba_acceso >/dev/null 2>&1
echo
if [ "$fallas" = 0 ]; then echo "RESULTADO: TODO CUMPLE"; else echo "RESULTADO: $fallas FALLAS"; exit 1; fi
