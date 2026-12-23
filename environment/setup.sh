#!/bin/bash
# Скрипт облачной среды 3d-designer: вставить в поле Setup script на claude.ai/code.
# Источник правды - этот файл. После правки обновите поле в среде вручную.
# Ошибка одной группы не мешает остальным и не блокирует сессию: чего не хватает, покажет check_env.py.
log=/tmp/3d-designer-setup.log; : > "$log"
sudo=""; [ "$(id -u)" = 0 ] || sudo="sudo"

system() {
  export DEBIAN_FRONTEND=noninteractive
  # calculix-ccx: расчёт прочности; остальное нужно Gmsh, PyMeshLab и Blender
  $sudo apt-get update -qq
  $sudo apt-get install -y -qq --no-install-recommends calculix-ccx libopengl0 libglu1-mesa libegl1 libxi6 libxkbcommon0 libsm6
}
python_group() { pip install --break-system-packages --no-cache-dir -q "$@"; }

run() {  # имя, команда: один повтор на случай сбоя сети
  local name=$1; shift
  if "$@" >> "$log" 2>&1 || "$@" >> "$log" 2>&1; then echo "готово: $name"; else echo "НЕ УСТАНОВЛЕНО: $name, журнал $log"; fi
}

run "системные пакеты" system &
# Одним вызовом нельзя: если не найдётся bpy под версию Python, не поставится ничего.
( run "модели, чертежи, таблицы" python_group "build123d~=0.15" trimesh scipy networkx matplotlib openpyxl pytest
  run "сетки" python_group manifold3d scikit-image rtree pymeshlab
  run "расчёт прочности" python_group gmsh
  run "Blender" python_group bpy ) &
wait
exit 0
