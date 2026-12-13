# Comparing Simulations

Compare simulation results between two projects, between two git commits,
or across a sequence of commits.  The comparison can check up to five
aspects of each simulation run:

- **stdout trajectory** (default on) — line-by-line diff of stdout
- **fingerprint trajectory** (default on) — cumulative event-by-event hash,
  and the hash at the end of the run, after `finish()`
- **scalar statistics** (default on) — `.sca` results compared by name
- **eventlog** (default off) — line-by-line diff of `.elog` files
- **chart images** (default off) — pixel diff of every `.anf` chart on both sides
- **module images** (default off) — pixel diff of compound module screenshots

The three default-on axes are inexpensive and run on every comparison.
The eventlog, chart, and module-image axes are heavier and must be
enabled explicitly (or via the dedicated shorthand functions described
below).

## Python API

### Running a comparison

```python
# Compare two projects
results = compare_simulations(
    simulation_project_1=inet_project,
    simulation_project_2=inet_baseline_project,
    working_directory_filter="examples/ethernet",
    config_filter="General",
    run_number=0)

# Compare two git commits of the same project
results = compare_simulations_between_commits(
    inet_project, "HEAD~1", "HEAD",
    config_filter="General",
    run_number=0)
```

Both functions accept the same filter parameters as `run_simulations()` (e.g.
`working_directory_filter`, `config_filter`, `run_number`).

The `simulation_project` parameter is optional in all `*_between_commits()`
functions — when omitted, the default simulation project is used:

```python
# Uses the default simulation project
results = compare_simulations_between_commits(
    git_hash_1="HEAD~1", git_hash_2="HEAD",
    config_filter="General",
    run_number=0)
```

### Comparing across a sequence of commits

To walk a longer stretch of history, use `compare_simulations_across_commits()`.
The `commits` argument accepts either an explicit list of commit-ishes
(oldest → newest) or a git revision range string such as `"v1.0..HEAD"`,
which is resolved with `git rev-list --reverse --first-parent`.

Two comparison modes are supported:

- **`comparison_mode="differential"`** (default) — compare each commit against
  its predecessor: `(c[0], c[1]), (c[1], c[2]), ..., (c[N-2], c[N-1])`.  Useful
  for walking history one step at a time to locate the change that introduced
  a regression.
- **`comparison_mode="baseline"`** — compare every later commit against the
  first one: `(c[0], c[1]), (c[0], c[2]), ..., (c[0], c[N-1])`.  Useful for
  tracking cumulative drift from a reference point.

Each unique commit is built in a worktree at most once, so baseline mode does
not rebuild the reference commit repeatedly.

```python
# Differential walk across the last few commits
results = compare_simulations_across_commits(
    inet_project,
    commits="HEAD~5..HEAD",
    comparison_mode="differential",
    config_filter="General",
    run_number=0)

# Baseline comparison against a tagged release
results = compare_simulations_across_commits(
    inet_project,
    commits=["v4.5.0", "v4.5.1", "v4.5.2", "HEAD"],
    comparison_mode="baseline",
    config_filter="General",
    run_number=0)
```

Each task in the aggregate result is tagged with the short hashes of its pair
(e.g. `[a1b2c3d4..e5f6g7h8]`) so individual outcomes are easy to identify.

### Worktree cleanup

`*_between_commits()` and `*_across_commits()` create a git worktree for each
commit next to the source repository and reuse it on subsequent calls.  The
name is `<repo>-<short_hash>`, from the commit that the given hash, tag or
branch name gives.  A hash and a branch name of one commit thus use one
worktree, and a branch that moved gets a new worktree.

opp_repl keeps the worktrees, so repeated comparisons against the same commits
do not rebuild from scratch.  It removes a worktree only with the proof that
nobody uses it and that the removal loses nothing.  The proof has five checks:

1. opp_repl made the worktree.  A marker file in the administration directory
   of the worktree (`.git/worktrees/<name>/opp_repl`) shows this.
2. No opp_repl process uses it.  Each process holds a lock on the marker file
   until the process ends.
3. Nobody worked in it after the last use of opp_repl:
   - its `HEAD` is the commit that opp_repl checked out, and it never moved;
   - `git status` shows no changed and no new file;
   - it has no other git repository in it;
   - no file or folder in it is newer than the end of the last use of
     opp_repl.  This part also covers the files that git ignores: the build
     output and the result files of opp_repl are older, and a file that
     somebody wrote later is newer.
