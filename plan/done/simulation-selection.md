# Change-based selection of simulations

> **Status:** planned 2026-12-05, in work on branch `topic/simulation-selection` (worktree
> `opp_repl-simulation-selection`) · **Owner:** opp_repl · **Builds on:**
> `plan/pending/test-selection.md` (the test map and the rules) · **Documents:** `doc/test_map.md`

`opp_run_simulations --changes <change>` runs only the simulations whose results the change can
change. It uses the test map of the change-based test selection. The other simulations keep the
result files that they have.

## 1. The problem

`opp_run_simulations` accepts `--changes`, `--test-map` and `--ignore-environment`, because the
parser of all run commands has them (`main.py`, `parse_run_tasks_arguments`). But `run_tasks_main`
(`main.py:104-117`) removes these options when the main function has no `changes` parameter, and
logs "The test selection does not hold the simulations yet, so all of them run". `run_simulations`
(`simulation/task.py:876`) has no such parameter.

A user who changes the code and wants new result files must now run all simulations, or select
them by hand.

## 2. What exists

- `select_tests()` (`test/test_map/select.py:1812`) already finds the runs of the map that a change
  can change: `run_reasons` (line 1899) holds the reasons of each run index. Then it gives these
  reasons to the tests that use each run (`tests.json`). It does not give the result for each run.
- The key of a map run is `kind:ini path:config:#run number:sim time limit`
  (`get_test_map_run_key`, `test/test_map/record.py:42-50`).
- The test commands call `apply_test_map_options()` (`select.py:2153`), which selects the tasks and
  sets the split weights from the map.
- `run_tasks_main` reads the signature of the main function. A `run_simulations` with a `changes`
  parameter gets the options with no change in `main.py`.

## 3. The correctness rule for a simulation

The rule of the test selection (section 4 of `test-selection.md`) applies to a run: if diff(A,B) and
diff(A,C) touch no input of the map run R, then R gives the same result at B and at C. A map run R
can stand for a simulation S only if S has the same key as R and the same arguments that change
which code runs. Section 7 of `test-selection.md` explains why the stop point must be the same:
`finish()` runs at the stop point.

| Kind of map run | Sim time limit | Arguments | Can stand for S |
| --- | --- | --- | --- |
| chart | `simulation_config.sim_time_limit` (`chart.py:207`) | none added (`chart.py:319`) | yes |
| statistical | `simulation_config.sim_time_limit` (`statistical.py:265`) | eventlog off, param recording off, precision 17, file names (`statistical.py:28-35`); omnetpp code only | yes, except for an ini that turns on the eventlog |
| fingerprint | the stored value | `--**.statistic-recording=false` and no result files (`fingerprint/task.py:181`) | no: the INET result filters and the code behind `mayHaveListeners()` do not run |
| smoke, sanitizer | the calibrated value of D2c | no result files (`smoke.py:33`, `sanitizer.py:12`) | no: the result recorders do not run |

An ini that sets `record-eventlog = true` is the one difference of a statistical run that has an
effect on INET code: the eventlog calls `str()` of INET objects.

## 4. Design

### 4.1 The selection of single runs (`select.py`)

- `select_tests()` keeps, in `TestSelection`, the reasons of each run index (`run_reasons`) and the
  reasons that select all runs: the reasons of `side.everything`, the environment
  (`get_environment_differences`), and the runs that did not end normally
  (`test_map.get_abnormal_runs()`, which already goes into `run_reasons`).
- A new method `TestSelection.get_run_reasons(run_key)` returns the reasons of the run with this
  key, all reasons for a key that the map does not hold, or an empty list.
- These rules do not apply to a simulation, because they are about the test harness: E1 to E6
  (expected results and baselines), H2, H3 and H4 (project Python, chart code, compiled test
  files), H6 (CI files) and the probes. The `add_kind` and `add_test` reasons are not in
  `run_reasons`, so the run-level result leaves them out with no extra code.

### 4.2 From a simulation task to a map run

`select_simulation_tasks(multiple_simulation_tasks, test_selection, kinds=("chart", "statistical"))`:

- The key of a task is `get_test_map_run_key(kind, task)` for each kind of `kinds`, in order. The
  limit is the `-t` value of the task, else `simulation_config.sim_time_limit`. The first key that
  the map holds decides.
- A `-t` that differs from the ini value, or a run number that the map holds as an iteration filter,
  gives a key that the map does not hold. Such a task is selected with no special code.

### 4.3 Tasks that are always selected

- A task with a CPU time limit of the command line (`-T`): its stop point is not deterministic.
  A `cpu-time-limit` in the ini does not select the task (decision D5).
