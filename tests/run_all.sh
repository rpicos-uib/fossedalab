#!/bin/bash
# All FOSSLab tests, inside the image, on private Xvfb displays.
#   tests/run_all.sh            (uses FOSSLAB_RUNTIME, e.g. podman on a workstation)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
RUN="$ROOT/bin/fosslab-run"
TMP=$(mktemp -d /tmp/fosslab-tests.XXXX)
fail=0
echo "== self-test (tools + full IHP flow)"
"$RUN" bash -c "cd $TMP && python3 -m fosslab selftest --dir $TMP" || fail=1
echo "== demo workspace"
"$RUN" python3 "$HERE/make_demo_ws.py" "$TMP/demo" || fail=1
echo "== xschem and KLayout integration"
"$RUN" bash "$HERE/gui_integration.sh" "$TMP/demo" || fail=1
echo "== Library Manager, hierarchy, flows, supervisor (Tk)"
"$RUN" bash -c "
exec 3>$TMP/display1; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display1) python3 $HERE/test_gui_smoke.py $TMP/demo $TMP/shots; rc=\$?
kill \$XP; exit \$rc" || fail=1
echo "== courses: supervisor, wizard, students' courses (Tk)"
"$RUN" bash -c "
exec 3>$TMP/display2; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display2) python3 $HERE/test_courses_gui.py $TMP/courses $TMP/courses_shots; rc=\$?
kill \$XP; exit \$rc" || fail=1
echo "== op-amp example: build, DRC, LVS, corners, Monte Carlo, Verilog-A model"
"$RUN" bash -c "
set -e
W=$TMP/opamp; python3 -m fosslab -w \$W init >/dev/null
python3 -m fosslab -w \$W example opamp --solution >/dev/null
python3 -m fosslab -w \$W drc opamp_tut opamp > \$W/drc.txt; grep -q '^DRC opamp_tut/opamp: PASS' \$W/drc.txt && echo 'PASS opamp DRC'
python3 -m fosslab -w \$W lvs opamp_tut opamp > \$W/lvs.txt; grep -q '^LVS opamp_tut/opamp: PASS' \$W/lvs.txt && echo 'PASS opamp LVS'
python3 -m fosslab -w \$W corners opamp_tut tb_opamp_ac > \$W/c.txt && grep -q '^pm ' \$W/c.txt && echo 'PASS corners (15)'
python3 -m fosslab -w \$W mc opamp_tut tb_opamp_ac -n 20 > \$W/m.txt && grep -q '^vos ' \$W/m.txt && echo 'PASS Monte Carlo (20 runs)'
python3 -m fosslab -w \$W va opamp_tut opamp > \$W/va.txt; grep -q '^VA opamp_tut/opamp: PASS' \$W/va.txt && echo 'PASS Verilog-A compile'
python3 -m fosslab -w \$W mc opamp_tut tb_opamp_ac --setup model -n 10 > \$W/v.txt && grep -q '^pm ' \$W/v.txt && echo 'PASS model Monte Carlo'
" || { echo "FAIL op-amp example"; fail=1; }
echo "== projects: logic, op-amp project (chaining, same chips, re-runs), window"
"$RUN" bash -c "
set -e
python3 $HERE/test_project.py
rc=0; python3 $HERE/test_project.py --run $TMP/opamp > $TMP/project.txt 2>&1 || rc=1
grep -E '^(PASS|FAIL)|passed,' $TMP/project.txt; [ \$rc = 0 ]
exec 3>$TMP/display3; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display3) python3 $HERE/test_project.py --gui $TMP/opamp; rc=\$?
kill \$XP; exit \$rc" || { echo "FAIL projects"; fail=1; }

if command -v podman >/dev/null && [ "${FOSSLAB_SKIP_ROOT_TESTS:-}" != 1 ]; then
    echo "== courses on the server side (root, in throwaway CentOS 7 / Rocky 9 / Ubuntu containers)"
    bash "$HERE/test_courses.sh" | grep -v '^PASS' || fail=1
fi

echo
[ $fail -eq 0 ] && echo "ALL TESTS PASSED ($TMP)" || echo "SOME TESTS FAILED ($TMP)"
exit $fail
