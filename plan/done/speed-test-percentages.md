# Percentages in the report of the speed tests

> **Status:** done · **Owner:** opp_repl, and one step of the speed workflow of INET

## Why

The report of a speed test gives two long numbers for a FAIL and no number for a PASS. So a reader
cannot see how large a change is, and cannot see a change of all simulations that is below the limit
of each test. The nightly runs of INET in December 2026 show both cases:

| Run | PASS / FAIL | Geometric mean | Total | Smallest / largest test |
|---|---|---|---|---|
| 12-09 | 222 / 0 | +0.92 % | +1.28 % | -2.28 / +2.25 % |
| 12-14 | 188 / 34 | +1.13 % | +1.56 % | -35.01 / +59.78 % |

On 12-09, 171 of the 222 tests were more than 0.5 % slower, and all of them passed. The noise is
much smaller: two nights with the same commit differ by 0.02 % or less for each test.

## Design

- The **relative error** of a test is `(measured - stored) / stored`. It has a sign: a positive
  number means more instructions than the baseline. The name follows the parameter
  `max_relative_error`.
- The suite has two numbers. The **mean** is the geometric mean of the ratios, in which each test has
  the same weight. It is the main number. The **total** compares the sums, so the long simulations
  decide it: one simulation of INET has 16 % of the sum.
- A test without a measurement or without a stored number has no relative error. The suite numbers
  leave it out, and the summary then says how many tests the numbers are of.
- The percentages change only the report. The verdict of each test stays the same.

## Steps

- [x] 1. opp_repl: the percentage of each test, also of a PASS, and of the suite, in the text output
  and in the result file; self tests and `doc/`.
- [x] 2. INET: the summary page of the GitHub run shows the suite numbers and a table of the failed
  tests, with the largest change first. It reads the new fields of the result file, so step 1 must be
  on the branch `github_ci` first.

## Checks

- The measured and the stored numbers of the INET runs of 12-09 and 12-14, put through
  `run_speed_tests()` with stub simulations, give the same verdict for each test as on GitHub, and
  the percentages of the table above.
- The step of the workflow ran locally in a fresh workspace, also without a result file and with
  tests that have no measurement.
- No real simulation ran for this change: the local kernel did not permit the instruction counter
  (`perf_event_paranoid` 4). The first nightly run after the landing is the first complete check.

## Not in this plan

A limit for the suite. `update_speed_test_results()` keeps each stored number that is within
`max_relative_error`, so it could not accept a shift of the suite such as the one of 12-09. The update
must change before such a limit is useful.
