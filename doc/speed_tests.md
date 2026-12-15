# Speed Tests

Speed tests detect performance regressions by measuring CPU instruction
counts and comparing them against stored baseline values.  The project is
built in `profile` mode and the baseline is kept in the `speed_store` JSON
file configured via the project parameter.

## Prerequisites

Speed tests measure hardware CPU instruction counts using Linux performance
counters.  This requires:

- **Linux** — hardware performance counters are accessed via the
  `perf_event_open` system call, which is Linux-specific.
- **A CPU with counters** — a virtual machine has the counters only if its
  hypervisor gives it a virtual performance monitoring unit.  The runners of
  GitHub do not have them.
- **`perf_event_paranoid` sysctl** — the kernel must allow unprivileged access
  to performance counters.  Check the current setting with
  `cat /proc/sys/kernel/perf_event_paranoid`; a value of `2` or lower is
  needed, because the measurement counts only user-space instructions (see
  `man perf_event_open`).  Some distributions, for example Ubuntu, have a higher
  default.  To lower it temporarily: `sudo sysctl kernel.perf_event_paranoid=1`.
- **The INET library** — the `--measure-cpu-usage=true` simulation flag, which
  speed tests set automatically, is an option of the INET Framework
  (`SimulationCpuUsageMeasurer`), not of OMNeT++.  A project that does not load
  INET must register the option itself, and print the line
  `Simulation CPU usage: elapsedTime = ..., numCycles = ..., numInstructions = ...`.
- **OMNeT++ `profile` build mode** — the project must be buildable in
  `profile` mode, the default of the speed tests.  Another mode can be selected
  with the `mode` parameter; the baseline must come from the same mode.

If the counters are not available, each simulation stops with the error
`Cannot open cycles counter`.

### Containers

A container uses the kernel of its host, so two settings are necessary outside
the container:

- **On the host**: set `perf_event_paranoid`.  `/proc/sys` is read-only in the
  container.
- **At the start of the container**: permit the `perf_event_open` system call.
  The default seccomp profile blocks it.

The safest way is a copy of the default seccomp profile that also permits
`perf_event_open`:

```bash
podman run --security-opt seccomp=seccomp-perf.json ...
```

With rootless podman, `--security-opt seccomp=unconfined` also works, but it
permits all system calls, and `--cap-add=PERFMON` alone does not work.

## Python API

### Storing baseline measurements

Before running speed tests a baseline must be established:

```python
update_speed_test_results(simulation_project=inet_project)
```

The update runs every matching simulation in `profile` mode at elevated
priority (`nice -10`) with all recording disabled, then stores the measured
values in the speed store.  A project can select another mode for the test and
the update in the `.opp` file:
`test_parameters={"speed": {"defaults": {"mode": "release"}}}`.

### Running speed tests

```python
r = run_speed_tests(simulation_project=inet_project)

# Filter to specific simulations
run_speed_tests(simulation_project=inet_project,
                working_directory_filter="showcases")
```

### Understanding the test result

`run_speed_tests()` returns a `MultipleTestTaskResults` object.  Each element
in `r.results` is a `SimulationTestTaskResult` with:

- **`result`** — `"PASS"`, `"FAIL"`, `"SKIP"`, `"ERROR"`, or `"CANCEL"`
- **`reason`** — on `PASS` and `FAIL`, the difference from the baseline as a percentage, where a positive number means more instructions; on `FAIL` also the limit and the two numbers; on `ERROR`, for example that the store has no measurement of the run
- **`relative_error`** — the same difference as a number, for example 0.05 for 5 % more instructions; `None` without a measurement or a stored number

A test **fails** when the relative difference between the measured and the
stored CPU instruction count exceeds the limit `max_relative_error` (default
0.1, which is 10 %):

```python
r0 = r.results[0]
print(r0.result)   # "PASS" or "FAIL"
print(r0.reason)   # e.g. "CPU instructions +23.46 %, limit 10 %: 1234567, baseline 1000000"
```

