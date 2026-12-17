#!/bin/bash
# All FOSSEDAlab tests, inside the image, on private Xvfb displays.
#   tests/run_all.sh            (uses FOSSEDALAB_RUNTIME, e.g. podman on a workstation)
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
RUN="$ROOT/bin/fossedalab-run"
TMP=$(mktemp -d /tmp/fossedalab-tests.XXXX)
fail=0
echo "== the old name (FOSSLab): settings, workspaces, commands"
python3 "$HERE/test_rename.py" > "$TMP/rename.txt" || fail=1
grep -v '^PASS' "$TMP/rename.txt"
echo "== the WordPress plugin: chapters, PDK selector (PHP)"
if command -v php >/dev/null; then
    # placeholders filled, values present, PDK fallback and selector (a change of the
    # rendering itself is checked against a snapshot by hand: test_plugin.php snapshot/check)
    php "$HERE/test_plugin.php" snapshot "$TMP/plugin_ref" >/dev/null
    php "$HERE/test_plugin.php" check "$TMP/plugin_ref" > "$TMP/plugin.txt" || fail=1
    grep -v '^PASS' "$TMP/plugin.txt"
    # a copy of the plugin with a second PDK
    D=$TMP/plugin_demo; cp -r "$ROOT/wordpress/fossedalab-tutorial" "$D"
    mkdir -p "$D/content/pdk/demo" "$D/content/img/demo"
    printf '[{"pdk": "ihp-sg13g2", "title": "IHP SG13G2"}, {"pdk": "demo", "title": "Demo PDK"}]\n' > "$D/content/pdks.json"
    printf '{"a0": "12.34"}\n' > "$D/content/values/demo.json"
    printf '<p>DEMO CHAPTER a0={{v:a0}}</p><img src="{{img}}/lm_tour.png"><img src="{{img}}/xschem_tb_ac.png">\n' \
        > "$D/content/pdk/demo/03-simulation.html"
    cp "$D/content/img/lm_tour.png" "$D/content/img/demo/"
    FL_PLUGIN=$D php "$HERE/test_plugin.php" demo > "$TMP/plugin_demo.txt" || fail=1
    grep -v '^PASS' "$TMP/plugin_demo.txt"
else
    echo "(php not installed: skipped)"
fi
echo "== PDK descriptions (share/pdks)"
"$RUN" python3 "$HERE/test_pdks.py" > "$TMP/pdks.txt" || fail=1
grep -v '^PASS' "$TMP/pdks.txt"
echo "== the MCP server (fossedalab mcp: protocol, tools, jobs, record, exam switch)"
"$RUN" python3 "$HERE/test_mcp.py" "$TMP/mcp" > "$TMP/mcp.txt" 2>&1 || fail=1
grep -E '^FAIL|ALL PASS|FAILED' "$TMP/mcp.txt"
echo "== self-test (tools + full IHP flow)"
"$RUN" bash -c "cd $TMP && python3 -m fossedalab selftest --dir $TMP" || fail=1
echo "== self-test of the other PDKs (corners, Monte Carlo, DRC, LVS, PEX)"
for pdk in sky130A gf180mcuD ihp-sg13cmos5l; do
    "$RUN" bash -c "cd $TMP && python3 -m fossedalab selftest --pdk $pdk --dir $TMP" > "$TMP/selftest-$pdk.txt" 2>&1 \
        && echo "$pdk: $(tail -1 "$TMP/selftest-$pdk.txt" | tr -s ' ')" \
        || { echo "FAIL $pdk"; grep -E 'FAIL|kept' "$TMP/selftest-$pdk.txt"; fail=1; }
