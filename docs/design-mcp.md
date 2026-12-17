# Design: an MCP server for FOSSEDAlab

Status: **draft**. The user answered the open questions on 2026-12-17: it is for anybody, it is read+run by default,
it keeps a record of the assistant's work that the supervisor can check (and it tells the students so), and it gets a tutorial page.
Steps 1-7 and 4b are committed, pushed and installed on ammon (d61ccca ... 474dec0); step 8 is half done
(tried as a teacher, not yet as a student); see HANDOFF.md.

## Goal
An AI assistant (Claude Code, Claude Desktop or any MCP client) can work in a FOSSEDAlab workspace the way
a student does in the Library Manager and the Simulation Environment. It can:
- look at libraries, cells, setups and results;
- run simulations, corners, Monte Carlo, sweeps, projects, DRC, LVS and PEX, and read the numbers;
- change a testbench's setup (variables, analyses, outputs and specs);
- show a cell in the running Library Manager or open it in xschem/KLayout, so the person sees what it did.

The server calls the same Python functions as the CLI (`flows`, `simenv`, `calculator`, `project`,
`workspace`). It adds no new EDA logic: if a tool needs something the package lacks, the package gets it
first, with a test, and the CLI gets it too.

## Shape
- **Command:** `fossedalab mcp [-w WORKSPACE] [--allow-edit] [--allow-destructive]`. It is a new subcommand in `__main__.py`, and the
  code goes in the new package `app/fossedalab/mcp/`.
- **Transport:** stdio, launched through the container like every other command:
  ```bash
  claude mcp add fossedalab -- /opt/fosslab/bin/fossedalab-run fossedalab mcp -w ~/fossedalab
  ```
  Checked: `fossedalab-run` keeps stdin open (`podman run -i`, and `-t` only on a terminal; apptainer `exec`).
  There is one server per user and session, with the user's uid, so on ammon a student reaches only their own
  workspace.
- **No new dependency:** the `mcp` package is not in the image (checked: Python 3.12.3, no `mcp`). A tools-only
  MCP server is small: JSON-RPC 2.0 over newline-delimited stdio, with `initialize`, `notifications/initialized`,
  `ping`, `tools/list` and `tools/call`. About 150 lines, in `mcp/protocol.py`. That means no image rebuild, and
  nothing to install on ammon beyond the app files.
- **Clean stdout:** at start the server keeps the real stdout for JSON-RPC and points `sys.stdout` at stderr, so a
  stray `print` or the echo of a flow cannot corrupt the protocol. Child processes already log to files
  (`flows.run`).

```
MCP client ──stdio── fossedalab-run ── container ── python -m fossedalab mcp
                                                     ├─ mcp/protocol.py  JSON-RPC, tool registry
                                                     ├─ mcp/tools_*.py   thin wrappers over the package
                                                     ├─ mcp/jobs.py      long runs in a worker thread
                                                     └─ ipc.send()  ──▶  running Library Manager (optional)
```

## Tools (v1)
Names are `verb_noun`, arguments are `lib`, `cell`, `testbench` and so on, and results are JSON text. Charts that the
package already draws (`simenv.histogram`, `bar_chart`, `sweep_chart`, `wave_plot`) are returned as MCP image
content as well, so the assistant can see them.

**Read (always on)**
| Tool | Wraps | Returns |
|---|---|---|
| `workspace_info` | `Workspace`, `pdks` | path, PDK, libraries, the PDKs available |
| `list_cells` | `workspace` | the cells of a library with their views and DRC/LVS/PEX status |
| `get_hierarchy` | `hierarchy` | the tree under a schematic |
| `read_view` | file read | the text of a schematic, symbol or netlist (capped at 200 kB, inside the workspace only) |
| `get_setup` | `simenv.Setup` | variables, corners, MC, analyses, outputs with specs, the views config |
| `list_results` | run folders, `project.load_results` | earlier runs of a testbench or project: what, when, pass/fail |
| `get_result` | `RunSet`, `project.table` | the output table of one run, plus its charts |

**Run**
| Tool | Wraps | Sync? |
|---|---|---|
| `simulate` | `simenv.run_nominal` / `flows.simulate` | sync (with a 60 s limit, after which it becomes a job) |
| `run_corners`, `run_montecarlo`, `run_sweep` | `simenv.run_*` | job |
| `run_project` | `project.run` | job |
| `run_drc`, `run_lvs`, `run_pex` | `flows.*` | job |
| `evaluate_output` | `calculator.try_output` | sync; tries a formula on the latest results |
| `job_status`, `job_log`, `job_cancel` | `mcp/jobs.py` | state, progress lines, last N lines of the log |

