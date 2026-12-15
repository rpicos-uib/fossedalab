#!/bin/bash
# Step 40: install FOSSEDAlab itself into $FOSSEDALAB_PREFIX, the system config,
# the PATH for every login, and desktop menu entries.

. "$(dirname "$0")/lib.sh"
need_root
load_conf

P=$FOSSEDALAB_PREFIX
info "installing FOSSEDAlab into $P"
mkdir -p "$P"
for d in runtime libexec app share install; do
    rm -rf "${P:?}/$d.new"
    cp -a "$SRC_DIR/$d" "$P/$d.new"
    # PDKs installed by hand (share/pdkroot, e.g. openMemristorPDK) are not in the source: keep them
    if [ "$d" = share ] && [ -d "$P/share/pdkroot" ] && [ ! -e "$P/share.new/pdkroot" ]; then
        mv "$P/share/pdkroot" "$P/share.new/pdkroot"
    fi
    rm -rf "${P:?}/$d"
    mv "$P/$d.new" "$P/$d"
done
find "$P/app" -name __pycache__ -type d -prune -exec rm -rf {} +

mkdir -p "$P/bin"
TOOLS_LIST="fossedalab fossedalab-supervisor fossedalab-shell fossedalab-run xschem klayout ngspice magic netgen
openvaf iverilog vvp gtkwave yosys librelane openroad qucs-s xyce gaw kpex
fosslab fosslab-supervisor fosslab-shell fosslab-run"          # the last four: the names before the rename
for t in $TOOLS_LIST; do
    ln -sfn ../runtime/fossedalab-run "$P/bin/$t"
done
ln -sfn ../install/fossedalab-course "$P/bin/fossedalab-course"      # runs on the host, not in the image
ln -sfn ../install/fossedalab-course "$P/bin/fosslab-course"
chmod 755 "$P/runtime/fossedalab-run" "$P"/libexec/* "$P/install/fossedalab-course"
chmod -R a+rX "$P/runtime" "$P/libexec" "$P/app" "$P/share" "$P/install" "$P/bin"
# courses (their files are readable by their teachers only: never chmod -R them)
mkdir -p "$P/courses" "$P/shared"
chmod 755 "$P" "$P/courses" "$P/shared"

# System configuration (an existing one is kept: it may have local edits).
if [ ! -f /etc/fossedalab.conf ] && [ -f /etc/fosslab.conf ]; then
    # an installation from before the rename: same settings, new names
    sed 's/\bFOSSLAB_/FOSSEDALAB_/g' /etc/fosslab.conf > /etc/fossedalab.conf
    info "wrote /etc/fossedalab.conf from /etc/fosslab.conf (FOSSLab's settings, renamed; the old file is kept)"
elif [ ! -f /etc/fossedalab.conf ]; then
    cp "$FOSSEDALAB_CONF_USED" /etc/fossedalab.conf
    info "wrote /etc/fossedalab.conf from $FOSSEDALAB_CONF_USED (edit it to change groups, image, tutorial URL...)"
elif [ "$FOSSEDALAB_CONF_USED" != /etc/fossedalab.conf ]; then
    info "keeping the existing /etc/fossedalab.conf (this run used $FOSSEDALAB_CONF_USED)"
fi
chmod 644 /etc/fossedalab.conf

# the PATH and menu entries of the old name, replaced by the ones below
rm -f /etc/profile.d/fosslab.sh /etc/profile.d/fosslab.csh /usr/share/applications/fosslab.desktop \
      /usr/share/applications/fosslab-supervisor.desktop /usr/share/applications/fosslab-shell.desktop
cat > /etc/profile.d/fossedalab.sh <<EOF
# FOSSEDAlab: EDA tools of the IHP SG13G2 course (xschem, klayout, ngspice, ...)
case ":\$PATH:" in *":$P/bin:"*) ;; *) PATH="$P/bin:\$PATH" ;; esac
export PATH
EOF
cat > /etc/profile.d/fossedalab.csh <<EOF
if ( "\$path" !~ *$P/bin* ) set path = ( $P/bin \$path )
EOF

# Desktop menu entries (X2Go/XFCE sessions)
mkdir -p /usr/share/applications
cat > /usr/share/applications/fossedalab.desktop <<EOF
[Desktop Entry]
Type=Application
Name=FOSSEDAlab Library Manager
Comment=IHP SG13G2 design manager (xschem, KLayout, ngspice)
Exec=$P/bin/fossedalab
Icon=applications-engineering
Terminal=false
Categories=Development;Electronics;
EOF
cat > /usr/share/applications/fossedalab-supervisor.desktop <<EOF
[Desktop Entry]
Type=Application
Name=FOSSEDAlab Supervisor
Comment=Browse the students' FOSSEDAlab workspaces
Exec=$P/bin/fossedalab-supervisor
Icon=system-users
Terminal=false
Categories=Development;Electronics;
EOF
cat > /usr/share/applications/fossedalab-shell.desktop <<EOF
[Desktop Entry]
Type=Application
Name=FOSSEDAlab Terminal
Comment=A terminal with every EDA tool of the course
Exec=xterm -title "FOSSEDAlab terminal" -e $P/bin/fossedalab-shell
Icon=utilities-terminal
Terminal=false
Categories=Development;Electronics;
EOF
info "step 40 done"
