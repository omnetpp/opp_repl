# Fingerprint Tests

Fingerprint tests detect unintended behavioral changes by comparing a
hash of selected simulation state (trajectory, packet counts, etc.)
against stored baseline values.  The baseline is kept in a store of one or
more JSON or YAML files, configured via the `fingerprint_store` project
parameter.

## Python API

### Storing correct fingerprints

If there are no fingerprints in the store yet, they must be calculated and inserted first:

```python
update_fingerprint_test_results(simulation_project=inet_project, sim_time_limit="1s")
```

Example output:

```
[04/42] Updating fingerprint . -c PureAlohaExperiment -r 3 for 1s INSERT 856a-c13d/tplx
[11/42] Updating fingerprint . -c PureAlohaExperiment -r 10 for 1s INSERT 835c-d8e8/tplx
...
Multiple update fingerprint results: INSERT, summary: 42 INSERT (unexpected) in 0:00:01.567479
```

Updating fingerprints again when they haven't changed produces KEEP results:

```
Multiple update fingerprint results: KEEP, summary: 7 KEEP in 0:00:00.218112
```

### Running fingerprint tests

```python
r = run_fingerprint_tests(simulation_project=inet_project, sim_time_limit="1s")
```

A fingerprint test reads only the stdout and the stderr of the simulation, thus it
turns the result files and the eventlog off with
`--record-scalar-results=false --record-vector-results=false --record-eventlog=false`.
The simulation makes no `.sca`, `.vec` or `.elog` file, and the model runs as
before.  These options need OMNeT++ 6.2.0 or later.  A file that a module
writes itself, such as a PCAP file, is not a result file of OMNeT++ and is
written as before.

Without the result files, no result reaches the fingerprint, because Envir
gives a result to the fingerprint calculator only when it records the result.
Thus the fingerprint test and the fingerprint update also turn the statistics
off with `--**.statistic-recording=false`.  The statistics only use CPU time:
in a release run of `examples/mrp` `LargeNetworkWithTraffic`, they use about
half of the time.  A model that behaves differently without the listeners of
its statistics gives a different fingerprint in the test than in a usual run.

OMNeT++ removes an old file with the name of a result file at the start of
each run.  The test thus also gives the two result files another name with
`--output-scalar-file` and `--output-vector-file`, and the `.sca` and `.vec`
files of a manual run of the same config stay.  The fingerprint update does the same.

Example output:

```
[02/42] Checking fingerprint . -c PureAlohaExperiment -r 1 for 1s PASS
...
Multiple fingerprint test results: PASS, summary: 42 PASS in 0:00:01.129969
```

#### Which runs are tested

With `stored_only=True`, the default of most projects, the test runs the runs
that the store holds, and only them.  The runs come from the keys of the
store entries: working directory, ini file, config and run number, or an
iteration-variable run filter such as `$x==2 && $repetition==0`.  The
simulation configs of the project are not collected, so no ini file is read
and no run is counted before the tests start.  Each run is tested at the
`sim_time_limit` of its store entry.

A stored run is therefore never left out of the test.  A run that cannot run
any more reports `ERROR`: its config was removed or renamed, or its ini file or
working directory is gone.  A run whose working directory is in the folder of
a disabled feature is `SKIP`ped, as expected, with the reason
`Disabled feature <id>`; `opp_featuretool enable <id>` and a build let it run.
A feature that owns no simulation folder, only packages under `src`, is not
seen this way: the runs that need it report `ERROR`.  The config of a stored
run is not checked either: a stored run of an abstract config, an emulation
config or a config with another user interface runs as well, with Cmdenv.
Such a run belongs out of the store.

A file of the store that does not exist stops the test before it starts, with
`Fingerprint store file not found: <path>`, instead of leaving the runs of the
file out.  An update creates the missing file.

The filters select among the stored runs: `filter`, `working_directory_filter`,
`ini_file_filter`, `config_filter` and their `exclude_` forms select by the key,
`run_number` and `run_number_filter` by the run number or the
iteration-variable run filter, which `run_number_filter` must match completely.