done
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
echo "== the AI assistant's record: supervisor roster and panel, Help > Assistant record (Tk)"
"$RUN" bash -c "
exec 3>$TMP/display7; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display7) python3 $HERE/test_assistant_gui.py $TMP/assistant $TMP/assistant_shots; rc=\$?
kill \$XP; exit \$rc" || fail=1
echo "== the MCP server's GUI tools with a Library Manager, and the Simulation Environment's reload (Tk)"
"$RUN" bash -c "
exec 3>$TMP/display8; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display8) python3 $HERE/test_gui_tools.py $TMP/guitools $TMP/guitools_shots; rc=\$?
kill \$XP; exit \$rc" || fail=1
echo "== example opamp-supervisor: the tutorial's walkthroughs done, against the tutorial's numbers"
"$RUN" python3 "$HERE/test_example_supervisor.py" "$TMP/example_sup" || fail=1
echo "== op-amp example: build, DRC, LVS, corners, Monte Carlo, Verilog-A model"
"$RUN" bash -c "
set -e
W=$TMP/opamp; python3 -m fossedalab -w \$W init >/dev/null
python3 -m fossedalab -w \$W example opamp --solution >/dev/null
python3 -m fossedalab -w \$W drc opamp_tut opamp > \$W/drc.txt; grep -q '^DRC opamp_tut/opamp: PASS' \$W/drc.txt && echo 'PASS opamp DRC'
python3 -m fossedalab -w \$W lvs opamp_tut opamp > \$W/lvs.txt; grep -q '^LVS opamp_tut/opamp: PASS' \$W/lvs.txt && echo 'PASS opamp LVS'
python3 -m fossedalab -w \$W corners opamp_tut tb_opamp_ac > \$W/c.txt && grep -q '^pm ' \$W/c.txt && echo 'PASS corners (15)'
python3 -m fossedalab -w \$W mc opamp_tut tb_opamp_ac -n 20 > \$W/m.txt && grep -q '^vos ' \$W/m.txt && echo 'PASS Monte Carlo (20 runs)'
python3 -m fossedalab -w \$W va opamp_tut opamp > \$W/va.txt; grep -q '^VA opamp_tut/opamp: PASS' \$W/va.txt && echo 'PASS Verilog-A compile'
python3 -m fossedalab -w \$W mc opamp_tut tb_opamp_ac --setup model -n 10 > \$W/v.txt && grep -q '^pm ' \$W/v.txt && echo 'PASS model Monte Carlo'
" || { echo "FAIL op-amp example"; fail=1; }
echo "== op-amp example in SKY130: build, DRC, LVS, PEX, corners, Monte Carlo, the exercise's solution"
"$RUN" bash -c "
set -e
W=$TMP/opamp130; python3 -m fossedalab -w \$W init --pdk sky130A >/dev/null
python3 -m fossedalab -w \$W example opamp >/dev/null
test -f \$W/libs/opamp_tut/opamp/opamp.sch && test -f \$W/libs/opamp_tut/opamp/opamp.gds && echo 'PASS sky130 op-amp: schematic and layout'
python3 -m fossedalab -w \$W drc opamp_tut opamp > \$W/drc.txt; grep -q '^DRC opamp_tut/opamp: PASS' \$W/drc.txt && echo 'PASS sky130 opamp DRC'
python3 -m fossedalab -w \$W lvs opamp_tut opamp > \$W/lvs.txt; grep -q '^LVS opamp_tut/opamp: PASS' \$W/lvs.txt && echo 'PASS sky130 opamp LVS (MIM capacitor renamed for KLayout)'
python3 -m fossedalab -w \$W pex opamp_tut opamp > \$W/pex.txt; grep -q '^PEX opamp_tut/opamp: PASS' \$W/pex.txt && echo 'PASS sky130 opamp PEX'
grep -q nfet_01v8 \$W/libs/opamp_tut/opamp/opamp.sch && ! grep -q sg13 \$W/libs/opamp_tut/opamp/opamp.sch && echo 'PASS sky130 devices only'
python3 -m fossedalab -w \$W corners opamp_tut tb_opamp_ac > \$W/c.txt && grep -q '^pm ' \$W/c.txt && echo 'PASS sky130 corners (15)'
python3 -m fossedalab -w \$W mc opamp_tut tb_opamp_ac -n 10 > \$W/m.txt && grep -q '^vos ' \$W/m.txt && echo 'PASS sky130 Monte Carlo (10 runs)'
python3 -m fossedalab -w \$W example opamp --solution >/dev/null
python3 -m fossedalab -w \$W sim opamp_tut tb_opamp_ac --setup model_2pole > \$W/s2.txt 2>&1
python3 - \$W/s2.txt <<'PY' && echo 'PASS sky130: the solution, a two-pole model (PM near 59, not 89)'
import re, sys
t = open(sys.argv[1]).read()
pm = float(re.search(r'^pm = (\S+)', t, re.M).group(1))
assert 56.5 < pm < 60.5, pm      # one random draw (200 runs: 57.3 ... 59.3); one pole would be 89
PY
" || { echo "FAIL op-amp example in SKY130"; fail=1; }
echo "== projects (chaining, same chips, re-runs, window) and the calculator"
"$RUN" bash -c "
set -e
python3 $HERE/test_project.py
rc=0; python3 $HERE/test_project.py --run $TMP/opamp > $TMP/project.txt 2>&1 || rc=1
grep -E '^(PASS|FAIL)|passed,' $TMP/project.txt; [ \$rc = 0 ]
rc=0; python3 $HERE/test_calculator.py $TMP/opamp > $TMP/calculator.txt 2>&1 || rc=1
grep -E '^(FAIL)|passed,' $TMP/calculator.txt; [ \$rc = 0 ]
exec 3>$TMP/display3; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; DISPLAY=:\$(cat $TMP/display3) python3 $HERE/test_project.py --gui $TMP/opamp; rc=\$?
kill \$XP; exit \$rc" || { echo "FAIL projects"; fail=1; }

