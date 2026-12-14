#!/usr/bin/env bash
# Instala e configura o v4l2loopback para a webcam virtual do CelCam Pro no Linux.
#
# Uso:
#   ./instalar_webcam_linux.sh              # instala (se preciso), carrega o modulo e persiste
#   ./instalar_webcam_linux.sh --verificar  # apenas mostra o status
#   ./instalar_webcam_linux.sh --remover    # descarrega o modulo e remove a persistencia
#
# Sem o v4l2loopback o app continua funcionando (preview e controles), apenas sem webcam virtual.
set -euo pipefail

NUMERO_VIDEO=10
ROTULO="CelCam Pro"
ARQ_MODULOS="/etc/modules-load.d/celcam-v4l2loopback.conf"
ARQ_OPCOES="/etc/modprobe.d/celcam-v4l2loopback.conf"

mensagem() { printf '\033[36m%s\033[0m\n' "$*"; }
erro() { printf '\033[31mErro: %s\033[0m\n' "$*" >&2; }

sudo_se_preciso() {
    if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi
}

modulo_disponivel() { modinfo v4l2loopback >/dev/null 2>&1; }
modulo_carregado() { lsmod | grep -q '^v4l2loopback'; }

mostrar_status() {
    mensagem "== Webcam virtual (v4l2loopback) - status =="
    if modulo_disponivel; then echo "Modulo     : instalado"; else echo "Modulo     : NAO instalado"; fi
    if modulo_carregado; then echo "Carregado  : sim"; else echo "Carregado  : nao"; fi
    if [ -e "/dev/video${NUMERO_VIDEO}" ]; then
        echo "Dispositivo: /dev/video${NUMERO_VIDEO}"
    else
        echo "Dispositivo: /dev/video${NUMERO_VIDEO} ausente"
    fi
}

instalar_pacote() {
    if modulo_disponivel; then return 0; fi
    mensagem "Instalando v4l2loopback..."
    if command -v apt-get >/dev/null 2>&1; then
        sudo_se_preciso apt-get update
        sudo_se_preciso apt-get install -y v4l2loopback-dkms v4l2loopback-utils "linux-headers-$(uname -r)" || \
            sudo_se_preciso apt-get install -y v4l2loopback-dkms v4l2loopback-utils
    elif command -v dnf >/dev/null 2>&1; then
        sudo_se_preciso dnf install -y v4l2loopback
    elif command -v pacman >/dev/null 2>&1; then
        sudo_se_preciso pacman -S --noconfirm v4l2loopback-dkms v4l2loopback-utils linux-headers
    elif command -v zypper >/dev/null 2>&1; then
        sudo_se_preciso zypper install -y v4l2loopback-kmp-default v4l2loopback-utils
    else
        erro "Gerenciador de pacotes nao reconhecido. Instale o v4l2loopback manualmente."
        exit 1
    fi
}

carregar_modulo() {
    if modulo_carregado; then
        mensagem "Modulo ja carregado."
        return 0
    fi
    mensagem "Carregando modulo v4l2loopback..."
    sudo_se_preciso modprobe v4l2loopback devices=1 video_nr="${NUMERO_VIDEO}" card_label="${ROTULO}" exclusive_caps=1
}

persistir() {
    mensagem "Configurando carregamento automatico no boot..."
    echo "v4l2loopback" | sudo_se_preciso tee "${ARQ_MODULOS}" >/dev/null
    echo "options v4l2loopback devices=1 video_nr=${NUMERO_VIDEO} card_label=\"${ROTULO}\" exclusive_caps=1" \
        | sudo_se_preciso tee "${ARQ_OPCOES}" >/dev/null
}

remover() {
    mensagem "Removendo configuracao do v4l2loopback..."
    if modulo_carregado; then sudo_se_preciso modprobe -r v4l2loopback || erro "Modulo em uso; feche apps que usam a webcam."; fi
    sudo_se_preciso rm -f "${ARQ_MODULOS}" "${ARQ_OPCOES}"
}

case "${1:-}" in
    --verificar) mostrar_status ;;
    --remover) remover; mostrar_status ;;
    "")
        instalar_pacote
        carregar_modulo
        persistir
        mostrar_status
        if [ -e "/dev/video${NUMERO_VIDEO}" ]; then
            mensagem "Pronto. Se o app nao enxergar o dispositivo, adicione seu usuario ao grupo 'video' e reinicie a sessao."
        fi
        ;;
    *) erro "Opcao desconhecida: $1"; exit 2 ;;
esac