Jobs: each one has an id, a folder `<workspace>/.fossedalab/jobs/<id>/` (log, `result.json`) and a `cancel` that
kills its process group. (Implemented with `cancel.py`: a token that `flows.run` and `simenv._run_job` check; the GUI never
sets one. Job tools wait up to `wait` seconds, default 20, and answer with the result if it is done by then.
Requests are handled one after another, so a `job_cancel` waits behind a call that is waiting.) Only **one heavy job at a time** per server: ammon has little RAM, and SKY130 MC takes
minutes. A second request gets "busy, job X running" back. It does not queue.

**Change (only with `--allow-edit`; reversible)**
| Tool | Wraps |
|---|---|
| `update_setup` (variables, outputs, corners, montecarlo, sweep, analyses, wave in one tool; implemented so) | `simenv.Setup` save |
| `new_library`, `new_cell`, `new_testbench`, `update_symbol` | the CLI's `new-lib`, `new-cell`, `testbench`, `symbol` |
| `install_example` | `examples` (the op-amp Kit for the workspace's PDK) |

Before each change it saves a copy of the file it touches in `.fossedalab/mcp-undo/`, and `undo_last` puts the last
one back. The testbench's `.control` block keeps the existing rule: only the changed commands are edited, and the
measurements stay.

**Other workspaces (4b, asked for on 2026-12-17)**
`list_workspaces` (read): this workspace, the person's courses' and the recently opened ones, with PDK and libraries.
`copy_library` (`--allow-edit`) copies libraries into another of the person's workspaces through `libimport.run`
(references follow a rename); `move_library` (`--allow-destructive`) copies, then removes them here. Cautions:
the target is a workspace inside the home, writable by the user, with the same PDK (another PDK: the GUI's import plus
*Replace devices*); names must be free there; libraries the copied ones use go along or the person says
`leave_missing`; a move takes only libraries whose folder is inside this workspace and refuses while other libraries
here use them. The target's record gets a session line (`from_workspace`) and the change. `undo_last` here undoes
both workspaces (the undo copies hold absolute paths).

**PDKs (4b)**
`detect_pdk` (read, always): `pdkdetect.detect` on a folder, what was found, what to check, the TOML it would save.
`test_pdk` (a run, always): the self-test as a job, in a temporary folder. `add_pdk` only with `--allow-edit
--allow-pdk`, and never for students (in a course the teacher chooses the PDK): it saves
`~/.config/fossedalab/pdks/<name>.toml` for this user only, after checking the TOML and that its root is the folder.
It never replaces a known PDK (by name or by folder), never writes to `/etc` (the answer gives the administrator's
command), never changes a workspace's PDK, and `undo_last` removes it. The teaching rule asks the assistant to say
what will be written where and wait for a yes before anything that writes outside the workspace.

**Destructive (only with `--allow-destructive`, which needs `--allow-edit` as well)**
`delete_cell`, `rename_cell` (implemented in step 4, both undoable), `move_library` (4b). `replace_devices`: not yet.

`install_example` never installs the exercise's solution (the teaching rule). With `supervisor` (refused for
students) it installs `fossedalab example opamp-supervisor`: the tutorial's walkthroughs done (chapters 8b, 10, 13). Setting the views per cell
(`set_views`) is not in `update_setup` yet.

**Record**
`add_note(text)`: the assistant writes into the record, in a sentence, what the person asked for. It has no other effect
(see "Record of the assistant's work").

**GUI (only when a Library Manager is listening; otherwise the tool says so)**
`reveal_cell` (the `reveal` message already exists), `refresh_manager` (`refresh` also exists) and `open_view`.
`open_view` is new in the IPC: it asks the manager to open xschem/KLayout on the person's display. The server itself
never starts a GUI program.

**Left out on purpose**
- Courses and students (`course.py`, the supervisor): they hold students' names.
- Drawing or editing schematics and layouts directly. The assistant can read them, and it can make a new cell from a
  template, but drawing stays with the person in xschem/KLayout. This can be looked at again later.
- `shots`: a maintainer job, run from the shell. (`pdk-detect` and `selftest` became `detect_pdk` / `test_pdk`, 4b.)

## Record of the assistant's work
Every user gets it, students or not. Students are told about it.

