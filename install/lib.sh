# Shared helpers for the FOSSEDAlab install scripts (bash 4.2: Scientific Linux 7).
# shellcheck shell=bash

set -o pipefail

INSTALL_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC_DIR=$(dirname "$INSTALL_DIR")
LOG=${FOSSEDALAB_INSTALL_LOG:-/var/log/fossedalab-install.log}

info() { echo "[fossedalab] $*" | tee -a "$LOG" >&2; }
warn() { echo "[fossedalab] WARNING: $*" | tee -a "$LOG" >&2; }
die()  { echo "[fossedalab] ERROR: $*" | tee -a "$LOG" >&2; exit 1; }

need_root() {
    [ "$(id -u)" -eq 0 ] || die "run this as root (sudo $0)"
}

# FOSSEDAlab was FOSSLab until December 2026: FOSSLAB_X settings count as FOSSEDALAB_X.
old_settings() {
    local v n
    for v in $(compgen -A variable FOSSLAB_); do
        n=FOSSEDALAB_${v#FOSSLAB_}
        if [ -z "${!n+x}" ]; then printf -v "$n" '%s' "${!v}"; export "${n?}"; fi
    done
}

load_conf() {
    # The installed config wins over the template next to these scripts
    # (an installation from before the rename has /etc/fosslab.conf).
    local conf=${FOSSEDALAB_CONF:-${FOSSLAB_CONF:-}}
    if [ -z "$conf" ]; then
        if [ -r /etc/fossedalab.conf ]; then conf=/etc/fossedalab.conf
        elif [ -r /etc/fosslab.conf ]; then conf=/etc/fosslab.conf
        else conf=$INSTALL_DIR/fossedalab.conf; fi
    fi
    old_settings
    # shellcheck source=/dev/null
    . "$conf" || die "cannot read $conf"
    old_settings
    export FOSSEDALAB_CONF_USED=$conf
}

el_version() {
    # 7 for SL7/CentOS 7/RHEL 7, 8, 9, ... ; empty if not an EL system
    if [ -r /etc/os-release ]; then
        # shellcheck source=/dev/null
        ( . /etc/os-release; echo "${VERSION_ID%%.*}" )
    elif [ -r /etc/redhat-release ]; then
        sed -n 's/.*release \([0-9]*\).*/\1/p' /etc/redhat-release
    fi
}

os_name() {
    if [ -r /etc/redhat-release ]; then cat /etc/redhat-release; else uname -sr; fi
}

free_gb() {
    # free space (GB) on the filesystem holding $1 (or its nearest parent)
    local d=$1
    while [ ! -d "$d" ]; do d=$(dirname "$d"); done
    df -Pk "$d" | awk 'NR==2 {print int($4/1024/1024)}'
}

run_logged() {
    info "\$ $*"
    "$@" 2>&1 | tee -a "$LOG"
    return "${PIPESTATUS[0]}"
}