echo "== analyses from forms and parametric sweeps (command line and Tk)"
"$RUN" bash -c "
set -e
W=$TMP/opamp
python3 -m fossedalab -w \$W sweep opamp_tut tb_opamp_ac --var vdd=1.1,1.2,1.3 --var temp=-40,125 -j 6 > \$W/sw.txt
grep -q '^ *1.2 *-40 *58.98' \$W/sw.txt && echo 'PASS sweep (6 points, values as the corners)'
cp \$W/libs/opamp_tut/tb_opamp_ac/tb_opamp_ac.simenv.json \$W/libs/opamp_tut/tb_opamp_ac/tb_opamp_ac.cli.simenv.json
python3 -m fossedalab -w \$W analyses opamp_tut tb_opamp_ac --setup cli --import > \$W/an.txt
grep -q '^ac dec 50 1 10G' \$W/an.txt && echo 'PASS analyses imported from the testbench'
python3 $HERE/test_testbench_analyses.py \$W > \$W/tba.txt || { grep -E '^FAIL|FAILED' \$W/tba.txt; exit 1; }; echo 'PASS changed analyses keep the testbench measurements'
exec 3>$TMP/display4; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; rc=0; DISPLAY=:\$(cat $TMP/display4) python3 $HERE/test_simenv_helper.py \$W $TMP/helper_shots > $TMP/helper.txt 2>&1 || rc=1
kill \$XP; grep -E '^(FAIL|ALL PASS)|FAILED' $TMP/helper.txt; exit \$rc" || { echo "FAIL analyses and sweeps"; fail=1; }

echo "== adding a PDK (detection, wizard) and replacing devices (Python and Tk)"
"$RUN" bash -c "
exec 3>$TMP/display6; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; rc=0; DISPLAY=:\$(cat $TMP/display6) timeout 300 python3 $HERE/test_pdk_tools.py $TMP/pdktools > $TMP/pdktools.txt 2>&1 || rc=1
kill \$XP; grep -E '^(FAIL|ALL PASS)|FAILED|Traceback' $TMP/pdktools.txt; exit \$rc" || { echo "FAIL pdk tools"; fail=1; }
echo "== a PDK from its detected description: self-test (sky130A, as if new)"
"$RUN" bash -c "export HOME=$TMP/newpdk XDG_CACHE_HOME=$TMP/newpdk/.cache; mkdir -p \$HOME; cd $TMP
python3 -m fossedalab pdk-detect /foss/pdks/sky130A --name sky130A-new --save >/dev/null &&
python3 -m fossedalab selftest --pdk sky130A-new --dir $TMP" > "$TMP/newpdk.txt" 2>&1 \
    && echo "sky130A-new: $(tail -1 "$TMP/newpdk.txt" | tr -s ' ')" \
    || { echo "FAIL sky130A-new"; grep -E 'FAIL|kept' "$TMP/newpdk.txt"; fail=1; }
echo "== several workspaces, importing libraries (Python, command line and Tk)"
"$RUN" bash -c "
exec 3>$TMP/display5; Xvfb -displayfd 3 -screen 0 1400x900x24 -nolisten tcp >/dev/null 2>&1 & XP=\$!
sleep 2; rc=0; DISPLAY=:\$(cat $TMP/display5) timeout 300 python3 $HERE/test_workspaces.py $TMP/workspaces > $TMP/workspaces.txt 2>&1 || rc=1
kill \$XP; grep -E '^(FAIL|ALL PASS)|FAILED|Traceback' $TMP/workspaces.txt; exit \$rc" || { echo "FAIL workspaces"; fail=1; }

if command -v podman >/dev/null && [ "${FOSSEDALAB_SKIP_ROOT_TESTS:-}" != 1 ]; then
    echo "== courses on the server side (root, in throwaway CentOS 7 / Rocky 9 / Ubuntu containers)"
    bash "$HERE/test_courses.sh" | grep -v '^PASS' || fail=1
fi

echo
[ $fail -eq 0 ] && echo "ALL TESTS PASSED ($TMP)" || echo "SOME TESTS FAILED ($TMP)"
exit $fail
