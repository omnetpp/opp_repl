# Statistical Tests

Statistical tests detect regressions in simulation scalar results by
comparing them against saved baseline values.

## What is compared

Each simulation config is run and its scalar (`.sca`) and vector (`.vec`)
output files are collected.  Vector statistics are extracted into scalar
form using `opp_scavetool`, so the comparison is always scalar-based.
The resulting scalar data is loaded into a pandas DataFrame with columns
`experiment`, `measurement`, `replication`, `module`, `name`, and `value`.

This DataFrame is compared row-by-row against a stored baseline.  When the
results of the run and the baseline have the same text, the test passes without
the DataFrames, because they would be the same.  The test detects:

- **Missing or extra rows** — scalars present only in the baseline or only
  in the current run.  A row is missing or extra when its key (`experiment`,
  `measurement`, `replication`, `module`, `name`) is on one side only, whatever
  its value.
- **Changed values** — any scalar whose value differs from the baseline.

When differences are found, a **relative error** is computed for each
changed scalar using an unbounded symmetric formula.  The differences are
sorted by descending absolute relative error, and the worst offender is
shown in the result's `reason` string.

Infinite and `nan` values are values like any other:

- `inf` against the same `inf` is equal.  A scalar that goes to or from `inf`
  is a changed value with the infinite errors `absolute_error = inf`,
  `relative_error = inf` and `unbounded_relative_error = inf` or `-inf` by the
  sign of the change.
- `nan` against `nan` is equal.  `nan` against a number is a changed value, not
  a missing row, and its errors are `NaN`: the error of a value that is not a
  number has no size.  Such a row sorts after the rows with an error that has a
  size.
- The worst offender is the changed row with the largest absolute unbounded
  error among the rows with an error that has a size, or the first changed row
  when no row has one.

## The end of a run

A statistical test runs each config to the `sim-time-limit` of its ini file. A
project can give some configs another limit, with a store in its `.opp` file:

```python
test_parameters={
    "statistical": {"sim_time_limits": "tests/statistical/sim-time-limits.json"},
}
```

The store has one entry for each run with its own limit:

```json
[
{"config": "General", "ini_file": "omnetpp.ini", "run_number": 0, "sim_time_limit": "200s", "working_directory": "examples/mpls/net37"}
]
```

The test and the update of the baselines use the limit. The ini file keeps its
own limit, so the simulation of the user, the charts and the other tests do not
change. A config without an entry keeps the limit of its ini file, and
`sim_time_limit` (`-t`) of the caller overrides the two. A new or changed entry
needs new baselines for its config.

A shorter limit makes the test faster when a config repeats the same traffic for
a long time, or when nothing more occurs. But the test does not find a change
that shows only after the limit. Select a limit after the last event of the
scenario and the reaction to it, and check that the run still has the same
statistics and runs the same functions.

## Baseline storage

Baselines live in the project's `statistics_folder` (default `"."`),
mirroring the working directory structure.  Each baseline is a `.sca` file
named `{ini_file}-{config}-#{run_number}.sca`:

```
<statistics_folder>/
  examples/ethernet/lans/
    omnetpp.ini-MixedLAN-#0.sca
  examples/wireless/handover/
    omnetpp.ini-Handover-#0.sca
```

When a test fails, a `.diff` file and a `.csv` file are written next to the
baseline, making it easy to inspect what changed:

- **`.diff`** — unified diff between baseline and current `.sca` files.
- **`.csv`** — a table of all differing scalars with `value_stored`,
  `value_current`, and `relative_error` columns, sorted by largest error.

The `.sca`, `.vec` and `.vci` files of the run in the `results/` folder of the
working directory are work files of the test.  The test and the update remove
them after each run, also when the simulation stops with an error or a cancel.
They have the name `{ini_file}-{config}-#{run_number}`, thus they are not the
result files of a manual run.

### Baseline repository

A project can keep its baselines in another git repository.  The `baseline`
entry of the test kind in the `test_parameters` of the `.opp` file declares
that repository:

```python
test_parameters={
    "statistical": {"baseline": {"repository": "inet-framework/statistics",
                                 "ref": "e8f63b9c81e3a12d114898f00e6178151fa6c033",
                                 "folder": "statistics"}},
}
```

- **`repository`** — a URL, or the `owner/name` of a repository on GitHub.
- **`folder`** — the folder of the clone, relative to the project root.
- **`ref`** — the commit to use: a full commit hash, a branch or a tag.
  Optional.
- **`trailer`** — the key of a commit trailer that gives the commit to use, for
  example `Statistical-Baseline`.  Optional.  An entry has `ref` or `trailer`,
  never the two.  With neither of them, a new clone is at the head of the
  default branch.