**What is written.** `<workspace>/.fossedalab/assistant/log.jsonl`, one JSON line per event, appended by the server,
never rewritten. Each session starts with a `session` line: time, client name and version (from `initialize`), and the
server's flags. Then there is one line per tool call: time, tool, arguments, outcome (ok/error and one line), job id,
and the files changed with their undo copies. Job ends get a line too, with pass/fail per output. `add_note` lines hold
the assistant's own words. The record has no conversation text (the server never sees it) and never leaves the machine.

**How the person is told.** Telling them does not depend on the assistant choosing to:
1. The `initialize` answer's `instructions` tell the assistant to say so to the person in its first reply, and to
   call `add_note` with each request it works on.
2. The first tool result of every session starts with the notice. MCP clients show tool results, so the person
   sees it even if the assistant does not repeat it. For a member of the student group (`config.STUDENT_GROUP`):
   *"FOSSEDAlab keeps a record of what this assistant does in your workspace (tools, runs, changed files). Your
   teacher can read it in the supervisor. It does not record your conversation."* For anybody else the last sentences are
   *"It is kept in .fossedalab/assistant/ in your workspace."*
3. `workspace_info` repeats it.
4. The Library Manager shows a line in its status bar when the workspace has a record. *Help > Assistant record*
   opens it, so students can see exactly what their teacher sees.
5. The tutorial page and the README say it.

**How the supervisor checks it.** The roster gets an **Assistant** column: the number of sessions and the
last use ("3 sessions, 2026-12-20"). Under the notes, a read-only **Assistant record** panel shows the selected student's
log grouped by session: what was asked (the notes), the runs and their results, and the files changed. It reads the file
through the group ACLs, as it does the rest of the workspace, and writes nothing there.

**What it can and cannot show.** The student owns the file and could edit or delete it. For each student the
supervisor stores the size and a hash of the part of the log it saw last (in its own `supervisor/notes/` folder).
If the log is later shorter or that part has changed, the column says **"record changed"**. It does not detect an
assistant used without this server (pasting netlists into a chat, for example). It is a record of work done through
FOSSEDAlab's server, not a detector, and the tutorial page says so in those words.

## A learning tool: the teaching rule
The server tells the assistant how to work with students, and every tool result helps it do so. It is meant to
teach, not to do the work for them.

**The rule** (in `initialize.instructions`, in `mcp/teaching.py`; every user gets it, students more strictly):
1. Before a run, say in a sentence what it does and what it should show. When it fits, ask the person to guess
   first (the PM, the slowest corner, the spread).
2. After a run, explain the numbers: what each output means, whether it meets its spec, and why, linked to the
   circuit (gm, the poles, the mirror, the device sizes). Point out anything surprising, rather than only listing values.
3. Show where the same thing is in FOSSEDAlab (the menu, tab or button), so the person can do it alone next time.
   Every tool result carries this as `learn.gui`.
4. Point to the tutorial chapter on the topic. Every tool result carries `learn.chapter` and `learn.url`
   (`config.TUTORIAL_URL?fl=<slug>&fl_pdk=<pdk>`).
5. For an exercise (`11-exercise`, the characterisation steps, or anything the person calls homework or an
   assignment), guide with questions and hints, one step at a time. Do not hand over the finished sizes, schematic or
   answer. If the person insists, explain the method and let them do the final step.
6. If someone only wants something done, do it, and still add the short why (one or two sentences).
7. At the start, say that a record is kept (see "Record of the assistant's work").

The defaults support this too. Changing the design needs `--allow-edit`, so by default students make the changes
themselves, in xschem and the Simulation Environment, and the assistant runs, reads and explains.

## Exam flag: turning the server off for a course
- A course gets the keyword `assistant on|off`. It is `on` by default and written to the file only when `off`, the
  same way as `pdk`, so older servers still read the files.
- **Where:** Supervisor > Courses has the checkbox *"Allow the AI assistant (MCP server)"*. From the shell,
  `sudo fossedalab-course apply` with `assistant off` in the file. Turn it off before an exam and back on afterwards.
- **How the server knows:** students cannot read the course files (they hold names), so `fossedalab-course` writes the
  flag to the public `courses/index` (`... pdk=<pdk> assistant=off <title>`). At start, `fossedalab mcp` looks at the
  user's courses (`FOSSEDALAB_COURSES`, and the groups `fl-<id>` from `os.getgroups()`, so clearing the variable does
  not get round it). If any of their active courses has `assistant=off`, it answers `initialize` normally and then makes every tool
  call return *"The AI assistant is turned off for course <id> (<title>) by your teacher."* That way the client shows the
  message instead of a broken server.
- **Limits:** this stops FOSSEDAlab's server, not a student pasting text into a chat window. For an exam, it goes
  with the usual exam rules (and the record shows any use before the flag was set).