- A task with a user interface other than Cmdenv (`-u Qtenv`).
- A task that starts in a debugger (`debug`, `break_at_event_number`, `break_at_matching_event`).
- A task with `record_eventlog` or `record_pcap`: the eventlog calls `str()` of the model objects,
  and the PCAP recorder and the computed checksums run code that the runs of the map do not run.
- A task with extra ini entries (`inifile_entries`).
- A task whose config turns on the eventlog, if the map has only a statistical run for it. The
  statistical tests turn off the eventlog, the chart tests do not. The config discovery
  (`simulation/project.py`) reads `record-eventlog` with the inheritance of the sections, as it
  reads `sim-time-limit`. Any value other than `false` turns it on, also an iteration variable.
- A call from Python with `append_args` or `prepend_args`: all tasks. The command line has no
  option for them.

### 4.4 The run command

- `run_simulations(changes=None, test_map=None, ignore_environment=False, **kwargs)` gets the tasks,
  calls `get_test_selection_for_run()` with the kinds of 4.2, filters the tasks with
  `select_simulation_tasks()`, and sets the split weights from the map (`set_split_weights`).
- The log gives "Selected N of M simulations for the changes ..." at INFO, as `select_test_tasks()`
  does. The reasons of each selected simulation go to DEBUG (`-l DEBUG`): a selection of all
  simulations gives thousands of lines.
- `--sample` is not for simulations: `run_tasks_main` removes it already.

### 4.5 The map

The CI maps hold one kind each (`test-map-statistical`, `test-map-chart`). A selection reads one map.
With the statistical map, the chart keys are not in it, and the reverse. A local map can hold both
kinds: `opp_update_test_map --kind statistical --kind chart`. The weekly map of
`inet-framework/coverage` holds all kinds, but it is usually too old.

## 5. Limits

- A skip means "the same result as at the base of `--changes`". The base must be the commit of the
  result files that the user has. opp_repl cannot check that the files on disk come from that commit.
- A simulation that no chart or statistical run covers always runs.
- The coarse rules of the test selection apply also here, for example R6 for a new `#include`
  outside the function bodies.
- The config discovery does not read the files that an ini file includes. A `record-eventlog` in
  such a file is not seen; with a statistical map, such a simulation can be skipped wrongly.

## 6. Steps

- [x] **0. An INET tree that builds.** The tests of step 4 need config discovery, and config
  discovery builds INET. On 2026-12-05 inet-master had a mix of generated message files: 212 `_m.h`
  files of omnetpp 6.4 and 33 of omnetpp-6.x (6.5), so it did not build with either omnetpp. Use a
  new worktree, or `make MODE=release clean` in inet-master with omnetpp-6.x.
  Done: a detached INET worktree `inet-simulation-selection` at the map commit 50d7d3655e, built
  in release mode with omnetpp-6.x (0 errors). inet-master stays as it was.
- [x] **1. The run-level result.** `TestSelection` keeps the run reasons; add
  `get_run_reasons(run_key)`. Self test in `test/self/test_selection.py`: a change of a function
  selects the runs that ran it, a key that the map does not hold is selected, an E2 reason does not
  select a run.
  Done: `TestSelection.run_reasons`, `run_everything` and `get_run_reasons()`. Facts found:
  - The lookup uses the `key` field of each run (`TestMap.run_key_index`), not the SHA-1 of the
    key: the run ids of the self-test maps are `r1`, `r2` and `r3`.
  - Of the rules that select all runs (`add_all`), only H6 (a file that the CI jobs run) is a
    rule of the harness (`HARNESS_RULES`). R5, R6, R7, R11 and N4 also select all runs.
  - The self tests use E1 (a store entry) for the harness case, because E2 needs a baseline
    repository.
- [x] **2. `select_simulation_tasks()`.** The key of 4.2 and the cases of 4.3, with `record-eventlog`
  in the config discovery. Self tests for each case of 4.3 and for the `-t` mismatch.
  Done: `get_simulation_reasons()` and `select_simulation_tasks()` in `select.py`,
  `SimulationConfig.record_eventlog`, and the `sim_time_limit` argument of
  `get_test_map_run_key()`. Facts found:
  - A task without `-t` has no limit of its own (`get_sim_time_limit()` gives None), but the key of
    its map run holds the limit of the ini. The key of the task therefore takes the limit of the
    config if the task has none.
  - The split weights go on all tasks before the filter; `split_total_weight` is their sum. The
    selected weight and the total then give the number of used splits, as for the tests.
  - The ini parser of the config discovery does not follow `include` lines. A `record-eventlog` in
    an included file is not seen (section 5).
  - A reason that always selects a simulation has the rule `4.3`, as the reasons of the test
    selection that always select (section 4.3 of `test-selection.md`).
