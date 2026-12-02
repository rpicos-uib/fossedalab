#!/bin/bash
# Add students to the course (creating their accounts if needed) and give
# the teachers read access to their FOSSEDAlab workspace.
#
#   add_students.sh students.csv          one student per line: user[,Full Name[,password]]
#   add_students.sh alice bob carol       existing accounts or new ones
#   add_students.sh --acl-only alice      only (re)apply the access rights
#
# New accounts get the password from the CSV, or a random one; random
# passwords are written to /root/fossedalab_passwords.txt (root only) and must
# be changed at the first login.
#
# Access model: the teachers' group gets traverse (x) on the student's home
# and $FOSSEDALAB_ACL_MODE (rX = read) on ~/fossedalab, inherited by new files
# (default ACLs). Nothing else in the home is readable to them.

. "$(dirname "$0")/lib.sh"
need_root
load_conf

ACL_ONLY=no
if [ "${1:-}" = "--acl-only" ]; then ACL_ONLY=yes; shift; fi
[ $# -ge 1 ] || { sed -n '2,16p' "$0"; exit 2; }

PWFILE=/root/fossedalab_passwords.txt

valid_user() {
    # a Unix user name: lowercase letters, digits, _ and -, starting with a letter or _
    [[ "$1" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]]
}

setup_one() {
    local user=$1 name=${2:-} pass=${3:-}
    if ! valid_user "$user"; then
        warn "'$user' is not a valid user name: skipped (a CSV file must exist: give its path)"
        return
    fi
    if ! id "$user" >/dev/null 2>&1; then
        [ "$ACL_ONLY" = yes ] && { warn "$user does not exist"; return; }
        info "creating account $user"
        useradd -m -c "${name:-FOSSEDAlab student}" -G "$FOSSEDALAB_STUDENT_GROUP" "$user" || { warn "useradd $user failed"; return; }
        if [ -z "$pass" ]; then
            pass=$(tr -dc 'A-HJ-NP-Za-km-z2-9' < /dev/urandom | head -c 10)
            umask 077
            echo "$user $pass" >> "$PWFILE"
        fi
        echo "$user:$pass" | chpasswd
        chage -d 0 "$user"            # change the password at first login
    else
        id -nG "$user" | tr ' ' '\n' | grep -qx "$FOSSEDALAB_STUDENT_GROUP" \
            || usermod -aG "$FOSSEDALAB_STUDENT_GROUP" "$user"
    fi

    local home ws
    home=$(getent passwd "$user" | cut -d: -f6)
    ws=$home/$FOSSEDALAB_WS_NAME
    [ -d "$home" ] || { warn "$user has no home directory"; return; }
    if [ ! -d "$ws" ]; then
        install -d -o "$user" -g "$(id -gn "$user")" -m 750 "$ws"
    fi
    setfacl -m "g:$FOSSEDALAB_STAFF_GROUP:x" "$home"
    setfacl -R -m "g:$FOSSEDALAB_STAFF_GROUP:$FOSSEDALAB_ACL_MODE" "$ws"
    find "$ws" -type d -exec setfacl -d -m "g:$FOSSEDALAB_STAFF_GROUP:$FOSSEDALAB_ACL_MODE" {} +
    info "$user: workspace $ws, teachers have '$FOSSEDALAB_ACL_MODE'"
}

# Something that looks like a file but is not there: stop, never create
# an account named after it.
for a in "$@"; do
    case "$a" in
        */*|*.csv|*.txt) [ -f "$a" ] || die "file not found: $a (run from its folder or give the full path)" ;;
    esac
done

if [ $# -eq 1 ] && [ -f "$1" ]; then
    while IFS=, read -r user name pass; do
        user=$(echo "$user" | tr -d '[:space:]\r')
        name=${name%$'\r'}            # CSV saved on Windows/Excel: CRLF line ends
        pass=${pass%$'\r'}
        case "$user" in ''|\#*) continue ;; esac
        setup_one "$user" "$name" "$pass"
    done < "$1"
else
    for u in "$@"; do setup_one "$u"; done
fi
[ -f "$PWFILE" ] && chmod 600 "$PWFILE" && info "new passwords: $PWFILE"
exit 0
