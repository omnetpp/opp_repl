# Test map

The test map tells, for each test, which C++ functions, NED types, ini sections
and other files its runs used at one commit of the project (the map commit).
The change-based test selection (`opp_select_tests`, and the `--changes` option
of the test commands) reads the map and a diff, and selects only the tests whose
outcome the change can change. Now the map holds the fingerprint, statistical,
smoke, sanitizer, unit, module, queueing, protocol, packet and chart tests, and
the selection selects the feature and validation tests all together or not at
all; the speed tests all run.

The map comes from a run of the tests with the coverage build (see the
[Coverage](coverage.md) guide). The same runs also give the coverage report.

## Make a map

Build OMNeT++ and the project in coverage mode, then run:

```bash
opp_update_test_map -p inet --no-build
```

The command does three steps:

1. It runs the fingerprint tests of the project in coverage mode, and each
   run writes its record into `coverage/test-map/records` in the project
   root. The command removes the old records of that folder first.
   `--kind statistical` runs the statistical tests instead; give `--kind` more
   than one time for more kinds, for example `--kind fingerprint --kind
   statistical --kind smoke`. The records of the smoke tests also serve the
   sanitizer tests. The kinds are `fingerprint`, `statistical`, `smoke`,
   `unit`, `module`, `queueing`, `protocol`, `packet` and `chart`.
2. It makes the build tables from the coverage build, and writes them to
   `build-tables.json.gz` in the records folder.
3. It writes the map into `coverage/test-map/map` in the project root.

`update_test_map(simulation_project=..., ...)` does the same in Python. The
filter options of the run commands also apply, for example
`-w examples/ethernet`; the map then holds only these tests.

Make the map from a tree without changes: the header of the map records the
commit, and a map of a tree with changes does not describe that commit.

Options:

- `--records FOLDER` — a records folder. Give it more than one time to merge
  the records of several runs, for example of several CI jobs. The run writes
  into the first folder.
- `-o FOLDER` — the folder of the map. The command replaces an old map in it,
  but it does not remove a folder that holds something other than a map.
- `--no-run` — do not run the tests; write the map from the records that the
  folders hold.
- `--build-tables FILE` — read the build tables from a file instead of the
  coverage build. Without this option, the build tables need a profile in the
  profile pool, also with `--no-run`.
- `--update-from FOLDER` — update an old map instead of a run of all tests (see
  below).
- `--sample FRACTION` — with `--update-from`: also run this part of the run
  time of the runs that the selection does not give, chosen test by test at
  random.

### Records in several jobs

A CI workflow can divide the tests over several jobs. Each job runs its part
with records, and one job then writes the map. The run commands of the other
kinds of the map take `--test-map-records` too.

```bash
# in each job
opp_run_fingerprint_tests -p inet -m coverage --split-count 4 --split-index 0 --test-map-records records-0
# in one job with the coverage build and the records of all jobs
opp_update_test_map -p inet --no-run --records records-0 --records records-1 --records records-2 --records records-3
```

### Update a map

A map can come from an old map and the runs that the change since the old map
can change:

```bash
opp_update_test_map -p inet --no-build --update-from coverage/test-map/map --sample 0.05
```

The command runs the tests that the selection of the changes from the old map
commit to `HEAD` gives, with records, and a random sample of the other runs.
The new map holds:

- each run of a new record, from the new record;
- each other run of the old map that the selection does not give and whose test
  is a test at `HEAD`, with the data of the old map: the functions (the old
  build tables give the names of each line range), the files, the listed
  folders, the NED types, the section chain and the includes;
- no other run, so the selection always gives the tests of a selected run
  without a new record.

The selection gives each test whose inputs the change changes, so a test that it
does not give runs the same code and reads the same files, and its record does
not change. The update needs the build tables of the old map, which each map
holds. If a function body of an old run has no name in the new function table,
the map leaves the run out. Check V5: if the new record of a run of the sample
differs from the old map, the command writes the map, and then it fails and
names each difference. A difference shows a defect of the selection. The map of
an update also keeps the defects of the selection of the old map, so make a full
map at a fixed interval.