4. No process of the user has its working directory, an open file or a mapped
   file in it.
5. A branch, a remote branch or a tag contains its commit.  The `HEAD` of a
   worktree keeps its commit, thus the removal of the worktree must not be the
   loss of a commit that no branch has any more, for example after a rebase.

The removal is a `git worktree remove` without `--force`.  opp_repl never
removes a worktree that it did not make.

A project whose build leaves a file that git does not ignore, for example a
generated `Makefile`, does not pass check 3.  Add such files to the
`.gitignore` file of the project.

There are three times at which opp_repl removes worktrees:

- **Before it makes a new worktree**, it removes the worktrees with a complete
  proof whose last use is older than 14 days.  The environment variable
  `OPP_WORKTREE_MAX_AGE_DAYS` changes the number of days, and the value `none`
  turns this removal off.
- **With `delete_worktree=True`**, at the end of the call, also after an error.
  A worktree without a complete proof stays, and a warning gives the reason.
- **With `remove_unused_worktrees()`**, at once.  The function returns the
  reason for each worktree that stays.

```python
results = compare_simulations_between_commits(
    inet_project, "HEAD~1", "HEAD",
    delete_worktree=True,
    config_filter="General",
    run_number=0)

remove_unused_worktrees(inet_project)
# {'/home/user/inet-1a2b3c4d5e': None, '/home/user/inet-6f7a8b9c0d': 'it has changed or new files'}
```

### Output file cleanup

The two sides of a comparison write their files into the result folder of the
working directory, as `<config>-#<run>-1` and `<config>-#<run>-2`: the stdout
(`.out`), the eventlog (`.elog`) and the results (`.sca`, `.vci`).  A stdout
comparison runs the simulations with the complete event log, thus one `.out`
file can be some gigabytes.

The `keep_output` argument tells which comparisons keep these files after all
verdicts are known:

| Value | The files of a comparison stay |
|---|---|
| `"unexpected"` (default) | only when the result is not `IDENTICAL` |
| `"all"` | always |
| `"none"` | never |

```python
results = compare_simulations(
    simulation_project_1=project_a, simulation_project_2=project_b,
    config_filter="General", run_number=0,
    keep_output="all")
```

A comparison that did not run its simulations, such as a dry run, removes no
file.

### Shorthand functions

Dedicated shorthand functions are available for comparing a single axis.
They accept the same parameters as `compare_simulations()`:

```python
# Compare only statistics
results = compare_statistics(
    simulation_project_1=inet_project,
    simulation_project_2=inet_baseline_project,
    working_directory_filter="examples/ethernet",
    config_filter="General",
    run_number=0)

# Compare only statistics between git commits
results = compare_statistics_between_commits(
    inet_project, "HEAD~1", "HEAD",
    config_filter="General",
    run_number=0)

# Compare only stdout trajectories
results = compare_stdout(
    simulation_project_1=inet_project,
    simulation_project_2=inet_baseline_project,
    run_number=0)

# Compare only fingerprint trajectories
results = compare_fingerprints(
    simulation_project_1=inet_project,
    simulation_project_2=inet_baseline_project,
    run_number=0)
```

Each shorthand also has a `*_between_commits()` variant for comparing two
commits.  The three default-on axes additionally have an `*_across_commits()`
variant for walking a sequence of commits:

- `compare_statistics_between_commits()` / `compare_statistics_across_commits()`
- `compare_stdout_between_commits()` / `compare_stdout_across_commits()`
- `compare_fingerprints_between_commits()` / `compare_fingerprints_across_commits()`

For the heavier axes there is no separate shorthand — pass
`compare_eventlog=True` to `compare_simulations()` to run an eventlog-only
comparison, or use the dedicated chart and module-image helpers:

- `compare_charts()` / `compare_charts_between_commits()` — render every
  `.anf` chart on both sides into a shared staging folder and compute
  pixel diffs.  When `open_gui=True` (the default) the result is opened
  in the `opp_diff_charts` GUI.  See [chart_tests.md](chart_tests.md)
  for the underlying capture/diff machinery.
