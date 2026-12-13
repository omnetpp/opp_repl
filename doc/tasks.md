# Tasks

A **task** is the central unit of work in opp_repl.  Every operation —
running a simulation, checking a fingerprint, compiling a source file,
comparing two runs — is modelled as a task object that captures all
necessary parameters so that it can be executed, re-run, or dispatched to
a cluster without any extra context.

## Base classes

The task framework lives in `opp_repl.common.task` and provides two
foundational pairs:

- **`Task`** / **`TaskResult`** — a single self-contained operation and
  its outcome.  `Task.run()` handles timing, progress reporting,
  exception handling, and keyboard interrupt support; subclasses only
  override `run_protected()` to do the actual work.
- **`MultipleTasks`** / **`MultipleTaskResults`** — a collection of tasks
  that can be executed sequentially or concurrently (via threads,
  processes, or a Dask cluster).  The aggregate result summarises counts
  per result code and determines the overall worst-case outcome.

Every task produces a result with a **result code** (e.g. `DONE`, `ERROR`,
`CANCEL`) and an **expected result** (usually `DONE`).  When the two
differ, the result is flagged as **unexpected**.

All task and result objects support `recreate()` (create a modified copy)
and `rerun()` (re-execute with the same or modified parameters).

## Task classification

The base classes are specialised into several families:

### Simulation tasks

| Class | Purpose |
|---|---|
| `SimulationTask` | Run a single simulation (subprocess, in-process, or IDE debugger) |
| `MultipleSimulationTasks` | Run many simulation tasks, with optional build step |

These are the most common tasks.  A `SimulationTask` carries a
`SimulationConfig`, run number, build mode, time limits, and output path
overrides.  Result codes: `DONE`, `SKIP`, `CANCEL`, `ERROR`.

### Test tasks

Test tasks wrap a simulation run and add a verification step.  Their
result codes include `PASS` and `FAIL` in addition to the standard set.

| Class | Purpose |
|---|---|
| `TestTask` / `MultipleTestTasks` | Abstract base for all tests |
| `SimulationTestTask` / `MultipleSimulationTestTasks` | Test that wraps a `SimulationTask` |
| `FingerprintTestTask` / `FingerprintTestGroupTask` | Check simulation fingerprints against stored baselines |
| `SpeedTestTask` | Check that instruction count stays within tolerance of a baseline |
| `StatisticalTestTask` | Compare scalar results against stored baselines |
| `ChartTestTask` / `MultipleChartTestTasks` | Compare chart images against stored baselines |
| `SmokeTestTask` | Simple smoke test — verify the simulation starts and finishes |

### Update tasks

Update tasks re-run simulations and update the stored baselines when
results change.  Their result codes are `KEEP` (baseline unchanged),
`INSERT`, `UPDATE`, `SKIP`, `CANCEL`, `ERROR`.

| Class | Purpose |
|---|---|
| `UpdateTask` / `MultipleUpdateTasks` | Abstract base for all updates |
| `SimulationUpdateTask` / `MultipleSimulationUpdateTasks` | Update that wraps a `SimulationTask` |
| `FingerprintUpdateTask` | Update the fingerprint store |
| `SpeedUpdateTask` / `MultipleSpeedUpdateTasks` | Update the speed measurement store |
| `StatisticalResultsUpdateTask` | Update stored scalar baselines |
| `ChartUpdateTask` / `MultipleChartUpdateTasks` | Update stored chart images |

### Build tasks

Build tasks compile source files.  They include an `is_up_to_date()` check
that skips compilation when outputs are newer than inputs.

| Class | Purpose |
|---|---|
| `BuildTask` | Abstract base for compilation steps |
| `MsgCompileTask` | Compile a `.msg` file |
| `CppCompileTask` | Compile a `.cc` file |
| `LinkTask` | Link object files into an executable or shared library |
| `CopyBinaryTask` | Copy built binaries to the project's bin/library folder |
| `BuildSimulationProjectTask` | Orchestrate a full project build (MSG → C++ → link → copy) |

### Comparison tasks

Comparison tasks run the same simulation config against two project
variants and analyse the differences.