With a full commit hash as `ref`, each commit of the project names the exact
baseline that it passes with.  A change of the project that moves a result then
changes the `ref` in the same commit, and a test of an older commit compares
with the baseline of that commit.  Two changes that move the baseline then
change the same line of the `.opp` file, so they conflict, also when they
change different results.

#### The trailer form

With `trailer`, the `.opp` file does not change when a result moves.  The
commit that moves a result (the cause commit) has the trailer with the full hash
of a baseline commit, the pin:

```
Statistical-Baseline: 0123456789abcdef0123456789abcdef01234567
```

The pin is the last commit of a step on a branch of the baseline repository.
When the project commit lands on its target branch, a landing job of the
project puts the steps onto the default branch of the baseline repository, by a
fast-forward or by a rebase.  After the steps it adds a mark: a commit with no
change of files whose message names the baseline of each landed cause commit:

```
Baseline-Of: <full hash of the project commit> <full hash of the baseline commit>
```

`resolve_test_baseline` finds the baseline of a project commit X:

1. B is the merge base of X and the target branch of the project (`--target`,
   by default `origin/master` or `origin/main`).
2. M is the baseline that the newest mark gives for B or for a first-parent
   ancestor of B.  When no mark names one, M is the `ref` of the newest ancestor
   whose `.opp` file has one.  A cause commit on the target branch with no mark
   is an error: its baseline is not on the default branch yet.
3. S is the pin of the newest commit in `B..X` that has the trailer.  With no
   pin, the baseline is M.
4. Else the baseline is the branch up to S, rebased onto M.  The rebased commits
   keep the author, the committer, the dates and the message of each commit, so
   their hashes are the same on each machine.  A file that the branch changes
   and that differs between its base and M is an overlap, and an error.

Thus a test of a pull request (its merge ref) compares with the baseline that
the landing will make, and a test of a commit of the series compares with the
baseline of its base.  The trailer form needs the history of the project and of
the target branch: a shallow clone does not have it.

`opp_checkout_test_baselines` makes the clone, or gets the declared commit into
a clone that exists, and moves the checkout to that commit:

```bash
opp_checkout_test_baselines --load "/home/user/workspace/inet/inet.opp" -p inet
opp_checkout_test_baselines --load "/home/user/workspace/inet/inet.opp" -p inet statistical
```

```python
checkout_test_baselines(simulation_project=inet_project)
checkout_test_baseline("statistical", simulation_project=inet_project)
```

The command prints the commit of each checkout, and for the trailer form also B,
M and S.  For the trailer form, `--commit` gives the baseline of another commit
than `HEAD`, for example for a tree that has the changes of that commit.  It gets a commit by its hash,
thus the commit can be on no branch, as the head of a pull request is.  A
checkout that is already at the commit stays on its branch.  The command never
discards a local change: git stops when the checkout would overwrite one.

A test and an update never move a baseline checkout.  They give a warning when
the checkout is not at the declared commit (for the trailer form: when its
files differ from the files of the baseline of the project commit), and with the log level `INFO` they
report the commit and whether the checkout has local changes.

## Python API

```python
# Run tests — compares current results against the baseline
run_statistical_tests(simulation_project=inet_project)

# Filter to a specific area
run_statistical_tests(simulation_project=inet_project,
                      working_directory_filter="examples/ethernet")
```

### Filtering scalars

By default every scalar is compared.  You can narrow the comparison using
result-level filters:

```python
# Only compare scalars whose name matches a pattern
run_statistical_tests(result_name_filter="throughput|delay")

# Exclude scalars from specific modules
run_statistical_tests(exclude_result_module_filter=".*scenarioManager.*")
```

### Relative error threshold

Small floating-point differences can be ignored by setting a threshold:

```python
# Tolerate relative errors smaller than 1e-6
run_statistical_tests(unbounded_relative_error_threshold=1e-6)
```

A difference with an infinite or a `NaN` error is never below the threshold.
When all differences fall below the threshold the result is `PASS`.
The `reason` string is a comma-joined summary of the comparison
counters, e.g.:

```
42 compared, 17 below threshold
```

The counters that may appear are: number of identical scalars
(`compared`), `only_stored`, `only_current`, `filtered out`,
`only filtered out`, `below threshold`, and `different`.

## Inspecting results

`run_statistical_tests()` returns a `MultipleStatisticalTestTaskResults`.
Each individual result is a `StatisticalTestTaskResult`:

```python
r = run_statistical_tests(sim_time_limit="1s")

# Overall status
r.is_all_results_pass()

# Drill into failures
for tr in r.get_fail_results().results:
    print(tr.task.simulation_task.get_parameters_string())
    print(tr.reason)      # worst-offending scalar with stored/current/error
    print(tr.error_message)
```