The header of a map gives `updates`, the number of updates since the last full
map, and `full_commit`, the commit of that map; an update also gives
`update_of`, the commit of the old map. A map without old runs is a full map.

## Records

A run with `--test-map-records FOLDER` writes the folder `FOLDER/<run id>/`.
The run id is the first 10 hex digits of the SHA-1 of the run key, for example
`fingerprint:examples/adhoc/hostautoconf/omnetpp.ini:General:#0:100s`. The key
starts with the kind of the test, so a statistical test of the same config has
another run. The tests of one fingerprint group share one run, so the key has no
ingredients. The key of a statistical or smoke test is the key of its run. A
sanitizer test stops where the smoke test of its config stops, and the sanitizer
only examines the code that runs, so the run of the smoke test is also its run:
its key is the key of that run with the kind `sanitizer`.

An opp test (unit, module, queueing, protocol) runs `opp_test run` with the
test program that opp_test made from its `.test` file. The record holds the
profile and the file trace of all processes of the run, and `includes`: the
project files that the own code of the test includes, from the `.d` files of the
test program. Its key is the kind and the path of the `.test` file, for example
`unit:tests/unit/Checksum_1.test`. The packet test is one program of its own,
with the key `packet:tests/packet`. A `%testprog` test can start another
program, which opp_repl does not know, so its record has no NED types and has
the field `own_program`. For such a run, each changed NED file selects the test
(rule N6) in place of its NED types, and the run counts as a normal end only
with exit code 0: the program can start more than one process, and only an exit
code 0 shows that each of them ended without an error and wrote its profile.

A test program that decides the result of its test without a simulation prints
the line `#UNSUPPORTED: <reason>`, in the form of the `#SKIPPED` line of
`opp_test`. For example, inet-gpl prints it for a packetdrill script that needs a
feature that INET does not model. `opp_test` does not know the word, so the
result of the test does not change. The record has the reason in the field
`unsupported`. A run with the line and without a profile is unsupported: it reads
no code of the project, so it ends normally without a profile, and rule N6 does
not select it. Its `.test` file, the CI files and the environment still select it.
A run with the line and a profile started a simulation, so the line is wrong, and
the usual rules apply.

A chart test draws a chart of an `.anf` file from the results of the
simulations of the folder of the file. Its simulations write the records, with
the kind `chart`, and the run writes `chart-tests.json` into the records folder:
the run keys of the simulations of each chart test. The key of a chart test is
`chart:<.anf file>:<chart id>`. The chart code runs in the opp_repl process,
which the file trace does not see; rules H2 and H3 cover it.

