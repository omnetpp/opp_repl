# R6 v4: an `#include <...>` of a header that the translation unit includes already

Branch `topic/r6-v4`, worktree `opp_repl-r6-v4`. The user approved R6 v4 and the check of the
`bin/` wrappers on 2026-12-05.

## 1. The problem

INET commit 603f390519 added `#include <limits>` to `TcpConnectionUtil.cc`. Rule R6 selects all
runs for it. R6 v3 lets an `#include` through only if it is `#include "..."` of a header that the
translation unit includes already (the `included_by` of the header in the map). The map records only
the project headers of each translation unit: the `.d` files of `-MMD` do not list system headers.
`clang++ -H` shows that the old `TcpConnectionUtil.cc` included `<limits>` already, at depth 9. The
include guard makes the new line empty.

## 2. Facts

- omnetpp's `Makefile.inc` gives `CXX = ccache clang++` and `CXXFLAGS = -std=c++17`
  (`MakefileIncConfig.cxx`, `.cxxflags`). The compile rule of a project is
  `$(CXX) -c $(CXXFLAGS) $(COPTS) -o $@ $<` in the C++ folder. The Makefile writes `COPTS` to
  `$O/.last-copts`, with `-MMD -MP -MF .d` in it.
- Other dependency options in the build are not a good source. A change of `COPTS` builds all objects
  again. ccache gives the old `.d` file on a cache hit, so an option from the environment has no
  effect on such a file.
- `clang++ <CXXFLAGS> <COPTS without -MMD, -MP and -MF> -M <file>` gives all headers of a
  translation unit, also the system headers. In the INET checkout, 256 translation units need 1.0 s
  with 32 processes; all 1721 need about 7 s. The largest one has 364 headers in `/usr`. The paths
  are not normal (`/usr/lib/gcc/x86_64-linux-gnu/15/../../../../include/c++/15/limits`).
- The search order of `#include <...>` (`clang++ ... -E -v`): `/usr/include/python3.14`, `.`, the
  omnetpp `include`, the libstdc++ folders (`c++/15`, `x86_64-linux-gnu/c++/15`, `c++/15/backward`),
  the clang `include`, `/usr/local/include`, `/usr/include/x86_64-linux-gnu`, `/usr/include`.
  libstdc++ has its own `stdlib.h` before `/usr/include/stdlib.h`, so a match of the end of a path
  is wrong for `<stdlib.h>`: a file that includes only `<cstdlib>` has the second, not the first.
- `get_top_level_items` gives `#include <sys/types.h>` as the tokens `#`, `include`, `<`, `sys`,
  `/`, `types`, `.`, `h`, `>`.

## 3. Design

- **Build tables.** A new table `system_includes`, made after the coverage build from the same
  options:
  - for each C++ folder: the search folders of `#include <...>` (`-E -v`), and for each translation
    unit its headers (`-M`), as real paths;
  - `headers`: the sorted headers outside the project;
  - `units`: the bit set of `headers` of each translation unit, in hex;
  - `names`: for each C++ folder, the name of each `#include <name>` that resolves to a header of a
    translation unit. For each header H and each search folder D that holds it, the name is the path
    of H relative to D. The first search folder that has a file of that name gives the file Q. The
    name gets Q only if Q is H. A project header gets its project path, another header its index in
    `headers`.
  - A translation unit whose `-M` fails has no entry. A C++ folder without `.last-copts` (another
    build engine) has no entry.
- **Map.** The file `system-includes.json`, one of `TEST_MAP_TOP_LEVEL_FILES`. `show.py` uses that
  list.
- **Selection (R6 v4).** An added `#include <name>` is included already if `names` of the folder
  of the file gives Q, and Q is in the translation unit at side A: for a project path, the
  `included_by` of Q holds the file; for an index, the bit set of the file holds it. Else R6
  applies, as before. A map without the file gives R6, as before.
- The assumptions of v3 stay: the include guard makes the line empty, and the line does not change
  what the header defines at its new position.

## 4. Steps

- [x] **0. The check of the `bin/` wrappers.** A self test: each entry point of `pyproject.toml`
  has a wrapper in `bin/` that calls the same function, and each thin Python wrapper in `bin/` is an
  entry point. The module goes into the list of `opp_repl_self_test`.
  Done: `opp_repl/test/self/test_bin_scripts.py`. A thin wrapper is a Python script with at most
  6 lines of code that imports from `opp_repl`; `opp_sandbox` (bash) and `opp_summarize_changes`
  (116 lines) are commands of their own. A copy without `bin/opp_select_tests` and with a new
  wrapper `opp_foo` fails both tests. opp_repl has no CI job for the self tests; they run with
  `opp_repl_self_test`.