The `reason` string of a failing test uses the same comma-joined
counter summary, and ends with `"largest difference: ..."` describing
the scalar with the largest relative error.  Each row in the trailing
detail is shown as `<field> = <value>` pairs separated by commas — the
fields include module path, scalar name, stored/current values, and
the relative-error columns:

```
40 compared, 2 different, largest difference: module = ..., name = ..., value_stored = ..., value_current = ..., unbounded_relative_error = ...
```

Each result stores the raw DataFrames used for comparison.  They are `None` for
a test that passed because the two result files have the same text:

```python
tr = r.get_fail_results().results[0]
tr.stored_df       # baseline scalar DataFrame
tr.current_df      # current scalar DataFrame
tr.comparison      # ScalarComparisonResult with .different and .identical
```

To inspect the full set of differences, open the `.csv` file written next
to the baseline:

```python
import pandas as pd
cfg = tr.task.simulation_task.simulation_config
proj = cfg.simulation_project
csv_path = proj.get_full_path(
    proj.statistics_folder + "/" + cfg.working_directory + "/" +
    tr.task.get_result_file_name("csv"))
df = pd.read_csv(csv_path)
print(df.sort_values("relative_error", key=abs, ascending=False).head(20))
```

The underlying simulation output is available via
`tr.simulation_task_result` (stdout, stderr, timing, error details — see
[Task results](task_results.md#simulationtaskresult-in-detail)).

## Re-filtering results after a run

Running statistical tests is expensive.  When some tests fail, you can
re-apply different filters and recompute the verdict **without re-running
any simulations**.

### Re-checking all results at once

```python
r = run_statistical_tests(sim_time_limit="1s")

# Some tests fail — try excluding a noisy scalar
r2 = r.recheck(exclude_name_filter="jitter")

# Or set an error threshold
r3 = r.recheck(unbounded_relative_error_threshold=1e-6)
```

`recheck()` returns a **new** `MultipleStatisticalTestTaskResults` with
every individual result re-evaluated and the overall summary recomputed.
The original `r` is unchanged.

### Re-checking a single result

```python
tr = r.results[3]
tr2 = tr.recheck(exclude_name_filter="jitter",
                 exclude_module_filter=".*scenarioManager.*")
print(tr2.result)   # "PASS" or "FAIL"
print(tr2.reason)
```

`recheck()` accepts the full set of
:py:func:`~opp_repl.common.util.compare_scalar_dataframes` kwargs:

- **Only-side filters** — drop rows present on only one side from the
  failure tally without affecting *different* rows.  Useful for tolerating
  a known statistic that has been added or removed between baseline and
  current.

  ```python
  tr.recheck(only_module_filter=".*ignored.*")  # keep only the matching only-side rows
  tr.recheck(exclude_only_name_filter="^obsolete_")  # drop matching only-side rows
  ```

- **Rename callables** — line up rows whose module path or scalar name
  was changed between baseline and current so they end up in *different*
  (or *identical*) instead of in the only-side frames.  Pass a callable
  ``(module, name) -> (module, name)`` per side; ``rename_1`` is applied
  to the stored baseline and ``rename_2`` to the current run.

  ```python
  tr.recheck(rename_1=lambda m, n: (m.replace("OldNet", "NewNet"), n))
  ```

  Renames are applied for the comparison only — the originals stored on
  the result are unchanged, and the renames are not persisted across
  subsequent ``recheck()`` calls.

The only-side frames themselves are exposed on the underlying
``ScalarComparisonResult`` as ``comparison.only_stored`` and
``comparison.only_current`` (suffix-derived from the test's
``suffixes=('_stored', '_current')``).  The positional aliases
``comparison.only_1`` / ``comparison.only_2`` work for code that does not
know the suffixes.

### Using the ScalarComparisonResult directly

The `comparison` attribute on each result is a `ScalarComparisonResult` that
also supports re-filtering:

```python
# Get a new comparison with different filters (returns a new object)
new_comparison = tr.comparison.refilter(
    name_filter="throughput",
    module_filter=".*router.*")
print(new_comparison)           # summary: N TOTAL, M IDENTICAL, K DIFFERENT
print(new_comparison.different) # DataFrame of differences
```

## Updating baselines

```python
# Store baseline results (first time, or after intentional changes)
update_statistical_test_results(simulation_project=inet_project)

# Update only a specific area
update_statistical_test_results(simulation_project=inet_project,
                                working_directory_filter="examples/ethernet")
```

The update task runs each simulation, compares against the existing
baseline, and produces `KEEP` (unchanged), `INSERT` (new baseline), or
`UPDATE` (changed baseline).  The new `.sca` file is copied into
`statistics_folder` automatically.

## Command Line

```bash
opp_run_statistical_tests --load "/home/user/workspace/inet/inet.opp" -p inet
opp_update_statistical_test_results --load "/home/user/workspace/inet/inet.opp" -p inet
```
