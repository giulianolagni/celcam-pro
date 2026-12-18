#!/usr/bin/env bash
# Gera dist/v<versao>/CelCamPro-v<versao>-linux-x64.tar.gz + SHA256SUMS.txt (PyInstaller --onedir).
# Uso: ./scripts/build_linux.sh   (rode a partir de qualquer pasta; requer pyinstaller e deps do desktop)
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP="$RAIZ/desktop"

VERSAO="$(sed -nE 's/^[[:space:]]*version[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' "$DESKTOP/pyproject.toml" | head -n1)"
[ -n "$VERSAO" ] || { echo "Nao foi possivel ler a versao em desktop/pyproject.toml." >&2; exit 1; }
echo "== CelCam Pro v$VERSAO (Linux) =="

SAIDA="$RAIZ/dist/v$VERSAO"
PACOTE="CelCamPro-v$VERSAO-linux-x64"
mkdir -p "$SAIDA"

( cd "$DESKTOP" && python -m PyInstaller celcam.spec --noconfirm --clean )

# Monta a pasta do pacote: executavel + instalador da webcam virtual + LEIA-ME
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -r "$DESKTOP/dist/CelCamPro" "$STAGE/$PACOTE"
cp "$RAIZ/scripts/instalar_webcam_linux.sh" "$STAGE/$PACOTE/"
chmod +x "$STAGE/$PACOTE/instalar_webcam_linux.sh" "$STAGE/$PACOTE/CelCamPro"
cat > "$STAGE/$PACOTE/LEIA-ME.txt" <<EOF
CelCam Pro v$VERSAO (Linux x64)
1. Execute ./instalar_webcam_linux.sh para configurar a webcam virtual (v4l2loopback).
2. Para o audio do celular, instale o PortAudio (Debian/Ubuntu: sudo apt install libportaudio2).
3. Execute ./CelCamPro para abrir o aplicativo.
EOF

tar -czf "$SAIDA/$PACOTE.tar.gz" -C "$STAGE" "$PACOTE"
( cd "$SAIDA" && sha256sum "$PACOTE.tar.gz" > SHA256SUMS.txt )
echo "Gerado: $SAIDA/$PACOTE.tar.gz"
