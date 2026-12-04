# Coverage report: branches of assertions and log statements do not count

## Problem

The INET coverage report counts the branch of each `ASSERT` condition. The
`ASSERT` macro of OMNeT++ expands to `(expr) ? 0 : throw ...`, and llvm-cov
puts the branch of `expr` on the line of the `ASSERT`. A test that passes never
takes the `throw` side, so the report shows each `ASSERT` as a half-covered
branch. The `EV` log macros expand to `!(log predicate) ? dummyStream :
cLogProxy(...)`. Their branch only shows if logging was on or off in a run.

Values of the 2026-11-30 report (INET 505449eb35, 104844 branches, 58.4 %):

| Branches on lines of | Branches | Branch coverage without them |
| --- | --- | --- |
| `ASSERT`, `ASSERT2` | 3148 | 58.9 % |
| `EV`, `EV_INFO` and the other log macros | 14756 | 60.5 % |
| both | 17904 | 61.3 % |

`llvm-cov export -format=lcov -skip-expansions` keeps these branches (checked
with clang 21 on a small program), so only the source text can find them.

## Design

- A new key `exclude_branches` in the `report` aspect of the `coverage` test
  parameters: a list of regular expressions. A branch does not count if its
  line belongs to a statement that starts at a match: from the match to the
  first `;` outside brackets. Comments and string literals do not match and do
  not end a statement.
- `coverage_report()` removes these branches after it reads the lcov files,
  before the summary and the merged `coverage.lcov`. The HTML of `genhtml`, the
  summary and the history line thus agree.
- The filter works on lines, because an lcov branch has no column. A real
  branch on the same line also goes, for example the `if` of
  `if (x) ASSERT(y);`. INET has 5 such `ASSERT` lines and 33 such `EV` lines.
- The user chose both `ASSERT` and `EV` (2026-12-04).

## Steps

1. [x] opp_repl: `exclude_branches` in `opp_repl/test/coverage.py`, its self
   test, the coverage guide, and the patterns in `opp_repl/opp/inet.opp`.
   The patterns are `\bASSERT2?\s*\(` and
   `\bEV(_(FATAL|ERROR|WARN|INFO|DETAIL|DEBUG|TRACE))?(_C)?\b`. The `\b` at
   the end keeps out `EV_FIELD`, `EV_BOLD` and the other style macros of
   `INETDefs.h`, which are not log statements. A record without branches
   needs no source file, so a missing source gives a warning only if it has
   branches.
2. [x] Check the filter on the lcov file of the 2026-11-30 report. Result:
   86992 branches instead of 104844, 61.3 % (+2.89 points); lines and
   functions do not change. The filter needs 0.8 s. `genhtml` of lcov 2.0-1
   (the CI version) gives the same 61.3 % (53287 of 86992), and line 26 of
   `RecipientBlockAckAgreement.cc` has no branch marker. 113 removed lines
   do not hold the macro: all are continuation lines of `EV` statements.
3. [x] INET: the patterns in `inet.opp`: commit 81da5088d0 on
   `topic/coverage-exclude-branches` (worktree
   `inet-coverage-exclude-branches`), on master 545294c38a. The text is the
   same as in `opp_repl/opp/inet.opp`. `opp_coverage_report --load` of that
   worktree gives 61.29 % on the 2026-11-30 lcov file (the sources of the
   newer master move some lines). `check-commits.sh` and
   `check-classification.sh` pass; the 278 opp_repl self tests pass.
4. [x] Land: opp_repl 19057db and 6444999 pushed to `main` and `github_ci`
   on 2026-12-04. INET pull request #1578 passed its checks, went into the
   merge queue at 13:02 UTC and landed at 13:27 UTC as 7051ad614b; all runs
   of its merge group passed. The first report with the filter is the weekly
   run of 2026-12-06.
