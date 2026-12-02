"""``python3 -m fosslab``: the old name of ``python3 -m fossedalab``."""

import runpy

runpy.run_module("fossedalab", run_name="__main__", alter_sys=True)
