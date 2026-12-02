#!/bin/bash
# Remove FOSSEDAlab's programs and system files. Never touches user accounts,
# homes or workspaces.
#
#   sudo ./uninstall.sh            keep the image (.sif) and /etc/fossedalab.conf
#   sudo ./uninstall.sh --all      remove them too

. "$(dirname "$0")/lib.sh"
need_root
load_conf

P=${FOSSEDALAB_PREFIX:?}
for d in runtime libexec app share bin install; do rm -rf "${P:?}/$d"; done
# $P/courses and $P/shared (the courses, their students' lists and shared
# libraries) are kept even with --all: remove them by hand if you mean it.
rm -f /etc/profile.d/fossedalab.sh /etc/profile.d/fossedalab.csh \
      /usr/share/applications/fossedalab.desktop /usr/share/applications/fossedalab-supervisor.desktop \
      /usr/share/applications/fossedalab-shell.desktop
if [ "${1:-}" = "--all" ]; then
    rm -f "$FOSSEDALAB_IMAGE"
    rmdir "$(dirname "$FOSSEDALAB_IMAGE")" "$P" 2>/dev/null
    rm -f /etc/fossedalab.conf /etc/sysctl.d/90-fossedalab-userns.conf
fi
info "FOSSEDAlab removed (groups, accounts and workspaces were left alone)"