- [x] **3. `run_simulations`.** The parameters of 4.4. Check from the command line in INET with the
  statistical map of CI:
  `opp_run_simulations --changes worktree --test-map coverage/test-map/map --ignore-environment`,
  with the change of `UdpSink::processPacket` that selected 155 of 944 statistical tests.
  Done: `run_simulations(changes, test_map, ignore_environment, **kwargs)`; `run_tasks_main` now
  keeps the three options for `opp_run_simulations`. The check in the INET worktree at the map
  commit 50d7d3655e, with the statistical map of that commit (944 runs):
  - Without a change: "Selected 17771 of 18695 simulations". The 924 skipped simulations are the
    ones with a statistical run.
  - With `numReceived += 1` in `UdpSink::processPacket`: 17926 of 18695, that is 155 more, the
    same 155 runs as `opp_select_tests`.
  - A real run of `--filter examples/inet/tunnel` ran `UDPApp` (R2 at `UdpSink.cc` line 152 in the
    DEBUG log) and skipped `TcpApp`. With `-T 100s`, both ran.
  - `--test-map` without `--changes` does nothing for simulations; the help of the option says
    "for --changes". The test commands use such a map for the split weights only.
- [x] **4. Measure in INET.** The number of simulation tasks, and the number that a chart or a
  statistical run covers. Write the numbers into this plan.
  Done, at 50d7d3655e with the CI maps of that commit, release mode, the default features:

  | Map | Runs | Simulations with a run | Part of 18695 |
  |---|---|---|---|
  | statistical | 944 | 924 | 4.9 % |
  | chart | 4751 | 4751 | 25.4 % |
  | both (no tool for it, D2) | | 5568 | 29.8 % |

  | Folder | Simulations | With a run of either map |
  |---|---|---|
  | `examples/wireless` | 10898 | 0.8 % |
  | `showcases/wireless` | 4616 | 100 % |
  | `examples/ethernet` | 1638 | 2.0 % |
  | `examples/inet` | 319 | 35.7 % |
  | all others | 1224 | 58.3 % |

  Facts found:
  - The parameter studies of `examples/wireless` and `examples/ethernet` hold most simulations,
    and the tests run few of their runs. Such simulations always run.
  - The 20 statistical runs without a simulation are in the folders of the features that are off
    here: `showcases/visualizer/osg`, `examples/voipstream` and `tests/validation/tsn`. All keys of
    the other runs agree with the keys of the simulations.
  - The chart map covers 5 times more simulations than the statistical map. Of the 924
    simulations of the statistical map, 107 are also in the chart map. A second map adds 817
    simulations (4.4 %); decision D2 stays.
- [x] **5. Documents.** A section in `doc/test_map.md`. The colleague message and the Claude doc
  "Test map commands of opp_repl" say that `opp_run_simulations` does not use the selection yet;
  change them.
  Done in `doc/test_map.md`: the section "Run simulations", and `opp_run_simulations` at the
  option `--test-map`. The comments of `select.py` name that section, not this plan. Open: the
  Claude doc and the colleague message change after the push of this branch. The colleagues
  install opp_repl from GitHub, and the function is not there before the push.
  Done after the push of 01655d5 to `main` on 2026-12-05: the Claude doc names `01655d5` as the
  oldest commit and has the commands of `opp_run_simulations --changes`; the new colleague message
  went to the user.
- [x] **6. Optional: `opp_select_tests --kind simulation`.** It lists the selected simulations
  without a run.
  Dropped: `opp_run_simulations --changes ... --dry-run -l DEBUG` gives the same list with the
  reasons. Both need the config discovery, which builds the project, so the new kind saves
  nothing.

## 7. Decisions

- **D1 (proposed).** Only chart and statistical runs stand for a simulation (section 3).
- **D2 (proposed).** One map for each selection, as for the tests. A second `--test-map` comes only
  if the measurement of step 4 shows that one kind covers too few simulations. Step 4: the chart
  map alone covers 25.4 %, both maps 29.8 %. The documentation names the chart map for
  `opp_run_simulations`.
- **D3 (proposed).** `-u Qtenv` with `--changes` selects all tasks and gives a warning.
- **D4 (proposed).** No check of the result files on disk (section 5). The documentation tells the
  user to give the commit of the result files as the base.
- **D5 (proposed).** Only `-T` of the command line selects a simulation. A `cpu-time-limit` of the
  ini is in the map run too: if the limit stopped that run, its `normal_end` is false and the run
  is already selected; if the run ended before the limit, the same simulation ends at the same
  point.
