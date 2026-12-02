"""FOSSEDAlab: a library-based design manager for the IHP SG13G2 open PDK.

Libraries -> cells -> views, each view opened in the right FOSS tool
(xschem, KLayout, Magic, an editor), with netlisting, simulation, DRC,
LVS and parasitic extraction run from one place, and a supervisor mode
to browse every student's workspace.

Runs inside the IIC-OSIC-TOOLS image (see runtime/fossedalab-run).
"""

import os as _os

__version__ = "0.2.0"

# FOSSEDAlab was called FOSSLab until December 2026: its settings FOSSLAB_X
# count as FOSSEDALAB_X (the new name wins when both are set).
for _k, _v in list(_os.environ.items()):
    if _k.startswith("FOSSLAB_"):
        _os.environ.setdefault("FOSSEDALAB_" + _k[len("FOSSLAB_"):], _v)