The summary of several tests also shows how the complete suite changed:

```
222 TOTAL, 188 PASS, 34 FAIL (unexpected) in 45.518, CPU instructions +1.13 % (geometric mean), +1.56 % (total)
```

- **geometric mean** (`r.mean_relative_error`) — the geometric mean of the ratios of the measured
  and the stored numbers.  Each test has the same weight, so this is the main number.  It can show
  a change of many simulations that is below the limit of each test.
- **total** (`r.total_relative_error`) — the difference of the sums.  The long simulations decide it.

The two numbers leave out a test that has no measurement or no stored number.  The summary then also
says how many tests were measured.  The numbers have no effect on the result of the tests.

Re-running and filtering works like other test types:

```python
r.get_fail_results().rerun()
```

A project can set its own limit in the `defaults` of its speed tests in the
`.opp` file, for example `"max_relative_error": 0.03`.  The test and the update
both use it.

### Understanding the update result

Each `SpeedUpdateTaskResult` carries:

- **`result`** — one of:
  - `"KEEP"` — the new measurement is within the limit of the stored value, and the stored entry does not change
  - `"INSERT"` — no previous entry existed; a new baseline was stored
  - `"UPDATE"` — the stored value was replaced because the difference exceeded the limit
  - `"ERROR"` — the simulation failed, and the stored entry does not change

To record all values again, for example after a change of the compiler, remove
the entries of the store before the update.

### The speed measurement store

The speed store is a JSON file (path set by the `speed_store` project
parameter).  Each entry records:

- **`working_directory`**, **`ini_file`**, **`config`**, **`run_number`** — identify the simulation run
- **`sim_time_limit`** — the simulation time limit used
- **`elapsed_wall_time`** — wall-clock time of the measurement run
- **`elapsed_cpu_time`** — CPU time consumed
- **`num_cpu_cycles`** — hardware CPU cycle count
- **`num_cpu_instructions`** — hardware CPU instruction count (the primary metric)
- **`test_result`** — expected outcome (usually `"PASS"`)
- **`timestamp`** — when the entry was last written

You can query the store directly:

```python
store = get_speed_measurement_store(inet_project)

entry = store.find_entry(working_directory="examples/ethernet/lans",
                         config="General", run_number=0)

entries = store.filter_entries(config=None, run_number=None,
                               sim_time_limit=None)
```

After direct modifications, call `store.write()` to persist the changes.

## Command Line

```bash
opp_update_speed_test_results --load "/home/user/workspace/inet/inet.opp" -p inet
opp_run_speed_tests --load "/home/user/workspace/inet/inet.opp" -p inet
```

With `--result-file results.json`, the test also writes the measured and the
stored number of instructions of each run, as `num_cpu_instructions` and
`expected_num_cpu_instructions`, with `relative_error` and the limit
`max_relative_error`.  The complete run has `mean_relative_error` and
`total_relative_error`.

## Repeatable Measurements

It is difficult to make speed measurements that are repeatable.  Before you
optimize, make sure that the measurement gives the same result again.  If it
does not, you cannot know if an optimization is right or wrong.

### The number of instructions, the cycles and the CPU time

The speed store has three numbers for each simulation.  They are not equally
repeatable.  Two measurements of the 212 showcase simulations of INET, in
release mode, with 32 simulations at the same time on 32 CPUs, and without any
of the settings below, gave these differences:

| Number | Median | Largest | Simulations with more than 10 % |
|---|---|---|---|
| CPU instructions | 0.000 % | 0.07 % | 0 |
| CPU cycles | 5.6 % | 54 % | 58 |
| CPU time | 5.5 % | 52 % | 62 |

Therefore the speed tests compare only the number of instructions.  This number
does not depend on the load, the frequency or the temperature of the CPU.  But
it also does not show everything: a change that causes more cache misses makes
the simulation slower, and the number of instructions stays the same.  Use the
cycles or the CPU time to see such an effect, with the rules for them below.