- `compare_module_images()` / `compare_module_images_between_commits()` —
  launch each side a second time in Qtenv, capture a PNG of every
  compound module that matches the include/exclude filters, and diff
  them.  Also opens the `opp_diff_charts` GUI by default.  See
  [module_image_tests.md](module_image_tests.md) for the capture API.

Speed comparison (`compare_speed()`) is planned but not yet implemented.

### Enabling and disabling individual comparison axes

Each axis is controlled by its own boolean flag.  The three default-on
axes can be turned off; the three default-off axes can be turned on:

- **`compare_stdout`** (bool) — stdout trajectories (default `True`)
- **`compare_fingerprint`** (bool) — fingerprint trajectories (default `True`)
- **`compare_statistics`** (bool) — scalar statistical results (default `True`)
- **`compare_eventlog`** (bool) — eventlog files (default `False`)
- **`compare_charts`** (bool) — `.anf` chart images (default `False`)
- **`compare_module_images`** (bool) — Qtenv compound-module screenshots (default `False`)

```python
# Only compare statistics, skip stdout and fingerprint trajectories
results = compare_simulations(
    simulation_project_1=inet_project,
    simulation_project_2=inet_baseline_project,
    compare_stdout=False,
    compare_fingerprint=False,
    working_directory_filter="examples/ethernet",
    config_filter="General",
    run_number=0)

# Same flags work with git-based comparison
results = compare_simulations_between_commits(
    inet_project, "HEAD~1", "HEAD",
    compare_statistics=False,
    config_filter="General",
    run_number=0)
```

The flags are stored on the `CompareSimulationsTask`, so they are honoured when
the task is re-run.

Disabling an axis also disables the simulation-side recording it would
otherwise force on:

- `compare_statistics=False` skips the simulation's statistics recording,
  except the results that the fingerprint ingredients check: OMNeT++ gives a
  result to the fingerprint only when it records the result. With `s` or `z`
  in the ingredients the scalars stay on (with the bins of their histograms,
  which `z` checks), with `v` the vectors.
- `compare_stdout=False` lets `cmdenv-express-mode` keep its default; only
  when stdout comparison is on does opp_repl force express mode off so
  individual event lines reach the captured stdout.
- `compare_fingerprint=False` *and* `compare_eventlog=False` skips eventlog
  recording entirely (fingerprint trajectories are parsed out of the eventlog).
  `compare_eventlog=True` also forces full eventlog recording by clearing
  the default `eventlog-options = module` restriction; pass an explicit
  `eventlog_options="..."` to override.

Additional keyword arguments can narrow what is compared within each
pair.  These are *result-content filters* — they apply within each
compared pair's results — and are distinct from the task-level filters
(`config_filter`, `working_directory_filter`, …) that select *which*
pairs to compare.

- **`result_name_filter`** / **`exclude_result_name_filter`** — filter scalar names in the *different* result
- **`result_module_filter`** / **`exclude_result_module_filter`** — filter module paths in the *different* result
- **`only_result_name_filter`** / **`exclude_only_result_name_filter`** — filter scalar names among the rows present on only one side
- **`only_result_module_filter`** / **`exclude_only_result_module_filter`** — filter modules among the rows present on only one side
- **`rename_1`** / **`rename_2`** — per-side `(module, name) -> (module, name)` callable that rewrites keys before the merge, so renamed statistics line up
- **`stdout_filter`** / **`exclude_stdout_filter`** — filter stdout lines before comparing
- **`eventlog_filter`** / **`exclude_eventlog_filter`** — regex applied to eventlog lines before comparing (the eventlog header and `SB` lines are always skipped, since both carry run-specific IDs)
- **`chart_filter`** / **`exclude_chart_filter`** — regex applied to chart names when `compare_charts=True`
- **`module_path_filter`** / **`exclude_module_path_filter`** — glob applied to module full paths when `compare_module_images=True`
- **`module_type_filter`** / **`exclude_module_type_filter`** — glob applied to module NED types when `compare_module_images=True`

### Understanding the result

`compare_simulations()` returns a `MultipleCompareSimulationsTaskResults`
object.  It aggregates individual comparison results — one per matching
simulation config — in its `results` list.  Printing it shows the overall
verdict and a summary of any unexpected differences:

```python
print(results)
# Multiple simulation comparison results: IDENTICAL, summary: 3 IDENTICAL, ...
```

