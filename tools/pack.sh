#!/bin/bash
# Проверить и собрать файл плагина для загрузки на claude.ai: dist/product-workflow-<версия>.plugin
set -euo pipefail
cd "$(dirname "$0")/.."
command -v claude >/dev/null && claude plugin validate plugins/product-workflow --strict
v=$(python3 -c "import json;print(json.load(open('plugins/product-workflow/.claude-plugin/plugin.json'))['version'])")
mkdir -p dist; out="$PWD/dist/product-workflow-$v.plugin"; rm -f "$out"
(cd plugins/product-workflow && zip -qr "$out" . -x '*__pycache__*' '*.DS_Store')
echo "$out"
