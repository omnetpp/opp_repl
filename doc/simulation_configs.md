# Simulation Configs

A `SimulationConfig` represents a single **`[Config ...]` section** from
one INI file within a simulation project.  Configs are the bridge between
the project's INI files and the simulation tasks that opp_repl creates and
runs.

## How configs are discovered

When you call `get_simulation_configs()` on a project (or any function that
needs them, like `run_simulations()`), opp_repl scans the project's
`ini_file_folders` recursively for `*.ini` files.  Each INI file is parsed
to extract all `[Config ...]` sections and the `[General]` section.  The
results are cached so subsequent calls are fast.  The cache is
automatically invalidated when any `.ini` file in the project's
`ini_file_folders` is modified, so changes are picked up without a
restart.

If the project produces a dynamic library, it is built automatically
before config discovery so that `opp_run -q numruns` can load the
required modules.

For each section the parser extracts:

- **`working_directory`** — the folder containing the INI file, relative to
  the project root.
- **`ini_file`** — the INI file name (e.g. `omnetpp.ini`).
- **`config`** — the section name (e.g. `"General"`,
  `"PureAlohaExperiment"`).
- **`num_runs`** — the total number of runs, determined from iteration
  variables and `repeat=N`.
- **`sim_time_limit`** — the simulation time limit, if specified.
- **`abstract`** — whether the config is meant to be extended, not run
  directly.  Detected from an `abstract = true` annotation, a
  `(Abstract)` tag in the description, or the absence of a `network`
  setting in the `[General]` section.  The annotation may also be
  commented out (`# abstract = true`).
- **`emulation`** — whether the config requires external emulation
  resources.  Marked with an `# emulation = true` comment in the config's
  section of the INI file, in a config that it extends, or in `[General]`:
  the comment is inherited as the options are, and the nearest one wins, so
  a config can say `# emulation = false` against the one of its base.  A
  project whose emulation configs lack the comment can name their folders
  in its `.opp` file instead, with `emulation_working_directory_filter`: a
  regular expression searched in the working directory of each config,
  relative to the project root.  It decides only for the configs without
  the comment.  INET's `.opp` file sets `r"(^|/)emulation(/|$)"`.  Without
  it, no folder name makes a config an emulation config.

  The value of `abstract` and of `emulation` is `true` or `false`, in
  lower case, as in OMNeT++.  Another value (`TRUE`, `yes`, `1`, a quoted
  `"true"`, nothing) is an error that names the file and the line, for
  example
  `/path/to/omnetpp.ini:5: the value of emulation must be true or false, not 'yes'`,
  and the configs of the project are not collected.
- **`expected_result`** — the expected outcome (`"DONE"` by default; can be
  overridden with `expected-result = "ERROR"` in a comment).
- **`description`** — the human-readable `description` from the INI file.

## Filtering configs

Most functions that operate on configs accept **regex-based include/exclude
filter pairs** to narrow the selection.  A config is included only when all
specified filters match:

| Include filter | Exclude filter | Matches against |
|---|---|---|
| `filter` | `exclude_filter` | full config string representation |
| `working_directory_filter` | `exclude_working_directory_filter` | working directory path |
| `ini_file_filter` | `exclude_ini_file_filter` | INI file name |
| `config_filter` | `exclude_config_filter` | config section name |

In addition, `simulation_config_filter` accepts a **predicate function**
that receives each config and returns `True` or `False`.  By default it
excludes abstract and emulation configs.

Setting `full_match=True` requires the regex to match the entire string
rather than just a substring.

Example:

```python
# Only configs under examples/ethernet whose name contains "Vlan"
configs = p.get_simulation_configs(
    working_directory_filter="examples/ethernet",
    config_filter="Vlan"
)
```

## From configs to tasks

Each config expands into one or more simulation tasks — one per run number.
The `get_simulation_tasks()` function performs this expansion and applies
additional run-number filtering.  See [Simulation tasks](tasks.md) for details.

## Number of runs

The number of runs is determined from iteration variables (e.g.
`${x=1,2,3}`) and `repeat=N` in the INI file.  A file without them has one
run in each config.  Otherwise one `opp_run -s -f <ini> -a` counts the runs
of all configs of the file, with the project's libraries only if the file
sets a `configuration-class`.  If that fails, for example because one
config extends a config that does not exist, each config is counted on its
own with `opp_run -q numruns`.

A config whose runs cannot be counted is not left out: it gets one run,
whose simulation gives ERROR without running, with the reason, for example
`Cannot count the runs of the config: <!> Error: No such config: Missing`.
The config's `num_runs_error` holds the reason.

## Cleaning results

Each config knows how to clean its result files:

```python
config.clean_simulation_results()
```

This removes the entire `results/` directory under the config's working
directory.  The project-level `clean_simulation_results()` function applies
this to all matching configs at once.