- [x] **1. Build tables.** `make_system_include_table()` in `build.py`, called by
  `make_test_map_build_tables()`. Self tests with a fake tree: a header in two search folders, a name
  that a folder before them shadows, the `-M` text and the `-v` text.
  Done: `remove_dependency_options()`, `read_include_search_folders()`, `read_make_rule_files()`,
  `get_include_names()` and `make_system_include_table()`; the build tables have the key
  `system_includes` (None without a table). The pass leaves out a leading `ccache` and the `.c`
  files: the Makefile of INET has a rule only for `.cc`. One self test runs the real compiler
  (`clang++` or `g++`) on a fake tree with an `-isystem` folder outside the project.
- [x] **2. Map.** `system-includes.json` in `write_test_map()`, and the list of the top-level files.
  Done: the writer writes the file only if the build tables have the table, with `indent=1`, so that
  each header, unit and name is on its own line of a git diff. `show.py` now takes its list of
  tables from `TEST_MAP_TOP_LEVEL_FILES`.
- [x] **3. Selection.** R6 v4 in `_is_included_already()` with `TestMap.get_system_includes()`. Self
  tests: an included header gives no R6; a shadowed name gives R6; a map without the table gives R6;
  a project header through `<...>`.
  Done: `TestMap.get_system_includes()` and `TestMap.is_included_by()`; `_is_included_already()`
  gives `#include <name>` (more than 4 tokens, `<` first and `>` last) to the table. The test covers
  `<limits>` that a.cc includes, `<stdlib.h>` that resolves to the libstdc++ header that only b.cc
  includes, `<vector>` without a name, `<sub/c.h>` of the project, and a map without the table.
- [x] **4. Check in INET.** A release build at the map commit 50d7d3655e. Make the table from that
  build, put it into the statistical map of CI, and select for an added `#include <...>` that the
  file includes already and for one that it does not. Measure the time of the pass and the size of
  the table.
  Done in a detached INET worktree `inet-r6-v4-check` at 50d7d3655e, release build with
  omnetpp-6.x. The maps of CI use the coverage build; its options differ in `-O`, `NDEBUG` and the
  coverage options.
  - The pass: 1720 translation units, none failed; 568 headers outside the project, 4599 names.
    25.7 s on 32 cores, 168 s of CPU time (about 45 s on 4 cores). Two passes gave the same table.
  - `system-includes.json`: 830 KB, 58 KB with gzip; the whole map has 59 MB.
  - The selection with the statistical map of CI (944 runs) and a line after the includes of
    `UdpSink.cc`:

    | Added line | Map without the table | Map with the table |
    |---|---|---|
    | `#include <limits>` | all (R6) | 0 of 944 |
    | `#include <regex>` | all (R6) | all (R6) |
    | `#include <stdlib.h>` | all (R6) | all (R6): the `stdlib.h` of libstdc++ is not in the unit |

  - `clang++ -E -P` of `UdpSink.cc` with and without `#include <limits>`: only `__LINE__` differs,
    in 4 lines (the line numbers of `EV` and the names that `Define_Module` makes). The selection
    takes a shift of lines as no change already.
  - `<limits>` is in 1715 of the 1720 units, `<regex>` in 2.
  - Without a clone of the statistical baselines, E2 selects all tests after R6 v4; the check
    used a local clone with `origin` on GitHub and `opp_checkout_test_baselines statistical`.
  - The CI: a scheduled full map run takes the head of `github_ci`, and the updates keep the
    opp_repl commit of their map. So the maps of CI get the table at the first full map run after
    a push of `github_ci`.
- [x] **5. Documents.** `doc/test_map.md` (the build tables, the layout of the map, R6). R6 v4 in
  section 5.1 and in the steps of `test-selection.md`.
- [x] **6. After the push.** The Limits line of the Claude doc "Test map commands of opp_repl" and
  of the chat message for the colleagues, when a full map of CI has `system-includes.json`.
  Done on 2026-12-07. `main` and `github_ci` were pushed on 2026-12-05 (6f4ea05). The scheduled full
  maps of 2026-12-06 (statistical run 47641103055 and chart run 47645213710, INET 7711e0784a) and the
  weekly map (run 47710819954, INET f3fad51f97) have the table: 1760 translation units, 784 headers
  outside the project, 4927 names, 959 KB. The newest maps of the other kinds (fingerprint, protocol,
  module, packet, queueing, unit; INET f3fad51f97) have it too. In these three full maps,
  `UdpSink.cc` and `TcpConnectionUtil.cc` include `<limits>`, but not `<regex>` and `<stdlib.h>`, as
  in step 4.

## 5. Decisions

- **D1.** A preprocessor pass after the build, not other dependency options in the build (section 2).
- **D2.** The map resolves each name on the machine of the map (`names`), not by the end of a path.
