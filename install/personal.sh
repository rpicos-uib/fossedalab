#!/bin/bash
# FOSSEDAlab on your own Linux computer (or WSL2 on Windows): no server, no root
# (except to install Podman and git if they are missing). Run it as yourself:
#
#   curl -fsSL https://raw.githubusercontent.com/rpicos-uib/fossedalab/main/install/personal.sh | bash
#   bash install/personal.sh            (from a copy of the repository: that copy is used)
#
# It is safe to run again: it updates what is there and skips what is done.
#   1. Podman and git (asks for sudo only if one is missing; apt, dnf or zypper)
#   2. FOSSEDAlab in ~/fossedalab-app (git clone, or git pull if it is there)
#   3. ~/.fossedalab.conf (Podman), and PATH and FOSSEDALAB_CONF in ~/.bashrc
#   4. the tools' image (about 15 GB: from 20 minutes to an hour, only the first time),
#      and its first start, which Podman prepares for you (a few minutes, only once)
#   5. the self-test (a few minutes; --no-test skips it)
#   6. the tutorial's op-amp in the workspace ~/fossedalab
#   7. prints how to connect an AI assistant (fossedalab mcp --print-setup)
#
# Settings (environment): FOSSEDALAB_APP (where the program goes), FOSSEDALAB_REPO
# (what to clone), FOSSEDALAB_WS (the workspace), FOSSEDALAB_CONF (the settings
# file), FOSSEDALAB_RC (the shell's start-up file).
#
# Options: --no-test (skip the self-test), --verbose (say what each step does and
# when, also inside the container: the same as FOSSEDALAB_VERBOSE=1).

# Everything is in main(), called on the last line: with "curl ... | bash", bash has
# then read the whole script, and a command reading its input cannot eat the rest of it.
main() {
set -e
REPO=${FOSSEDALAB_REPO:-https://github.com/rpicos-uib/fossedalab.git}
WS=${FOSSEDALAB_WS:-$HOME/fossedalab}
CONF=${FOSSEDALAB_CONF:-$HOME/.fossedalab.conf}
RC=${FOSSEDALAB_RC:-$HOME/.bashrc}
TEST=1
for a in "$@"; do
    case $a in
        --no-test) TEST=0 ;;
        -v|--verbose) export FOSSEDALAB_VERBOSE=1 ;;
        -h|--help) sed -n '2,23p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option $a (see --help)" >&2; exit 2 ;;
    esac
done
say() { printf '\n== %s\n' "$*"; }
die() { printf 'personal.sh: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" != 0 ] || die "run it as yourself, not as root (it asks for sudo when it needs it)"

# a copy of the repository this script is in, if any
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    d=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
    [ -x "$d/bin/fossedalab-run" ] && HERE=$d
fi
APP=${FOSSEDALAB_APP:-${HERE:-$HOME/fossedalab-app}}

say "1. Podman and git"
missing=""
for p in podman git; do command -v $p >/dev/null || missing="$missing $p"; done
if [ -n "$missing" ]; then
    echo "missing:$missing (sudo asks for your password)"
    if command -v apt-get >/dev/null; then sudo apt-get update </dev/null && sudo apt-get install -y $missing </dev/null
    elif command -v dnf >/dev/null; then sudo dnf install -y $missing
    elif command -v zypper >/dev/null; then sudo zypper install -y $missing
    else die "install$missing with your system's package manager, then run this again"; fi
fi
podman --version

say "2. FOSSEDAlab in $APP"
if [ -d "$APP/.git" ]; then
    if [ "$APP" = "$HERE" ] && [ -z "${FOSSEDALAB_APP:-}" ]; then
        echo "using this copy (not updated: git pull it yourself)"
    elif [ -z "$(git -C "$APP" status --porcelain --untracked-files=no)" ]; then
        git -C "$APP" pull --ff-only || echo "(could not update: keeping the copy as it is)"
    else
        echo "it has local changes: not updated"
    fi
elif [ -e "$APP" ]; then
    die "$APP exists and is not a copy of FOSSEDAlab: set FOSSEDALAB_APP to another folder"
else
    git clone "$REPO" "$APP"
fi
[ -x "$APP/bin/fossedalab-run" ] || die "$APP/bin/fossedalab-run is missing"

say "3. Settings: $CONF and $RC"
if [ -f "$CONF" ]; then
    echo "$CONF is there: kept"
else
    {
        echo "# FOSSEDAlab on this computer (written by install/personal.sh)"
        echo "FOSSEDALAB_RUNTIME=podman"
        echo "# FOSSEDALAB_PODMAN_AS=root   # faster first start: the tools run as the container's root (you on the disk)"
        if grep -qi microsoft /proc/version 2>/dev/null && [ -e /mnt/wslg ]; then
            echo 'FOSSEDALAB_BINDS="/home /mnt/wslg"     # WSLg: the windows reach the Windows desktop'
        fi
    } > "$CONF"
    echo "wrote $CONF"
fi
MARK="# FOSSEDAlab (install/personal.sh)"
if grep -qF "$MARK" "$RC" 2>/dev/null; then
    echo "$RC already has FOSSEDAlab's lines"
else
    printf '\n%s\nexport FOSSEDALAB_CONF=%q\nexport PATH=%q:$PATH\n' "$MARK" "$CONF" "$APP/bin" >> "$RC"
    echo "added FOSSEDALAB_CONF and PATH to $RC (new terminals get them)"
fi
export FOSSEDALAB_CONF=$CONF PATH=$APP/bin:$PATH
unset FOSSEDALAB_RUNTIME             # from the settings file from now on

say "4. The tools' image"
IMAGE=$( . "$CONF"; echo "${FOSSEDALAB_PODMAN_IMAGE:-docker.io/hpretl/iic-osic-tools:latest}" )
if podman image exists "$IMAGE"; then
    echo "$IMAGE is there (to update it: podman pull $IMAGE)"
fi
# fossedalab-run downloads it if it is missing (with its progress), and the
# first time prepares it for you (with a clock); later starts take seconds.
fossedalab-run true </dev/null || die "could not start the tools' image"
echo "the image starts"

if [ "$TEST" = 1 ]; then
    say "5. Self-test (a few minutes)"
    T=$(mktemp -d "${TMPDIR:-/tmp}/fossedalab-selftest.XXXX")
    ( cd "$T" && fossedalab-run fossedalab selftest --dir "$T" </dev/null ) || die "the self-test failed (its files: $T)"
    rm -rf "$T"
else
    say "5. Self-test skipped (--no-test); later: fossedalab selftest"
fi

say "6. The tutorial's op-amp in $WS"
fossedalab-run fossedalab -w "$WS" example opamp </dev/null

say "7. Done"
echo "Open a new terminal (or: source $RC), then: fossedalab    (the Library Manager)"
echo
fossedalab-run fossedalab mcp -w "$WS" --print-setup </dev/null
}

main "$@"