Each element in `results.results` is a `CompareSimulationsTaskResult` with:

- **`result`** — overall verdict: `"IDENTICAL"`, `"DIVERGENT"`, or `"DIFFERENT"`
- **`reason`** — human-readable explanation (e.g. `"different fingerprint trajectories, different statistics"`) or `None` when identical
- **`expected`** — `True` when the result is `"IDENTICAL"`

The individual result also carries the three per-axis sub-results described
below.

### Stdout trajectory comparison

The stdout trajectory records every line printed to standard output, tagged
with the event number that produced it.  The two trajectories are compared
line-by-line.

```python
r = results.results[0]
r.stdout_trajectory_comparison_result   # "IDENTICAL" or "DIVERGENT"
```

When divergent, `stdout_trajectory_divergence_position` points to the first
line that differs.  You can inspect it and drill down:

```python
r.stdout_trajectory_divergence_position                  # divergence position object (or None)
r.stdout_trajectory_divergence_position.get_description() # event number, simulation time, module, message
```

### Fingerprint trajectory comparison

The fingerprint trajectory is a cumulative hash recorded at every simulation
event.  When two runs first produce a different fingerprint the *preceding*
event is the one that behaved differently.

```python
r.fingerprint_trajectory_comparison_result   # "IDENTICAL" or "DIVERGENT"
```

The trajectory holds the fingerprints of the events, so it misses what happens
after the last event: the results recorded in `finish()`, which are most
scalars and statistics (ingredients `s` and `z`), and the events of a run that
goes on after the other one ends. The comparison therefore also compares the
fingerprints that the two runs calculate at their end, after `finish()`. When
they differ, the result is DIFFERENT, with the reason "different final
fingerprints":

```python
r.final_fingerprint_comparison_result         # "IDENTICAL" or "DIFFERENT"
r.final_fingerprint_1, r.final_fingerprint_2  # the fingerprints at the end of the runs
```

When divergent:

```python
r.fingerprint_trajectory_divergence_position                  # divergence position object (or None)
r.fingerprint_trajectory_divergence_position.get_description() # event details for both sides
```

You can walk up the causal chain to understand *why* the divergence occurred:

```python
r.print_divergence_position_cause_chain()             # prints 3 cause events by default
r.print_divergence_position_cause_chain(num_cause_events=5)  # walk further back
```

### Eventlog comparison

When `compare_eventlog=True`, the two `.elog` files are compared line by
line.  Header lines and `SB` records (which contain run-specific IDs) are
always skipped; `eventlog_filter` / `exclude_eventlog_filter` can narrow
the comparison further.

```python
r.eventlog_comparison_result          # "IDENTICAL" or "DIVERGENT"
r.eventlog_divergence_position        # first differing line (or None)
r.eventlog_divergence_position.get_description()
```

Unlike fingerprint comparison — which only knows *that* the runs diverged —
eventlog comparison shows the first differing line directly, which is
often enough to identify the cause without a debugger.

### Chart image comparison

When `compare_charts=True`, every `.anf` chart from every matching
working directory is rendered on both sides into a shared staging folder,
and per-chart pixel diffs are computed.  Byte-identical pairs are dropped
automatically.

```python
r.chart_comparison_result   # "IDENTICAL" or "DIVERGENT"
results.staging_dir         # path to the rendered PNGs
results.open_charts_in_gui()  # launch the opp_diff_charts browser
```

The `compare_charts()` shorthand wraps this and opens the GUI by default;
see [chart_tests.md](chart_tests.md) for the underlying capture and diff
machinery.

### Module image comparison

When `compare_module_images=True`, each side's simulation is re-launched
in Qtenv (driven through its MCP endpoint) so a PNG of every compound
module that matches the filters can be captured.  The captures are
diffed pixel-by-pixel and grouped per working directory.

Relevant parameters:

- `module_path_filter` / `exclude_module_path_filter` — glob on full module paths
- `module_type_filter` / `exclude_module_type_filter` — glob on NED types
- `group_by` — `"path"` (default), `"type"`, or `"path_no_indices"`
- `area` — `"all_elements"` (default), `"module_rectangle"`, or `"viewport"`
- `margin` — pixel margin around the captured area (default 5)
- `startup_timeout` — seconds to wait for the Qtenv-side MCP endpoint (default 30)