### Rules for each measurement

1. **Fix the environment.**  Use the same hardware and software for the
   baseline and for the test.  Change only one thing at a time, and compare the
   results.  A different compiler, C++ library or OMNeT++ version changes the
   number of instructions.
2. **Use the correct compiler optimization.**  The flags have a very large
   effect on the speed.  Code with `-O0` is several times slower than code with
   `-O3`.
3. **Measure only the target part.**  The standard `time` utility measures the
   complete process, with the startup and the load of the NED files.  The speed
   tests measure from the network initialization to the end of the network
   finish.
4. **Disable all output.**  The standard output and the result files make a
   simulation much slower, and usually they are not the target of the
   measurement.  The speed tests disable both.
5. **Disable unnecessary features and self checks.**  A feature can link more
   libraries, and these can have an effect on the speed.  For example, a program
   that uses threads uses atomic operations for the reference counter of
   `std::shared_ptr`.

### Rules for the CPU time and the cycles

These rules are not necessary for the number of instructions.

1. **Measure the CPU time, not the wall clock time.**  The wall clock time also
   depends on the other work of the operating system.  The CPU time has two
   parts: the user time, and the system time in the kernel.
2. **Calculate the mean.**  Repeat the same simulation several times, ignore the
   outliers, and calculate the mean of the others.
3. **Increase the process priority.**  This decreases the number of context
   switches.  The speed tests start the simulations with `nice -n -10`.  Without
   the right to do this, `nice` prints a warning, and the simulation runs with
   the normal priority.
4. **Use one CPU.**  Simulations that run at the same time share the caches, the
   memory and the power of the processor.  Run the tests with `--no-concurrent`.
5. **Set the CPU affinity.**  Bind the process to one CPU, for example with
   `taskset -c 0`.
6. **Isolate the CPUs.**  Reserve CPUs for the measurement with the kernel
   parameters, for example in the GRUB configuration:
   `GRUB_CMDLINE_LINUX="isolcpus=14,15 nohz_full=14,15 rcu_nocbs=14,15"`.
7. **Disable the frequency scaling and the power management.**  On an Intel CPU,
   for example:

   ```bash
   sudo pstate-frequency -S --turbo off  # turn off the turbo frequencies
   sudo pstate-frequency -S --min 100    # set the CPUs to 100 % of the base frequency
   sudo pstate-frequency -S --max 100
   pstate-frequency -G                   # check the settings
   cpufreq-info                          # check the actual frequencies of the CPUs
   ```
8. **Prevent thermal throttling.**  Monitor the CPU temperature and use enough
   cooling.
9. **Minimize the interrupts.**  An interrupt or a context switch also clears
   parts of the CPU caches, and this increases the CPU time.  A real-time kernel
   can make the scheduling more deterministic.
10. **Warm up the caches.**  Do a first run and do not count it.
11. **Know the resolution of the clock.**  A short simulation needs a clock with
    a high resolution, for example
    `clock_gettime(CLOCK_PROCESS_CPUTIME_ID, ...)`, which the measurement uses.

### Tools and files

These command-line tools help to examine a measurement: `time`, `perf` (context
switches, CPU migrations, cycles, instructions), `taskset`, `mpstat`, `lscpu`
and `cpufreq-info`.

These files show the settings of the system:

```bash
cat /proc/cmdline
cat /proc/interrupts
cat /proc/irq/*/smp_affinity
grep Cpus_allowed_list /proc/self/status
cat /proc/sys/kernel/perf_event_paranoid
cat /sys/devices/system/cpu/smt/control
cat /sys/devices/system/cpu/intel_pstate/no_turbo
cat /sys/devices/system/cpu/cpu14/cpufreq/scaling_max_freq
cat /sys/devices/system/cpu/cpu14/cpufreq/scaling_cur_freq
cat /sys/devices/system/cpu/cpu14/cpufreq/scaling_governor
```