With `stored_only=False`, the test collects the simulation configs of the
project, without the abstract and the emulation configs and those of disabled
features, and tests every run of them.  A run without a stored value is
`SKIP`ped.

PASS means the calculated fingerprint matches the stored value.

### Re-running and filtering

```python
# Re-run only the failures
r.get_fail_results().rerun()

# Filter to a specific area of the project
run_fingerprint_tests(simulation_project=inet_project,
                      working_directory_filter="examples/ethernet",
                      sim_time_limit="10s")

# Update fingerprints for a subset after intentional changes
update_fingerprint_test_results(simulation_project=inet_project,
                            working_directory_filter="examples/ethernet",
                            sim_time_limit="10s")
```

### Understanding the test result

`run_fingerprint_tests()` returns a `MultipleFingerprintTestTaskResults`
object that aggregates individual test results — one per
(config, run, ingredients) combination.  Printing it shows the overall
verdict and a summary:

```python
print(r)
# Multiple fingerprint test results: PASS, summary: 42 PASS in 0:00:01.129969
```

Each element in `r.results` is a `FingerprintTestTaskResult` with:

- **`result`** — `"PASS"`, `"FAIL"`, `"SKIP"`, `"ERROR"`, or `"CANCEL"`
- **`expected_result`** — the expected outcome stored alongside the fingerprint (usually `"PASS"`)
- **`expected`** — `True` when `result` matches `expected_result`
- **`reason`** — human-readable explanation on non-PASS outcomes (e.g. `"Fingerprint mismatch"`, `"Correct fingerprint not found"`, `"CPU time limit reached at t=0.710039s"`); the reason of a FAIL also names the parts of the environment that differ from those in which the value was recorded, if the store keeps them (see [The environment of a value](#the-environment-of-a-value))
- **`expected_fingerprint`** — the `Fingerprint` object loaded from the store
- **`calculated_fingerprint`** — the `Fingerprint` object computed by the simulation
- **`fingerprint_mismatch`** — `True` when the simulation calculated a fingerprint and it differs from the stored one

A CPU time limit (`cpu_time_limit`) or a real time limit can stop a run
before its `sim_time_limit`.  The result is then `ERROR` with the reason
`"CPU time limit reached at t=..."` or `"Realtime limit reached at t=..."`,
and the test does not compare the fingerprint: the speed of the machine
decides where the limit stops the run.  Give each stored run a
`sim_time_limit` that it reaches well inside the CPU time limit on the
slowest machine that runs the test.

```python
r0 = r.results[0]
print(r0.result)                   # "PASS" or "FAIL"
print(r0.expected_fingerprint)     # e.g. 856a-c13d/tplx
print(r0.calculated_fingerprint)   # e.g. 856a-c13d/tplx
print(r0.fingerprint_mismatch)     # False when they match
```

A fingerprint value like `856a-c13d/tplx` consists of the hash (`856a-c13d`)
and the ingredient letters (`tplx`).  The ingredients control which aspects of
the simulation state are hashed.  The default is `tplx` (simulation **t**ime,
module **p**ath, message c**l**ass name, and te**x**t).

### Understanding the update result

An update records all ingredients of one run at one `sim_time_limit` with
one simulation.  `update_fingerprint_test_results()` returns one
`FingerprintUpdateTaskResult` for each such simulation, with:

- **`result`** — one of:
  - `"KEEP"` — every calculated fingerprint matches the stored one; nothing changed
  - `"INSERT"` — a value is new, and no stored value changes
  - `"UPDATE"` — a stored value or its expected result changes
  - `"ERROR"` — the simulation failed, a fingerprint could not be extracted,
    or a CPU time or real time limit stopped the simulation; the update
    stores nothing then
- **`ingredient_updates`** — an `(ingredients, stored entry or None,
  calculated Fingerprint or None)` tuple for each recorded ingredient

```python
u = update_fingerprint_test_results(simulation_project=inet_project, sim_time_limit="1s")
for ur in u.results:
    print(ur.result, [str(calculated) for _, _, calculated in ur.ingredient_updates])
```

Which runs and limits an update records depends on `stored_only`:

- `stored_only=True` records only what the store holds: each stored run,
  iteration-variable run filters too, at each of its stored limits, for the
  ingredients that the store holds at that limit.  As in the test, the runs
  come from the store, without collecting the simulation configs (see
  [Which runs are tested](#which-runs-are-tested)).  A run that cannot run
  any more gives `ERROR`, a run of a disabled feature gives `SKIP`, and the
  entries of both stay as they are.  This is the
  normal update after an intentional change.
- `stored_only=False` records every ingredient for every run of the
  collected configs: at the stored limits of the run, or else at
  `sim_time_limit` or the limit of the INI file.  It inserts the values that
  the store does not hold yet, so use it with a filter to add a new config.

If all stored entries of a run and limit expect `ERROR`, an `ERROR` result
is expected.  If such a simulation now finishes, its entries get the new
value and the expected result `PASS`.

Like the test, the update applies the `fingerprint` defaults of the
project's `.opp` file.

### Fingerprint ingredients

Different ingredient strings test different aspects of the simulation:

| Ingredients | Description |
|-------------|-------------|
| `tplx`      | Default: simulation **t**ime, module **p**ath, message c**l**ass name, te**x**t |
| `~tNl`      | Network-level: uses INET's `FingerprintCalculator` |
| `~tND`      | Network-level with computed checksums/CRCs/FCS |
| `tyf`       | Includes fake-GUI events for animation reproducibility |

Each ingredient string with `~` runs with INET's `FingerprintCalculator`.
`tyf` runs with a fake GUI that calls `refreshDisplay()` with the
probability 0.001 at each opportunity, the values with which INET recorded
its `tyf` fingerprints.

You can test multiple ingredient sets at once:

```python
run_fingerprint_tests(simulation_project=inet_project,
                      ingredients_list=["tplx", "~tNl"],
                      sim_time_limit="1s")
```

When a simulation has fingerprint entries for several ingredient sets, they are
grouped by `sim_time_limit` and checked in a single simulation run for
efficiency.

#### Result files

A fingerprint run writes no result file, unless an ingredient checks results:
OMNeT++'s letters `s` (scalars), `z` (statistics) and `v` (vectors).  OMNeT++
gives a result to the fingerprint only when it records it, so `s` or `z` turns
the scalar file on (`--record-scalar-results=true`) and `v` the vector file.
The files go into a folder of the run next to the store file that holds the run,
as with Simu5G's former fingerprint runner, and stay there after the run:

```
tests/fingerprint/results/simulations.yaml/simulations_lte_demo_f_omnetpp_ini_c_CBR_DL_r_0_sim_time_limit_5s/
```

The name is made of the working directory, the ini file, the config, the run
and the limit.  The ini file decides which results are recorded, as in any run.

### Testing against a shorter (or longer) stored baseline

The store can hold fingerprints for the same simulation at several
`sim_time_limit` values.  Pass `select_fingerprint` to pick across them
instead of matching the limit from the INI file:

```python
# Fast CI run: use whichever stored baseline has the smallest sim_time_limit.
run_fingerprint_tests(simulation_project=inet_project,
                      select_fingerprint="shortest")

# Nightly run: use the longest stored baseline.
run_fingerprint_tests(simulation_project=inet_project,
                      select_fingerprint="longest")
```

The string aliases `"shortest"` and `"longest"` resolve to
`select_fingerprint_with_smallest_sim_time_limit` and
`select_fingerprint_with_largest_sim_time_limit` respectively; pass either
the alias or the function directly, or supply your own callable that takes
a list of store entries and returns one.

When `select_fingerprint` is given, the `sim_time_limit` filter is dropped
and the selected entry's `sim_time_limit` is applied to the simulation run.
Without `select_fingerprint` the existing behavior is preserved: the
explicit `sim_time_limit` (or the one from the INI) is matched against the
store.

### The fingerprint store

The store holds one entry for each run, `sim_time_limit` and ingredient
string.  Each entry has these fields:

- **`working_directory`**, **`ini_file`**, **`config`**, **`run_number`** — identify the simulation run; `run_number` is a number, or an iteration-variable filter such as `"$datarate==10Mbps && $repetition==0"`
- **`itervars`** — the iteration variables of the run (usually `"$repetition==0"`)
- **`sim_time_limit`** — the simulation time limit used when the fingerprint was recorded
- **`ingredients`** — the ingredient string (e.g. `"tplx"`)
- **`fingerprint`** — the hash value (e.g. `"856a-c13d"`)
- **`test_result`** — the expected test outcome: `"PASS"` (usually), `"FAIL"` or `"ERROR"`
- **`timestamp`** — when the value of the entry last changed, in a file that keeps timestamps (see below)
- **`recorded_with`** — the environment in which the value was recorded, in a file that keeps them (see [The environment of a value](#the-environment-of-a-value))

An entry can also have these fields, each a list of strings:

- **`append_args`** — extra `opp_run` arguments of the run, for example
  `["--warmup-period=0s"]`.  The test and the update pass them to each
  simulation of the run, before the arguments of `--append-args`.  The
  ingredients of one run and limit are checked in one simulation, so their
  entries must have the same `append_args`.
- **`tags`** — labels of the run, for example `["radio", "d2d"]`, which the
  tag filters select (see below)
- **`notes`** — comments on the entry

The store keeps any other field of an entry: it reads the field, and writes
it back.

An entry without a `sim_time_limit` cannot be reproduced.  The test reports
it as an unexpected `ERROR`, and does not run it.  The converter (see below)
therefore takes the limit of a CSV row without one from the INI file.

#### Store files

The `fingerprint_store` project parameter names a JSON (`.json`) or YAML
(`.yaml`, `.yml`) file, relative to the project root, or a list of such
files:

```python
fingerprint_store=["tests/fingerprint/simulations.yaml", "tests/fingerprint/simulations_d2d.yaml"]
```

With several files, each entry stays in its own file when the store writes
them back.  A new entry goes into the file of the other entries of its run,
or else into the first file.  No two files can hold the same entry.

To use other files for one command, for example to try converted store
files before they replace the project's, give them with the `--store`
option of `opp_run_fingerprint_tests` and
`opp_update_fingerprint_test_results` (see [Command Line](#command-line)).
In the REPL, assign the files to the attribute of the project; an absolute
path is used as it is:

```python
simu5g_project.fingerprint_store = ["/tmp/trial/simulations.yaml"]
run_fingerprint_tests(simulation_project=simu5g_project)
```

A new entry of a stored run gets the `append_args` and the `tags` of the
run, so that an update with a new ingredient or a new limit runs the
simulation as before.

A file holds its entries in one of two layouts.  The store tells them apart
by the content of the file:

- **unrolled** — one item for each entry, with all its fields.  INET's
  `tests/fingerprint/store.json` has this layout:

  ```json
  [
   {
    "working_directory": "examples/adhoc/hostautoconf",
    "ini_file": "omnetpp.ini",
    "config": "General",
    "run_number": 0,
    "sim_time_limit": "100s",
    "test_result": "PASS",
    "ingredients": "tplx",
    "fingerprint": "ccfa-931a",
    "timestamp": 1795460115.3316286,
    "itervars": "$repetition==0"
   },
   ...
  ]
  ```

- **grouped** — one record for each run and limit, with the fingerprints of
  all its ingredients, one on each line.  A record leaves out a field that has
  its default value: `ini_file: omnetpp.ini`, `run_number: 0`,
  `test_result: PASS` and `itervars: $repetition==0`.

  ```yaml
  format: opp-fingerprint-store
  version: 1
  records:
  - working_directory: simulations/lte/d2d_multihop
    config: MultihopD2D
    sim_time_limit: 1.5s
    append_args: [--warmup-period=0s]
    tags: [radio]
    fingerprints:
      tplx: 9f17-605d
      tilx: 38a7-1d23
      ~tNl: 79d7-72ec
      sz: b0ab-80ed
  ```

  A record with timestamps has one `timestamp` if all its ingredients have
  the same one, and else a `timestamps` mapping from the ingredients to
  their timestamps.  Likewise, a record has one `recorded_with` string, or
  a `recorded_with` mapping from the ingredients to their strings.  The
  file can also have `notes` before its records, and `trailing_notes` after
  them.

The store checks each file when it reads it.  It stops with an error that
names the file and the entry if a field has the wrong type, if two entries
have the same run, limit and ingredients, if two entries of one run and
limit have different `append_args`, or if the file mixes the two layouts.
In a YAML file, quote a value that YAML reads as another type than a
string, such as a config named `"No"`; the error says so.

The store writes each file back in the syntax and the layout it was read
in, and writes the fields of each entry in one fixed order:

- A file whose entries are sorted is written sorted, so the same entries
  always give the same file.  A project that keeps its store in git then
  sees only the changed values in a diff.
- A file in another order, for example one grouped by area by hand, keeps
  its order.  A new entry goes after the other ingredients of its run and
  limit, or else after the last entry of its working directory in the file,
  or else at the end.
- An update sets the timestamp of an entry only in a file that keeps
  timestamps: a file that has any, as INET's store, or a new unrolled file.
  An update thus adds no timestamp to a file without them, such as one
  converted from a CSV file.
- An update writes the environment of a value only into a file that keeps
  them (see below).

You can query or manipulate the store directly:

```python
store = get_correct_fingerprint_store(inet_project)

# Look up a specific entry
entry = store.find_entry(working_directory="examples/ethernet/lans",
                         config="General", run_number=0, ingredients="tplx")

# List all entries for a config
entries = store.filter_entries(config="General", ingredients=None,
                               sim_time_limit=None, run_number=None)

# Remove fingerprints for a subset of simulations
remove_correct_fingerprints(simulation_project=inet_project,
                            working_directory_filter="examples/ethernet")

# Remove store entries whose simulation configs no longer exist
remove_extra_correct_fingerprints(simulation_project=inet_project)
```

After any direct modifications, call `store.write()` to persist the changes.

### The environment of a value

A store can keep the environment in which each value was recorded, in the
`recorded_with` field of its entry: one string that names OMNeT++, the
projects that the project uses, the build mode, the compiler and the
platform.  For a value of Simu5G:

```
omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39
```

- The version of OMNeT++ and of each used project, recursively, is the
  `git describe` of its checkout, with the name of the project instead of
  the prefix of its tags: `inet-4.7.0` at a release tag,
  `inet-4.7.0-2570-gc3f0cce368` after it, and `inet-gc3f0cce368` without a
  tag.  It ends with `-dirty` if the checkout has changes in its C++, msg
  or NED folders, an untracked C++, msg or NED file there included.  A
  release folder without git gives the content of its `Version` file, and a
  project with neither gives `<name>-unknown`.  The project's own version
  is not in the string: its store is in its own repository, whose history
  gives the code of each value.
- The compiler is the `CXX` of OMNeT++'s `Makefile.inc` for the mode.
- The platform has the version of the C library that the simulation
  executable loads, since the math functions of glibc differ between its
  versions.  It is not always the one of the system: an OMNeT++ built in a
  Nix shell loads the glibc of Nix.

The string is provenance, not a key: it explains a value, and the verdict
of a test never depends on it.

An update writes the string of the current environment into an entry whose
value it inserts or changes, and into an entry that expected another result
and now passes.  It leaves an entry with an unchanged value as it is, also
in another environment.  A new commit of OMNeT++ or INET thus rewrites
nothing in the store: a string changes only next to a value that changes.
The update computes the string once, before it runs the simulations.

The update writes the string only into the files that keep it.  A project
turns it on in the fingerprint test parameters of its `.opp` file:

```python
test_parameters={"fingerprint": {"store": "tests/fingerprint/store.yaml", "recorded_with": True}}
```

A file that holds a string keeps recording without the switch, as a file
with timestamps keeps them.  The bundled `simu5g.opp` turns it on.  INET's
store has no strings, and stays as it is.

A test of a value that fails names the parts of the environment that
differ:

```
Fingerprint mismatch (recorded with omnetpp-6.4.0 and gcc-13.3.0, running with omnetpp-6.5.0 and clang-18.1.3)
```

A run with unexpected FAILs ends with one line about them:

```
12 of 14 FAILs were recorded in another environment: 12 with another inet (inet-4.6.0), 3 with another compiler (gcc-13.3.0)
```

`0 of 14 FAILs were recorded in another environment` says that the model
changed, not the environment.  The line is left out if no FAIL has a
recorded environment.

The change-based test selection ignores the field and the switch: neither
changes an expected value.

### Selecting runs by their tags

`tag_filter` and `exclude_tag_filter` select runs by the `tags` of the run in
the store.  They are regular expressions that search the tags of a run,
separated by spaces:

```python
# the runs tagged radio, without those tagged d2d
run_fingerprint_tests(simulation_project=simu5g_project,
                      tag_filter=r"\bradio\b", exclude_tag_filter=r"\bd2d\b")
```

A run without tags matches no `tag_filter`.  The update takes the same
filters.

### Converting store files

`opp_convert_fingerprint_store` converts store files into a store file of
another syntax or layout:

```bash
# INET's store into the grouped layout, in YAML
opp_convert_fingerprint_store tests/fingerprint/store.json -o store.yaml --layout grouped

# and back: the same bytes as the original store.json
opp_convert_fingerprint_store store.yaml -o store.json --layout unrolled

# a CSV file of a former runner, such as Simu5G's, into a store file
opp_convert_fingerprint_store tests/fingerprint/simulations.csv -o tests/fingerprint/simulations.yaml
# Wrote tests/fingerprint/simulations.yaml: 696 entries, 174 records, YAML, grouped layout
```

The extension of a file gives its syntax: `.json`, `.yaml` or `.yml`, or
`.csv`.  An input named with another suffix after `.csv`, such as
`with-veins.csv.off`, is also a CSV file.  The output has the layout of the
inputs, unless `--layout grouped` or `--layout unrolled` is given.

A CSV file has one row for each run and limit, with six columns: the
working directory, the `opp_run` arguments, the limit, the fingerprints, the
expected result and the tags.  The converter reads it as follows:

- `-f`, `-c` and `-r` in the arguments give the INI file, the config and the
  run number.  Every other argument goes into `append_args`.
- The tags, separated by spaces, go into `tags`.
- The working directory is written as `/x/`, relative to the project root.
- A comment line goes into the `notes` of the row below it.  The comments
  before the line that names the columns become the notes of the file.  The
  comments after the last row become its trailing notes.
- An empty limit is the limit of the config in its INI file.  The converter
  then loads the `.opp` files of the project, as the other commands do
  (`--load`, `-p`).

The converter loses no information.  If the output cannot hold a field,
the conversion stops with an error that names the entries and the field,
and writes nothing.  For example, a CSV file has no timestamps:

```
store.csv: the CSV file cannot hold the timestamp of 4185 entries (...): a CSV file has no timestamps; drop the field timestamp to convert without it
```

`--drop FIELD` leaves a field out of the output on purpose.  `--drop notes`
also leaves out the notes of the files, which the unrolled layout has no
place for.  A field that every entry has cannot be dropped.  As a last
check, the converter reads the output back before it writes the file, and
compares it with the input.

Several inputs go into one output only with `--merge`.  The entries of the
files then follow each other, and two entries with the same run, limit and
ingredients stop the conversion.

`--recorded-with ENVIRONMENT` writes an environment string (see
[The environment of a value](#the-environment-of-a-value)) into every entry
that has none; an entry that has one keeps it.  `--recorded-with current`
is the environment of this machine: of the project of `-p` or `--load`,
and of the mode of `-m`, which has no default, since the values of two
modes can differ.

```bash
opp_convert_fingerprint_store tests/fingerprint/simulations.csv -o tests/fingerprint/simulations.yaml --recorded-with current -m debug
# Wrote tests/fingerprint/simulations.yaml: 696 entries, 174 records, YAML, grouped layout; the entries without an environment were recorded with omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39
```

The stamp states that the values pass in that environment, so it must name
one in which they do: run the converted store there to confirm it.  A CSV
file has no column for the string.

A script that reads a store file can use `read_fingerprint_store()`.  It
returns the entries of a file of any syntax and layout, each with the
fields of the unrolled layout:

```python
from opp_repl.test.fingerprint import read_fingerprint_store
entries = read_fingerprint_store("tests/fingerprint/store.yaml")
```

`convert_fingerprint_store()` is the converter as a Python function.

### Printing and inspecting stored fingerprints

```python
# Print all stored correct fingerprints matching the filters
print_correct_fingerprints(simulation_project=inet_project)

# Print simulation configs that have no stored fingerprint yet
print_missing_correct_fingerprints(simulation_project=inet_project)
print_missing_correct_fingerprints(simulation_project=inet_project,
                                   ingredients="~tNl", num_runs=3)
```

## Command Line

The typical workflow when starting from scratch:

```bash
# 1. Running tests without a baseline — all tests are skipped
opp_run_fingerprint_tests --load "/home/user/workspace/omnetpp/**/*.opp" -p fifo -t 1s
# Multiple fingerprint test results: SKIP, summary: 7 SKIP (unexpected) in 0:00:00.004558

# 2. Store correct fingerprints first
opp_update_fingerprint_test_results --load "/home/user/workspace/omnetpp/**/*.opp" -p fifo -t 1s
# [2/7] Updating fingerprint . -c Fifo2 for 1s INSERT 6593-438a/tplx
# ...
# Multiple update fingerprint results: INSERT, summary: 7 INSERT (unexpected) in 0:00:00.172821

# 3. Now tests pass
opp_run_fingerprint_tests --load "/home/user/workspace/omnetpp/**/*.opp" -p fifo -t 1s
# [3/7] Checking fingerprint . -c TandemQueueExperiment for 1s PASS
# ...
# Multiple fingerprint test results: PASS, summary: 7 PASS in 0:00:00.164720

# 4. Updating again when nothing changed — values are kept
opp_update_fingerprint_test_results --load "/home/user/workspace/omnetpp/**/*.opp" -p fifo -t 1s
# [5/7] Updating fingerprint . -c TandemQueueExperiment -r 2 for 1s KEEP 4cbd-3dae/tplx
# ...
# Multiple update fingerprint results: KEEP, summary: 7 KEEP in 0:00:00.218112
```

Both commands also take these options:

- `--ingredients INGREDIENTS` — use these ingredients instead of the
  project's; give the option once for each ingredient string.
- `--stored-only` and `--no-stored-only` — use the runs of the store, without
  collecting the simulation configs, or every run of the collected configs
  (see [Which runs are tested](#which-runs-are-tested) and the update result
  above).
- `--tag-filter REGEX` and `--exclude-tag-filter REGEX` — select runs by
  their tags in the store (see above).
- `--store FILE` — use this store file instead of the store of the project;
  give the option once for each file of a store of several files.  A
  relative path is relative to the current folder.  It cannot be used with
  `--changes`, since the change-based test selection reads the store of the
  project.
- `--append-args ARGS...` — pass all following arguments to `opp_run`, for
  example `--append-args --fingerprint-modules='**.host[0].**'` to find the
  module where a fingerprint changes.  It must be the last option.
- `--split-count N --split-index I` — run only slice `I` of `N`, for a CI
  matrix (see [Tasks](tasks.md#running-multiple-tasks)).