A smoke test that stops after a CPU-time limit stops at a different event on
each machine, so its record does not show what a test run uses. With the store
of simulation-time limits of the project (see [Smoke Tests](smoke_tests.md#the-end-of-a-run)),
the smoke tests and their records stop at the same event. A run that a CPU-time
or a real-time limit stopped does not count as a normal end.
Records need the coverage build (`-m coverage`). The writer of a map needs a
demangler: `llvm-cxxfilt`, `llvm-cxxfilt-<version>` or `c++filt` of binutils.
A name that the demangler cannot decode stays mangled. An example is the
`operator()` template of a clang lambda `$_0` with `auto` parameters, which
`llvm-cxxfilt` 20 to 23 does not decode. The selection finds such a lambda
from its mangled name.

- Each run writes its own profile. After the run, opp_repl merges it into
  `<run id>.profdata` in the profile pool, and writes the functions that ran
  into `functions.txt.gz`. The coverage export of the pool gives the same lcov
  file as without the records.
- An `LD_PRELOAD` library traces the files that the run opens, examines and
  lists, and the lookups that fail (`opp_repl/test/test_map/filetrace.c`;
  opp_repl compiles it with `cc` into the records folder). `files.txt` holds
  the project files that the run used: `read`, `examined`, `listed` and
  `lookup`. It does not hold the outputs of the run, the result folder, the
  build folder `out`, or the NED folder walk of omnetpp.
- `run.json` holds the key, the exit code and the end of the run (its last
  event number and simulation time), the NED types that the run instantiated
  (`--print-instantiated-ned-types`), and the section chain of its config
  (`-q sectioninheritance`). opp_repl writes it last, so a record without it
  is not complete.

## Build tables

The build tables come from the coverage build of the map commit:

- the function table: for each function of the C++ sources, its name, file and
  the line range of its body (`llvm-cov export`);
- the emitter table: for each function, the translation units whose object
  file holds its code, from the profile counters (`__profc_<name>`) in the
  `nm` output of the objects;
- the include table: for each translation unit, the project headers that it
  includes (the `.d` files of the build);
- the system include table: for each translation unit, all headers that it
  includes, also those outside the project, and the header that each
  `#include <name>` resolves to in the search order of the compiler. The
  compiler preprocesses each translation unit again with `-M` and the options
  of the build (`CXX`, `CXXFLAGS`, and `.last-copts` of the object folder),
  because the `.d` files of `-MMD` do not list system headers;
- the NED type table: for each NED type of the NED folders, its file and the
  types that it refers to by `extends` and `like`, resolved with the name rules
  of omnetpp (`opp_nedtool` gives the syntax tree).

For INET, the tables take about 10 s and 1.8 GB of memory, and the system
include table about 25 s more on 32 cores (170 s of CPU time for 1720
translation units).

## Layout of the map

The map is a tree of text files with the same paths as the project. Each map
file tells which runs used which part of the source file of the same name:

| Map file | Content |
| --- | --- |
| `src/.../Ipv4.cc.json` | `functions`: for each function body, its line range, its demangled name, the runs that ran it, the translation units that emit it (more than 20 as the id of a set), and `constructor_or_destructor` for a constructor or a destructor (rule R4); `tu_runs`: the runs that ran a function that the translation unit emits |
| `src/.../Ipv4.h.json` | the functions of the header, and `included_by`: the translation units that include it |
| `<path>.json` of a file that the own code of a test includes | `test_runs`: the runs of the opp tests and binary tests whose code includes it |
| `src/.../Ipv4.ned.json` | `types`: for each declared type, the runs that used it (the instantiated types and the types that they refer to) |
| `examples/.../omnetpp.ini.json` | `sections`: for each section, the runs whose section chain has it |
| `<path>.json` of another file | `data`: the runs that read or examined the file (only files that git tracks), or that looked it up and did not find it |
| `<folder>/index.json` | the number of runs that used something below the folder, for each kind; `listed`: the runs that listed the folder |
| `runs.json` | for each run: its key, exit code, end, section chain, `normal_end`, and `commit`, the commit of its record; `own_program` for the run of a `%testprog` test; `unsupported`, the reason, for an unsupported run |
| `tests.json` | for each test kind and test key: its runs |
| `emitter-sets.json` | the sets of more than 20 translation units that emit a function, by id |
| `release-only.json` | the blocks that only a release build compiles, with their names, the project files that they include, and their runs (see below) |
| `system-includes.json` | the system include table: `headers`, the headers outside the project; `units`, the headers of each translation unit as a bit set over `headers` (hex); `names`, for each C++ folder, the header of each `#include <name>`, a project path or an index in `headers`. A map without it selects all tests for each added `#include <...>` (rule R6) |
| `header.json` | the project, the map commit, the omnetpp commit, the opp_repl version and commit (also of an installed package, from `opp_repl/_version.py`), the compiler, the enabled features, the versions of the Python packages of the charts, the date; `updates`, `full_commit` and for an update `update_of` |
| `build-tables.json.gz` | the build tables of the map commit, for the next update |

A set of runs is `"all"`, `{"except": [run ids]}` if it holds more than half
of the runs, or a list of run ids. Each map file has one JSON value on each
line, so that a git diff of two maps shows one function or one key on each
line. This is version 4 of the map; in version 3, the run of a `%testprog` test
had no `own_program` and did not count as a normal end; version 2 had no
`release-only.json`, and version 1 had only the number of more than 20
translation units.

The release-only blocks are the branches of the preprocessor conditionals that
a release build compiles and a debug or coverage build does not, for example
the branch of `#ifdef NDEBUG`. The writer evaluates each conditional in both
configurations, also through the macros whose definition depends on `NDEBUG`.
The runs of a block are the runs of the function that holds it, or of the
translation units that include its file.

## Query a map

```bash
# the tests that ran the function at line 70 of Ipv4.cc
opp_show_test_map -p inet src/inet/networklayer/ipv4/Ipv4.cc --line 70
# the parts of a file and the number of runs of each part, and the tests that used it
opp_show_test_map -p inet src/inet/networklayer/ipv4/Ipv4.ned --tests
# the number of runs that used something below a folder
opp_show_test_map -p inet src/inet/networklayer
# the files that the runs of a config used
opp_show_test_map -p inet --test 'examples/ethernet/lans/omnetpp.ini:MixedLAN:'
```

`--map FOLDER` reads another map. `show_test_map()` does the same in Python.

## Slow runs

A map gives the time of each run (`elapsed`, in coverage mode). Two commands help to make slow runs
shorter, for example with a smaller simulation time limit or with fewer run numbers:

```bash
# the outlier runs of the maps: at least 30 s and at least 10 times the median run of their kind
opp_list_test_outliers maps/fingerprint maps/chart maps/statistical maps/protocol --top 40 -o outliers.md
# the functions that new runs no longer run, against the map of the old runs
opp_compare_test_map_runs --map maps/fingerprint --records records
```

`opp_list_test_outliers` groups the runs by their config (`<ini file> [<config>]`) or by their opp
test file, over all kinds and maps. For each entry with an outlier run, it gives the time of all
its runs, its slowest run with the events in a second, and the functions that only its runs ran
over all maps. A shorter run of an entry with no such function loses no function that no other
test runs. `--min-seconds` and `--factor` change the thresholds, and `--format csv` or `json` gives
the data.

`opp_compare_test_map_runs` takes the records of the new runs (a run in coverage mode with
`--test-map-records`) and compares them with the runs of the same entries in the map. It lists the
functions that the old runs ran and the new runs do not, and it exits with 1 if no other run of the
map runs one of them. The build tables of the map convert the mangled names of the records, so the
C++ code of the new runs must be the code of the map commit; the command counts the names that the
map does not have. `get_test_map_outliers()` and `compare_test_map_runs()` do the same in Python.

## Select tests

`opp_select_tests` prints, for each kind of test, the tests whose outcome a
change can change:

```bash
# the working tree and its untracked files against HEAD (the default)
opp_select_tests -p inet
# a commit, a range, a branch since its merge base, or a patch file
opp_select_tests -p inet --changes HEAD
opp_select_tests -p inet --changes master..topic
opp_select_tests -p inet --changes master...worktree
opp_select_tests -p inet --changes fix.patch
# also the rules of each changed file and the reasons for each test
opp_select_tests -p inet --explain
```

The commands that run tests take the same option, and run only the selected
tests. A kind of test that the map does not hold runs all its tests.

```bash
opp_run_fingerprint_tests -p inet --changes master...worktree
```

Options:

- `--changes CHANGE` — `worktree`, a commit (against its first parent),
  `rev1..rev2`, `rev1...rev2` (from the merge base of the two), or the path of a
  patch file (applied to `HEAD` in a temporary index, so the working tree does
  not change). `rev2` can be `worktree`.
- `--map FOLDER` (`--test-map FOLDER` for the commands that run tests and for
  `opp_run_simulations`) — the folder of the map.
- `--kind KIND` — only this kind of test; give it more than one time for more
  kinds.
- `--summary` — only the numbers; `--json` — the selection as JSON.
- `--ignore-environment` — see the list of the tests that are always selected.

`select_tests(simulation_project=..., changes=...)` does the same in Python.

### Which map

Without `--map`, the selection takes the best of these maps: the local map
`coverage/test-map/map`, and each version of the map in the history of the map
repository of the project. A map repository holds a map in its folder `map/`,
for example the weekly map of the coverage workflow. The project names it in its
`.opp` file:

```python
test_map_repository={"repository": "inet-framework/coverage", "branch": "master", "folder": "coverage-map"},
```

`opp_checkout_test_baselines` clones it and gets the head of the branch. Of the
maps whose commit is an ancestor of the base B, the map with the fewest commits
to B wins, because an older map selects more tests. `--map` also takes the
checkout of a map repository. The report gives the age of the map in commits,
and the number of tests that only the age selects; a map that is older than 2
days gives a warning.

### In development

Before a push, run the tests that the change of the branch can change:

```bash
opp_select_tests -p inet --changes origin/master...worktree --explain
opp_run_all_tests -p inet --changes origin/master...HEAD
```

The environment of a developer is usually not the environment of the map: other
commits of omnetpp and opp_repl, or another compiler. Then the selection selects
all tests; `--ignore-environment` gives a warning instead. The selection then
assumes that the environment does not change which code the tests run.

### Run simulations

`opp_run_simulations` takes `--changes`, `--test-map` and `--ignore-environment`
too. It runs only the simulations whose results the change can change. Use it
to get the results of a change again, when the result files of the base are on
disk.

A chart or statistical run of the map stands for a simulation if it has the
same key: the folder, the ini file, the config, the run number and the
simulation time limit. The simulation runs if the selection selects that run.
A fingerprint or smoke run does not stand for a simulation, because these tests
turn off the statistics or the result files.

These simulations always run:

- A simulation that no chart or statistical run of the map has.
- A simulation with `-T`, `-u Qtenv`, a debugger, the eventlog, PCAP, extra ini
  entries, or the `append_args` or `prepend_args` of Python.
- A simulation whose ini file turns on the eventlog, if the map has only a
  statistical run for it. The statistical tests turn off the eventlog.

Use the chart map. In INET at 50d7d3655e, a chart run had 4751 of 18695
simulations (25 %), and a statistical run had 924 (5 %). Most of the other
simulations are parameter studies in `examples/wireless` and `examples/ethernet`.

```bash
# INET: the chart map of CI for HEAD, with the login of gh
GH_TOKEN=$(gh auth token) GITHUB_REPOSITORY=inet-framework/inet \
  _scripts/github/get-test-map.sh chart-test-map.yml chart HEAD coverage/test-map/chart
# the simulations whose results the working tree can change
opp_run_simulations --changes worktree --test-map coverage/test-map/chart --ignore-environment
# only the list, with the reason for each simulation
opp_run_simulations --changes worktree --test-map coverage/test-map/chart --ignore-environment --dry-run -l DEBUG
```

Give the commit of the result files on disk as the base of `--changes`. A
skipped simulation keeps the result files of an older run. opp_repl does not
check that these files come from the base. The config discovery does not read
the files that an ini file includes; it does not see a `record-eventlog` there.

`run_simulations(changes=..., test_map=...)` does the same in Python, and
`select_simulation_tasks()` filters a list of simulation tasks.

### In CI

The INET workflow `fingerprint-tests.yml` is the model for a kind of test.

A push to `master` updates the map of an earlier run. Its debug jobs run in
coverage mode, which has all flags of the debug mode, with `--test-map-records`,
`--changes <map commit>..HEAD` and `--sample 0.05`, in the environment of the
map. After its tests, split 0 runs `opp_update_test_map --no-run`, which adds
the build tables of its build to its records. One more job writes the map from
the records of the splits with `--no-run --records ... --build-tables ...
--update-from <old map>`, and saves it as the artifact `test-map-<kind>`. The
map is good also when a test fails, because the records give what the runs
used, not the verdicts.

A run without a map that has build tables, and a scheduled run each night when
`master`, omnetpp or opp_repl changed since the last full map, run all tests
with the newest omnetpp and opp_repl, and write a full map. A full run also runs
`opp_check_test_selection` against the previous full run (check V4).

A pull request job selects its tests before it builds (INET rule T8):

1. Get the map of the newest finished push run whose commit is an ancestor of
   the base, else the weekly map (INET `_scripts/github/get-test-map.sh`).
2. Check out omnetpp and install opp_repl at the commits that the header of the
   map names (`omnetpp_commit`, `opp_repl_commit`). Configure omnetpp and the
   project, but do not compile: the selection compares the compiler and the
   features with the map.
3. Run `opp_select_tests --kind <kind> --changes HEAD --json`, where `HEAD` is
   the merge commit of the pull request. The number of the keys of
   `kinds.<kind>.selected` is N. If `kinds.<kind>.tests` is null, the selection
   cannot count the tests, and the job builds.
4. The run splits the selected tests. With a map whose runs have their times
   (the field `elapsed` of `runs.json`, since the maps of opp_repl 2026-11-30),
   the split is by time: the weight of a test is the time of its runs (the
   median for a test without one), the selection takes
   `ceil(n × selected weight / weight of all tests)` splits, and the heaviest
   test goes first into the split with the least weight. `opp_select_tests
   --split-count n --json` gives this number as `kinds.<kind>.splits.used`, so
   the workflow starts only these splits, and each of them runs the test
   command with `--split-count n --split-index i --split-used U`; with
   `--split-used`, all tests go into the started splits also when the command
   weighs them differently from the selection. Without the times, split i of n
   gets every n-th group of the selected tests, from group i; a group holds at
   least one test, so a split with i ≥ N has no test. A split without a test
   skips its build and its tests, and its check passes. The other splits build,
   and run the test command with `--changes HEAD --test-map <map>`.

A run of all tests with `--test-map <map>` and without `--changes` also takes
the run times of the map for its split, so the splits of a full run take about
the same time.

A label such as `full-tests` and a missing map run all tests, with the newest
omnetpp and opp_repl. A change that needs a newer omnetpp or opp_repl than the
map needs this label.

The selection before the build needs the tests of the kind at the merge commit,
also the new ones: the fingerprint tests come from the store, the opp tests from
their `.test` files, and the packet test from its folder. For a kind of
simulations (statistical, smoke, chart), the list of its configs needs the build.
While diff(A,B) and diff(A,C) change no `.ini`, `.anf` or `.opp` file, no test of
such a kind is new or removed, so its tests at C are the tests of the map. Else
`kinds.<kind>.tests` is null, and the job builds.

### How the selection works

The map describes the map commit A. A change goes from the base B to the target
C. The selection reads diff(A,B) and diff(A,C), and selects each test whose
inputs one of the two diffs changes. If neither diff changes what a test used,
the test has the same outcome at B and at C. So an old map gives a wider
selection, but not a wrong one.

| Changed file | Selected tests |
| --- | --- |
| C++ file, only comments or white space | none |
| C++ file, inside a function body | the tests that ran the function |
| C++ source, outside the function bodies, only items that change no static initialization: function definitions, a `#define` or `#undef` that no `#include` follows, a `constexpr` constant or a `const` constant of a fundamental type with literals, an added `#include "..."` or `#include <...>` of a header that the translation unit includes already (for `<...>`, only with `system-includes.json`) | the tests that ran a changed function, and the tests of the functions that use a new or changed name |
| C++ source, outside the function bodies, another item (data, a static member, a registration macro, another `#include`, `using`, `#if`); a new or removed source | all tests, because the static initialization of each process can change |
| C++ header, outside the function bodies; a removed header | the tests that ran a function whose emitting translation units all include a changed header, and the tests whose own code includes it; for a constructor or a destructor that every run uses, only the shortest run |
| a file outside the C++ folders that the own code of a test includes | the tests whose own code includes it |
| `.test` file | its opp test |
| `.anf` file | its chart tests |
| file of a Python folder of the project (INET `python/`) | all chart and validation tests |
| `.opp` file, only the pin of the chart baseline moved | the chart tests of each folder with a changed image in the `media` checkout; all chart tests if the checkout does not have both commits |
| file of the support library of a kind (`lib_folder`, else `<test_folder>/lib`) or of the folder of a binary test | all tests of that kind |
| C++ file, the body of a `constexpr` function or of a function with a deduced return type | as outside the function bodies |
| `.msg` file | as its generated `_m.h` header; a new or removed `.msg` file selects all tests |
| NED file | the tests that used a type of the file; for a new type, also the tests that used a type with the same simple name; for `package.ned`, all types of the package; also the tests with their own program (`%testprog`), whose runs have no NED types |
| NED file that omnetpp cannot load: a syntax error, a type that another file declares too, a package that does not agree with the folder | all tests |
| ini file | the tests whose section chain has a changed section, also for a change of a key that opp_repl reads from a comment (`#expected-result`, `#abstract`, `#emulation`, `#bounded`); for a change of iteration variables, `repeat` or `constraint`, all tests of the ini file; the tests whose ini file includes the file |
| fingerprint store | the tests whose entry changed, without the timestamp |
| `.opp` file, only the pin of the statistical baseline moved | the tests whose `.sca` file differs between the two pins in the `statistics` checkout; all statistical tests if the checkout does not have both commits |
| a baseline entry of the trailer form (`trailer` instead of `ref`): a pin trailer in a commit message, or a new mark in the baseline repository | the tests whose baseline file differs between the baselines of the two ends of each diff, as `resolve_test_baseline` finds them without a fetch; all tests of the kind if a baseline is not known, for example if the checkout does not have a pin |
| `.opp` file | for other changed test parameters of a kind, all tests of that kind; for other changed fields, all tests. The fields of GitHub, the fields that only the selection reads (`ci_files`, `test_map_repository`, and `test_selection` of a kind), and the `recorded_with` switch of the fingerprint store select no test |
| build file: `Makefile` and `makefrag` in the root or in a C++ folder, `.oppbuildspec`, `.oppfeatures`, `.oppfeaturestate`, `.nedfolders`, `.nedexclusions` | all tests |
| CI file: a file in `.github/workflows/` or a path of `ci_files` of the project, when no kind names the files that start its CI jobs | all tests |
| CI file, when a kind names the files that start its CI jobs in `test_parameters[kind]["test_selection"]["ci_files"]` | all tests of each kind that uses the file, or a probe of the kind (see below), and all tests of each kind that names no files. A kind uses the files that it names, the CI files that their text names, and again the CI files that the text of such a file names: by the path from the root, an action also by its folder, and a file of the same folder also by its name. A line that starts with `#` names no file. A CI file that no kind uses selects no test |
| other file | the tests that read, examined or looked up the file; for a new or removed file, also the tests that listed its folder |

A kind with `"ci_probe": true` in `test_parameters[kind]["test_selection"]`
gets a probe instead of all its tests for a CI file that its CI jobs use: the
jobs run with at least one test, so each job does all its steps. If the other
rules select no test of the kind at the target, and the target has no test
that the map does not know, the probe selects the test of the map with the
shortest time; without a test in the map, all tests. A kind of all or nothing
(feature, validation) gets all its tests. Use the probe only for a kind whose
tests a full run decides before a change lands, for example the merge queue of
INET: a CI change that changes a result shows only in that run. The JSON
output gives the reason of the probe in `probe`.

The feature and validation tests have no records. A change of a C++, msg, NED,
ini or build file, or of a file that a run of the map used, selects all of them,
if a rule of the file applies. Other changes, for
example of comments, select none. A validation run with `--changes` runs all
validation tests or none.

Some tests run in release mode, which compiles code that the coverage build of
the map does not. A changed function whose name is in a release-only block, or
a changed file that such a block includes, also selects the runs of the block.

A C++ change that moves lines changes `__LINE__` below it. `__LINE__` goes only
into a failed assertion, some debug log lines and the names of static objects,
and no test may check a source line number (in INET, the rule
`TR-EXPECT-NO-LINE` and its gate). So a moved line selects no test.

These tests are always selected:

- a test that is not in the map, for example a new config or a new run number;
- a test whose run in the map did not end normally, also a run that a CPU-time
  limit stopped;
- a test that matches a regular expression in the list
  `test_parameters[kind]["test_selection"]["always"]` of the `.opp` file;
- all tests, if the environment differs from the map: the map comes from a tree
  with changes, the opp_repl or omnetpp commit differs in a file other than
  documentation, or the compiler or the enabled features differ;
- all chart tests, if the versions of matplotlib, numpy, pandas or scipy differ
  from the map: another version can draw another image.
  `--ignore-environment` gives a warning instead.

`--sample FRACTION` also selects this part of the run time of the runs of each
kind whose tests the selection does not give, with the rule V5. The time of a
run is its `elapsed` in the map. The sample takes random tests that the
selection does not give, one after the other, until the time of their runs
reaches this part. A test whose runs need more time than the rest of the part
does not go into the sample, also not as the first test. Then the sample also
takes each other test whose runs are all in the sample. A chart test has up to
2168 runs and 47 min: all tests of 5% of the runs were almost all charts, and
a sample by the number of runs took 100 of the 358 min of the chart map. A map
without times counts the runs, and there a test with more runs than the rest of
the part goes into the sample only as the first test. The seed is the target
commit, so all splits of a run get the same sample. The update of a map uses
the sample for check V5.

## Limits

- The speed tests write no records yet, so they all run.
- A moved `media` pin selects all chart tests of a folder with a changed image,
  not only the chart of that image.
- The support library of the opp tests selects all tests of its kind (rule H4,
  v1): its code is not in the build tables.
- The check whether a config is interactive also starts the simulation, so an
  interactive config, which the test skips, has a record. The run stops at its
  prompt for user input with an error, and the record ends normally.
- The selection is correct if the assumptions of section 4.4 of the plan
  (`plan/pending/test-selection.md`) are true: the tests are deterministic, the
  build mode does not change the path of the code (no undefined behavior), and
  each inline and template function has the same definition in all translation
  units.
- Some rules are wide, and one rule assumes something about the code. Each
  process runs the constructors of static objects when the library loads: the
  generated class descriptors, registered serializers and singletons. For a
  changed header, rule R4 does not take such a constructor or destructor, which
  every run uses, for a reason to select all tests; the shortest run tests it.
  The shortest run is the run with exit code 0 whose tests need the least time
  (the sum of `elapsed` of the runs of all tests that hold it), and of the runs
  with the same time, the run with the fewest events. A chart test holds all
  simulations that its chart reads, so the run with the fewest events can
  belong to charts with 1555 runs.
  "Every run" here means every run that ended normally: a run that did not, for
  example a packetdrill test without inet-gpl, has no profile, and rule 4.3
  selects it.
  The assumption: a run sees a change of such a function only through the
  state of its object, which the run reads with another function that R4 sees.
  The writer of the map marks such a function from its mangled name. The
  demangled name cannot show it: `A::A()` can also be the function `A()` of the
  namespace `A`.
  It fails for such a constructor that writes a value of the changed header
  into a registry of another translation unit. The checks V4 and V5 measure
  the misses. A function of all runs that is not a constructor or destructor,
  for example a registry function, still selects all tests.
- A run that does not end normally (no profile except for an unsupported run,
  no section chain, no NED types except for the run of a `%testprog` test with
  exit code 0, or a CPU-time or real-time limit stopped it) has `normal_end` false in
  `runs.json`, and the selection always selects it. A run that ends with an
  error, for example one that a test expects, ends normally: it stops at the
  same point each time, and the process writes its profile when it exits. A
  crash writes no profile.
- A lookup of a name that failed (a NED type, a class, a parameter) is not in
  the record. A change that adds the name can change the result of the run, but
  the change is in code or NED that the run did not use. Check V4 of the full
  runs finds such a miss.
- The file trace sees the calls of the C library that it replaces. A program
  that makes system calls directly is not traced.
- The NED type table does not see the NED lookups that failed in a run.