## Safety
- Every path an argument gives is resolved and must be inside the workspace (or the PDK, for read-only access).
- Names are checked with `workspace.check_name` / `project.check_name`.
- `read_view` and `job_log` have size limits, so a big netlist or log cannot fill the client's context.
- With the GUI open at the same time: after each change the server sends `refresh`, and the Simulation Environment
  window reloads the setup when it gets focus, as the views already do. If the window has unsaved edits, it asks
  before reloading. That is the one GUI change this needs.

## Steps
1. `mcp/protocol.py`, the `mcp` subcommand, the read tools, the record (log, notice, `add_note`), the teaching rule
   and `learn` hints, and the exam flag (course keyword, index, the Courses checkbox, the check at start). Test:
   `tests/test_mcp.py` starts the server over stdio on a throw-away workspace and checks the protocol, the
   read tools, the record and the exam flag.
2. `simulate`, `evaluate_output`, `get_result`. Test: the IHP op-amp example, A0 57.6 dB and UGF 16.17 MHz.
3. `mcp/jobs.py`, then corners, MC, sweep, project, DRC/LVS/PEX, with charts as images. Test: corners on
   `model_2pole`, and the cancelling of a running MC.
4. The change tools with undo. Test: change a variable, run, undo, and check the file is the same byte for byte.
5. The record in the supervisor: the Assistant column, the Assistant record panel, the "record changed" check, and
   *Help > Assistant record* plus the status bar line in the Library Manager. Test: a fake roster with
   two students, one log cut short (check "record changed"). No real names in the tests or in the screenshots.
   Implemented: `record.summary/column/format_text/check_seen`, `gui/assistant_record.py` (shared by the roster's
   *Assistant record* tab and *Help > Assistant record*), the seen state in `supervisor/notes/<user>.assistant.json`.
   A change stays flagged with its date (later use does not clear it). `tests/test_assistant_gui.py` (30 checks):
   a record cut short, one edited in place, one deleted.
6. GUI tools, the `open_view` IPC message, and the reload in the Simulation Environment.
   Implemented: `mcp/tools_gui.py` with `reveal_cell`, `open_view`, `open_simenv` (added: the Simulation
   Environment on a setup and a tab; an open one comes to the front) and `refresh_manager`, offered by default
   (they change no file). `ipc.ask` reads the manager's answer (the workspace it shows); the tools act only
   through a manager showing their workspace and say what it shows otherwise; a message with `ws` is ignored by a
   manager on another workspace (messages without it, from xschem's and KLayout's menus, work as before).
   `FOSSEDALAB_IPC_DIR` moves the sockets (tests). The Simulation Environment remembers the setup file it loaded
   or saved: on focus, and before every save (a run saves first), a newer file is loaded again, after asking
   if the window has unsaved edits ("No" keeps them, asked once per outside change). `tests/test_gui_tools.py`
   (22 checks, a real manager in Xvfb, programs recorded instead of started).
7. Docs: a README section ("Use FOSSEDAlab from an AI assistant") and the tutorial page
   `content/15-assistant.html`. The page covers setting it up (`claude mcp add ...`), what the assistant can do
   by default and with `--allow-edit`, the record and who sees it, and an example: ask the assistant to run the
   op-amp's corners and explain the PM spread. Its numbers come from a real run and go in `values/<pdk>.json`. Its
   pictures are a terminal transcript and the supervisor's panel with made-up students. Bump the plugin version.
   Done: chapter "assistant" (`15-assistant.html`, after the PDKs), plugin 0.7.0. `examples/assistant_shots.py`
   drives a real `fossedalab mcp` over stdio (add_note, run_corners of tb_opamp_ac) and draws the session as a
   terminal (the request's wording is the only made-up part), grabs Help > Assistant record and the roster with
   made-up students (ann: that record; bob: cut short, "record changed"; eve: none); its numbers are the
   `asst_*` values. `fossedalab shots` runs it at the end; on its own:
   `python3 -m fossedalab.examples.assistant_shots WORK IMG`. The record now writes yields as percentages.
8. ammon: copy the files (same procedure as for other updates, after the user's OK), and try it as a student and
   as the teacher.

## Decided (2026-12-17)
- For anybody. Read+run by default; `--allow-edit` for changes; `--allow-destructive` on top.
- The record is always on, the students are told, and the supervisor can check it.
- Tutorial page `15-assistant.html` and a README section.

- An exam flag per course (`assistant off`), in step 1.
- A teaching rule: the assistant explains, points to the GUI and the tutorial, and guides exercises rather than
  solving them.
