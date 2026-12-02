"""FOSSEDAlab was FOSSLab: what existed under the old name keeps working.

    python3 tests/test_rename.py      (no tools needed)
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
os.environ["FOSSLAB_EDITOR"] = "old-editor"          # an old setting
os.environ.pop("FOSSEDALAB_EDITOR", None)

from fossedalab import config, course  # noqa: E402
from fossedalab.workspace import Workspace  # noqa: E402

fails = []
done = []


def check(name, cond):
    done.append(name)
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


check("FOSSLAB_X settings read as FOSSEDALAB_X", config.editor() == "old-editor")
with tempfile.TemporaryDirectory() as t:
    home = Path(t)
    old, new = home / "ann", home / "bob"
    (old / "fosslab").mkdir(parents=True)
    (old / "fosslab-micro").mkdir()
    (new / "fossedalab").mkdir(parents=True)
    check("old student: ~/fosslab", config.student_workspace("", old) == old / "fosslab")
    check("new student: ~/fossedalab", config.student_workspace("", new) == new / "fossedalab")
    check("old course workspace ~/fosslab-<id>", course.workspace_of("micro", old) == old / "fosslab-micro")
    check("new course workspace ~/fossedalab-<id>", course.workspace_of("micro", new) == new / "fossedalab-micro")
    (old / "fosslab" / "fosslab.lib").write_text("DEFINE work libs/work\n")
    ws = Workspace(old / "fosslab")
    check("workspace with fosslab.lib", ws.lib_file.name == "fosslab.lib" and ws.exists())
    ws2 = Workspace(new / "fossedalab")
    ws2.init()
    check("new workspace: fossedalab.lib", (new / "fossedalab" / "fossedalab.lib").is_file())
    check("python3 -m fosslab", subprocess.run([sys.executable, "-m", "fosslab", "--version"], capture_output=True,
                                               text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "app")}
                                               ).stdout.startswith("fossedalab"))
    import fosslab.simenv
    import fossedalab.simenv
    check("import fosslab.x is fossedalab.x", fosslab.simenv is fossedalab.simenv)
print(f"{len(done)} passed," if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
