#!/usr/bin/env bash
# Checagem rápida, usada no CI, no Stop hook e à mão: bash scripts/check.sh
# Só no CI, por serem lentos ou exigirem Windows: lint, APK debug, pytest no Windows e pacote Linux.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}"

tmp="$(mktemp -d)" || exit 2
trap 'rm -rf "$tmp"' EXIT
nomes=()
pids=()
avisos=()

# As checagens são independentes e rodam em paralelo, cada uma com o seu log.
checar() {
  local n=${#nomes[@]}
  nomes+=("$1")
  shift
  "$@" > "$tmp/$n.log" 2>&1 < /dev/null &
  pids+=($!)
}

versoes_iguais() {
  local a b
  a="$(sed -nE 's/^version *= *"([^"]+)".*/\1/p' desktop/pyproject.toml)"
  b="$(sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p' desktop/celcam/__init__.py)"
  [ -n "$a" ] && [ "$a" = "$b" ] && return 0
  echo "pyproject.toml tem '$a' e celcam/__init__.py tem '$b'"
  return 1
}

layouts_sem_hex() {
  # grep: 0 = achou, 1 = nada, 2 = erro de leitura
  grep -rnE '"#[0-9A-Fa-f]{3,8}"' android/app/src/main/res/layout*
  [ $? -eq 1 ]
}

# Uso: testes_desktop <parte> <total>. Divide os arquivos de teste entre as partes, em rodízio.
testes_desktop() {
  local py arquivos
  cd desktop || return 1
  arquivos="$(find tests -name 'test_*.py' | LC_ALL=C sort | awk -v p="$1" -v t="$2" 'NR % t == p % t')"
  [ -n "$arquivos" ] || return 1
  for py in .venv/Scripts/python.exe .venv/bin/python python python3; do
    "$py" -c "import pytest" 2>/dev/null || continue
    # shellcheck disable=SC2086 # um argumento por arquivo; os nomes não têm espaço
    "$py" -m pytest -q -p no:cacheprovider --basetemp="$tmp/pytest-$1" $arquivos
    return
  done
  echo 'pytest não encontrado: em desktop/, rode pip install -e ".[dev]"'
  return 1
}

testes_android() {
  cd android && ./gradlew testDebugUnitTest --console=plain -q
}

checar "Versão do desktop igual nos dois arquivos" versoes_iguais
checar "Layouts Android sem cor fixa" layouts_sem_hex
for parte in 1 2 3; do
  checar "Testes do desktop ($parte de 3)" testes_desktop "$parte" 3
done

# Sem o SDK, o Gradle nem configura. No CI isso é falha; fora dele, fica avisado no resumo.
if [ -n "$CI" ] || [ -d "$ANDROID_HOME" ] || [ -d "$ANDROID_SDK_ROOT" ] || [ -f android/local.properties ]; then
  checar "Testes do Android" testes_android
else
  avisos+=("Testes do Android PULADOS: Android SDK não encontrado (defina ANDROID_HOME)")
fi

# Os logs das falhas saem por último, para caberem no trecho final que o Stop hook mostra.
ok=()
falhas=()
for i in "${!pids[@]}"; do
  if wait "${pids[$i]}"; then ok+=("$i"); else falhas+=("$i"); fi
done
for i in "${ok[@]}" "${falhas[@]}"; do
  echo "== ${nomes[$i]}"
  cat "$tmp/$i.log"
done

echo
echo "== Resumo"
for a in "${avisos[@]}"; do echo "AVISO: $a"; done
for i in "${falhas[@]}"; do echo "FALHOU: ${nomes[$i]}"; done
[ ${#falhas[@]} -eq 0 ] || exit 1
echo "OK"