| Class | Purpose |
|---|---|
| `CompareSimulationsTask` | Compare any combination of stdout, fingerprint, statistics, eventlog, chart images, and module images |
| `MultipleCompareSimulationsTaskResults` | Aggregate comparison results; codes include `IDENTICAL`, `DIVERGENT`, `DIFFERENT` |

## Simulation tasks in detail

### From configs to tasks

Every `SimulationConfig` discovered in a project may expand into one or more
tasks (one per run number).  The function `get_simulation_tasks()` performs
this expansion and returns a `MultipleSimulationTasks` object ready to be
run:

```python
mt = get_simulation_tasks(config_filter="PureAloha", sim_time_limit="1s")
mt.run()
```

A shorthand combines both steps:

```python
run_simulations(config_filter="PureAloha", sim_time_limit="1s")
```

If you need exactly one task — for example to inspect it or debug it — use
`get_simulation_task()`, which raises an error when the filters don't match
exactly one run.

All the config-level filters described in [concepts.md](concepts.md#filtering)
(`working_directory_filter`, `config_filter`, etc.) are accepted here, plus
`run_number`, `run_number_filter` and `exclude_run_number_filter` to narrow
down specific run numbers.

### What a task knows

A `SimulationTask` carries the simulation config it belongs to, the run
number, the build mode, and a set of optional overrides:

- **Time limits** — `sim_time_limit` and `cpu_time_limit` override whatever
  the INI file says.  Both accept a plain string (`"10s"`) or a callable
  `(config, run_number) → string` for per-run limits.
- **Result files** — by default output goes to the `results/` folder with
  names derived from the config and run number.  The paths for stdout,
  eventlog, scalar, and vector files can each be overridden individually.
- **Recording options** — `record_eventlog` and `record_pcap` toggle
  eventlog and PCAP recording.
- **User interface** — `"Cmdenv"` (default) or `"Qtenv"`.
- **Extra INI entries** — `inifile_entries` is a list of additional entries
  passed on the command line as `--<entry>`.

### Bounded and unbounded tasks

A simulation task is **bounded** when something will eventually stop it —
a finite `sim-time-limit`, `cpu-time-limit`, or `real-time-limit` in the
INI file, or an explicit `# bounded = true` marker.  Otherwise it is
**unbounded** and may run forever.  The marker is inherited as the options
are (from a config that the config extends, or from `[General]`), and
`# bounded = false` makes a config with a time limit unbounded.  Its value
is `true` or `false`, in lower case; another value is an error that names
the file and the line.

By default `SimulationTask.run()` and `MultipleSimulationTasks.run()`
**skip** unbounded tasks (the result is `SKIP` with a "task is unbounded"
reason).  This avoids accidentally running infinite simulations from a
collection-level command.  Pass `run_unbounded=True` to override:

```python
# Run every matching task, including unbounded ones
run_simulations(config_filter="Endless", run_unbounded=True)
```

There is also a collection-time gate.  `get_simulation_tasks()` accepts a
`bounded_filter` parameter:

- `bounded_filter=None` (default) — return all tasks regardless of boundedness
- `bounded_filter=True` — keep only bounded tasks
- `bounded_filter=False` — keep only unbounded tasks

The two settings complement each other: `bounded_filter` shapes the task
list at collection time; `run_unbounded` is a run-time safety net for
tasks that slipped through.

### Progress display

Each task's progress line is rendered as **`<thing> <verb>`** rather than
`<verb> <thing>` — e.g. `opp_run build`, `common clean`, `inet link`.
This keeps the same set of components visually aligned when a single
build run goes through several verbs in sequence.  Groups of concurrent
tasks are rendered as `<verb> <name> (N concurrent)`.

### Build modes

The `mode` parameter selects which build of the simulation binary to use
(`release`, `debug`, `sanitize`, `coverage`, `profile`). See the
[Building](building.md) guide for the full table, the per-wrapper defaults,
and how `mode` relates to the orthogonal `build` (on/off) and `build_engine`
(makefile vs task) parameters.

### Simulation runners

When a task is run, the actual execution is delegated to a **runner**.  The
runner is chosen automatically but can be overridden with the
`simulation_runner` parameter:

- **`subprocess`** (default) — launches the simulation as a child process.
- **`opp_env`** — routes through `opp_env run`; selected automatically when
  the project has an `opp_env_workspace`.
- **`inprocess`** — runs inside the Python process via CFFI.
- **`ide`** — attaches the IDE debugger; selected automatically when
  `debug=True`.

Setting `debug=True` (or passing `break_at_event_number` /
`break_at_matching_event`) when calling `get_simulation_tasks()` (or
any wrapper that delegates to it, e.g. `run_simulations()` and the
`run_*_tests()` family) switches the mode to `debug` and the runner
to `ide` automatically.  `SimulationTask.__init__` itself does not
infer the mode — only the higher-level entry points do.

### Running multiple tasks

`MultipleSimulationTasks` wraps a list of tasks and manages their execution.
By default tasks run **concurrently** using all CPU cores, but this can be
controlled:

- `concurrent=False` — sequential execution.
- `set_num_jobs(N)` (the `-j N` or `--jobs N` option of every `opp_run_*`,
  `opp_update_*`, `opp_build_*` and `opp_clean_*` command) — run at most `N`
  tasks of a list at the same time, instead of one for each CPU.  The same
  number is the `-j` of `make` in a build.  `set_num_jobs(None)` gives the
  number of CPUs again.
- `scheduler` — `"thread"` (default), `"process"` (multiprocessing), or
  `"cluster"` (Dask distributed).
- `randomize=True` — shuffles execution order.
- `build=True` — builds the project before the first task (enabled by
  default).
- `split_count` and `split_index` (arguments of `run()`, and
  `--split-count` and `--split-index` of every `opp_run_*` command) — run
  only one slice of the tasks.  The slice holds every `split_count`-th
  task from `split_index`, so the slow tasks spread over the slices.  A CI
  matrix uses this to divide a long test over several machines.  Only the
  outermost task list is split: a nested list, such as the ingredients of
  one fingerprint simulation, runs completely.

Pressing **Ctrl-C** during execution cancels the remaining tasks; results
collected so far are still available in the returned object.

### Re-running and recreating

Both individual tasks and multiple-task objects support `rerun()` and
`recreate()`.  Calling `rerun()` without arguments repeats the previous run
with the same settings; passing keyword arguments creates a modified copy
first:

```python
task.rerun()                          # identical re-run
task.rerun(mode="debug")              # re-run in debug mode (creates a new task)
mt.rerun(concurrent=False)            # re-run all tasks sequentially
```

### Hashing and caching

Each task computes a SHA-256 hash over the project state, config, run
number, mode, and time limit.  This hash can be used by higher-level tools
to detect when a re-run is necessary because something has changed.

### Housekeeping

- `clean_simulation_results()` removes `.sca`, `.vec`, `.vci`, `.elog`,
  `.log`, `.rt` files from the result folders of all matching configs.
- Individual tasks also expose `clear_result_folder()` and
  `remove_result_folder()` for finer-grained cleanup.

## Test tasks in detail

A test task wraps a simulation run and adds a verification step.  The
general pattern is: run the simulation, then call
`check_simulation_task_result()` to compare the output against a stored
baseline.  Result codes include `PASS` and `FAIL` in addition to the
standard `SKIP`, `CANCEL`, `ERROR`.

Each test type has a corresponding `run_*()` entry point and a
`get_*_tasks()` function that returns tasks without running them:

### Fingerprint tests

Fingerprint tests verify that the simulation's execution trajectory has not
changed.  The expected fingerprint (a short hash over selected simulation
state, e.g. `"a82f-d3c1/tplx"`) is looked up from the project's fingerprint
store (`fingerprint_store` parameter, default `fingerprint.json`; one or
more JSON or YAML files).

```python
run_fingerprint_tests(sim_time_limit="1s")
run_fingerprint_tests(config_filter="Aloha", ingredients_list=["tplx", "~tNl"])
```

The `ingredients` string controls what state is included in the fingerprint
(e.g. `"tplx"` = topology + packets + links + transmission, `"~tNl"` = NED
types + links using INET's extended calculator).

A `FingerprintTestTask` carries `ingredients`, the expected `fingerprint`
from the store, and the `sim_time_limit` at which it was recorded.

### Speed tests

Speed tests check that the CPU instruction count stays within a tolerance
(default 10%) of a stored baseline from the speed store (`speed.json`).
Simulations are run in `profile` mode.

```python
run_speed_tests(sim_time_limit="1s")
```

Each `SpeedTestTaskResult` stores the measured instruction count so you
can re-evaluate with a different tolerance without re-running:

```python
r = run_speed_tests(sim_time_limit="1s")
tr2 = r.results[0].recheck(max_relative_error=0.15)  # allow 15%
```

### Statistical tests

Statistical tests compare scalar results against stored baseline `.sca`
files (under `statistics_folder`).  Any difference in the scalar output
triggers a `FAIL`.

```python
run_statistical_tests(sim_time_limit="1s")
```

The result is a `MultipleStatisticalTestTaskResults` whose individual
entries are `StatisticalTestTaskResult` objects.  Each stores the raw
DataFrames (`stored_df`, `current_df`) and a `comparison`
(`ScalarComparisonResult`) so you can re-filter results post-run without
re-running simulations:

```python
r = run_statistical_tests(sim_time_limit="1s")
r2 = r.recheck(exclude_name_filter="jitter")   # bulk re-filter (returns new)
tr2 = r.results[0].recheck(name_filter="throughput")  # single result (returns new)
```

See [Statistical tests](statistical_tests.md#re-filtering-results-after-a-run)
for full details.

### Smoke tests

Smoke tests simply verify that a simulation starts and finishes without
error within a short CPU time limit.

```python
run_smoke_tests(cpu_time_limit="10s")
```

### Chart tests

Chart tests compare generated chart images pixel-by-pixel against stored
baseline images (under `media_folder`).

```python
run_chart_tests()
```

Each `ChartTestTaskResult` stores the RMSE metric so you can re-evaluate
with a different threshold without re-rendering the chart:

```python
r = run_chart_tests()
tr2 = r.results[0].recheck(metric_threshold=0.01)  # tolerate small diffs
```

### Opp tests

Opp tests run the `.test` files of a folder with the `opp_test` command.
The unit, module, queueing and protocol tests of a project are the opp
tests of the folder that the project gives for that kind.

```python
run_opp_tests("tests/module")
run_protocol_tests(working_directory_filter="tests/protocol/tcp")
```

`opp_test` extracts each test into `work/<test>/`, and opp_repl builds and
runs the test there.  This folder holds the object files, the binary and
the complete output of the test.  The output of one test can be some
hundred megabytes of event log.  The `keep_output` argument of the run
tells which tests keep their folder after the run:

| Value | The folder of a test stays |
|---|---|
| `"unexpected"` (default) | only when the result is not the expected result |
| `"all"` | always |
| `"none"` | never |

```python
run_module_tests(filter="Rstp")                     # keeps the folder of each unexpected result
run_module_tests(filter="Rstp", keep_output="all")  # also keeps test.out of the tests that pass
```

On the command line the option is `--keep-output`.  A debug run always
keeps the folder.  A work folder that is empty after the run goes too.

## Update tasks in detail

Update tasks re-run simulations and refresh the stored baselines.  The
workflow is:

1. Run the simulation.
2. Compare the output to the current baseline.
3. Produce a result code: `KEEP` (unchanged), `INSERT` (new entry),
   `UPDATE` (changed entry), or `ERROR`/`SKIP`/`CANCEL`.
4. Write the new baseline to the store.

Each test type has a matching update entry point:

| Entry point | Store file |
|---|---|
| `update_fingerprint_test_results()` | `fingerprint.json` |
| `update_speed_test_results()` | `speed.json` |
| `update_statistical_test_results()` | `statistics_folder/*.sca` |
| `update_chart_test_results()` | `media_folder/` images |

```python
# Update fingerprint baselines for all matching configs
update_fingerprint_test_results(sim_time_limit="1s")

# Update speed baselines
update_speed_test_results(sim_time_limit="1s")

# Update stored scalar results
update_statistical_test_results()
```

The update result carries the underlying `SimulationTaskResult` so you can
inspect both the update verdict and the raw simulation output.  After
running, the store file is written to disk automatically.
