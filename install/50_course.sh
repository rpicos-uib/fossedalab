#!/bin/bash
# Step 50: course groups, teachers, and the supervisor's read access to
# every student already in the student group.

. "$(dirname "$0")/lib.sh"
need_root
load_conf

getent group "$FOSSEDALAB_STUDENT_GROUP" >/dev/null || run_logged groupadd "$FOSSEDALAB_STUDENT_GROUP"
getent group "$FOSSEDALAB_STAFF_GROUP" >/dev/null || run_logged groupadd "$FOSSEDALAB_STAFF_GROUP"

for t in $FOSSEDALAB_TEACHERS; do
    if id "$t" >/dev/null 2>&1; then
        run_logged usermod -aG "$FOSSEDALAB_STAFF_GROUP" "$t"
    else
        warn "teacher $t does not exist (create the account, then run this step again)"
    fi
done

# Existing students: re-apply the ACLs (safe to repeat).
members=$(getent group "$FOSSEDALAB_STUDENT_GROUP" | cut -d: -f4 | tr ',' ' ')
for u in $members; do
    "$INSTALL_DIR/add_students.sh" --acl-only "$u"
done
# Courses: the setup above is one course; the first time, it becomes the
# course 'default' (its students keep ~/fossedalab), managed from then on in the
# Supervisor (Courses menu) or with fossedalab-course.
if [ ! -f "$FOSSEDALAB_PREFIX/courses/default.course" ] && [ -n "$members" ] \
   && [ -x "$FOSSEDALAB_PREFIX/install/fossedalab-course" ]; then
    info "making the current students the course 'default'"
    "$FOSSEDALAB_PREFIX/install/fossedalab-course" import-legacy || warn "could not create the course 'default'"
fi
info "step 50 done (students: ${members:-none yet; add them with add_students.sh})"
