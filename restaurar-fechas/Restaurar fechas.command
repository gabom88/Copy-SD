#!/bin/bash
# Devuelve a los archivos copiados con la versión JavaScript su fecha original.
# Lee fechas.txt. Solo cambia la fecha de modificación, nunca el contenido.
# Uso opcional: bash "Restaurar fechas.command" "/ruta/de/la/carpeta"
dir="${1:-$(cd "$(dirname "$0")" && pwd)}"

if [ -z "$1" ] && [ ! -f "$dir/fechas.txt" ] && command -v osascript >/dev/null; then
  echo "No hay fechas.txt junto a este script. Elige la carpeta donde copiaste los archivos."
  dir="$(osascript -e 'POSIX path of (choose folder with prompt "Elige la carpeta donde copiaste los archivos (la que tiene fechas.txt)")' 2>/dev/null)"
  [ -z "$dir" ] && { echo "Cancelado. No se cambió nada."; exit 1; }
fi
if [ ! -f "$dir/fechas.txt" ]; then
  echo "No encuentro fechas.txt en: $dir"
  echo "No se cambió nada."
  exit 1
fi

ok=0; faltan=0; mal=0
tab="$(printf '\t')"
while IFS="$tab" read -r ms nombre || [ -n "$ms" ]; do
  nombre="${nombre%$'\r'}"
  case "$ms" in ''|*[!0-9]*) continue ;; esac
  # Solo nombres simples: nunca tocar nada fuera de esta carpeta.
  case "$nombre" in ''|..|*/*|*\\*) mal=$((mal+1)); continue ;; esac
  [ -f "$dir/$nombre" ] || { faltan=$((faltan+1)); continue; }
  s=$((ms/1000))
  # macOS usa "date -r segundos"; Linux usa "date -d @segundos".
  t="$(date -u -d "@$s" +%Y%m%d%H%M.%S 2>/dev/null || date -u -r "$s" +%Y%m%d%H%M.%S)"
  if TZ=UTC0 touch -m -t "$t" "$dir/$nombre"; then ok=$((ok+1)); else mal=$((mal+1)); fi
done < "$dir/fechas.txt"

echo "Fechas restauradas: $ok"
[ "$faltan" -gt 0 ] && echo "Ya no están en la carpeta: $faltan"
[ "$mal" -gt 0 ] && { echo "Con error: $mal"; exit 1; }
exit 0