The `compare_module_images()` shorthand wraps this and opens the GUI by
default.  See [module_image_tests.md](module_image_tests.md) for the
capture API.

### Statistical (scalar) result comparison

Scalar results (`.sca` files, plus statistics extracted from `.vec` files) are
loaded into DataFrames and compared by `(experiment, measurement, replication,
module, name)`.  Values that differ, or that exist on only one side, are
collected into `different_statistical_results`.

```python
r.statistical_comparison_result   # "IDENTICAL" or "DIFFERENT"
```

When different, several attributes and methods help you drill down:

```python
r.different_statistical_results   # pandas DataFrame sorted by relative_error (descending)
r.identical_statistical_results   # DataFrame of scalars that match exactly
r.df_1, r.df_2                    # the raw scalar DataFrames for the two sides

# Print helpers
r.print_different_statistic_modules()                          # list affected modules
r.print_different_statistic_names()                            # list affected scalar names
r.print_different_statistical_results()                        # compact table
r.print_different_statistical_results(include_relative_errors=True)   # add relative error column
r.print_different_statistical_results(include_absolute_errors=True)   # add absolute error column
r.print_different_statistical_results(include_relative_errors=True,
                                      include_absolute_errors=True)   # both error columns
```

The `different_statistical_results` DataFrame contains columns `module`,
`name`, `value_1`, `value_2`, `absolute_error`, and `relative_error`, so you
can also filter it directly with standard pandas operations:

```python
df = r.different_statistical_results
df[df["relative_error"] > 0.01]          # only differences above 1 %
df[df["module"].str.contains("router")]  # only router modules
```

### Re-filtering the comparison

Running the comparison is expensive because it involves running two
simulations.  Once you have the results, you can re-apply different
filters and recompute the verdict without re-running anything.
`recompare()` returns a **new** result object; the original is unchanged.

```python
# Re-run with different stdout and statistics filters
r2 = r.recompare(
    exclude_stdout_filter=".*DEBUG.*",
    exclude_result_name_filter="jitter",
    result_module_filter=".*router.*")

r2.stdout_trajectory_comparison_result   # "IDENTICAL" or "DIVERGENT"
r2.statistical_comparison_result         # "IDENTICAL" or "DIFFERENT"
r2.result                                # overall verdict is recomputed
```

`recompare()` accepts the following keyword arguments:

- **Stdout filters**: `stdout_filter`, `exclude_stdout_filter`
- **Eventlog filters**: `eventlog_filter`, `exclude_eventlog_filter`
- **Statistics filters (on *different* rows)**: `result_name_filter`,
  `exclude_result_name_filter`, `result_module_filter`,
  `exclude_result_module_filter`, `full_match`
- **Statistics filters (on only-side rows)**: `only_result_name_filter`,
  `exclude_only_result_name_filter`, `only_result_module_filter`,
  `exclude_only_result_module_filter`
- **Rename callables**: `rename_1`, `rename_2` — per-side
  `(module, name) -> (module, name)` rewriters that line up renamed
  statistics

Only axes whose `compare_*` flag was enabled on the original task are
recomputed; the rest are passed through unchanged.

`recompare()` reads the output files of the two sides again.  An `IDENTICAL`
comparison removes its files by default (see
[Output file cleanup](#output-file-cleanup)), and `recompare()` then raises an
error.  Run the comparison with `keep_output="all"` to compare an identical
pair again.

### Interactive debugging and visualization

Once you have identified a divergence, you can launch interactive debugging
sessions or visualize the divergence point:

```python
# Launch two debugger sessions stopped at the divergence event
r.debug_at_fingerprint_divergence_position()
r.debug_at_stdout_divergence_position()

# Open two Qtenv instances fast-forwarded to the divergence event
r.run_until_fingerprint_divergence_position()
r.run_until_stdout_divergence_position()

# Open the eventlog files in the sequence chart at the divergence event
r.show_divergence_position_in_sequence_chart()
```

The `num_cause_events` parameter lets you step back along the causal chain
before stopping.  For example, to break at the event that *caused* the
divergent event:

```python
r.debug_at_fingerprint_divergence_position(num_cause_events=1)
r.run_until_fingerprint_divergence_position(num_cause_events=1)
```
