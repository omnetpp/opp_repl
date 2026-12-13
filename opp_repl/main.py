import argparse
import glob
import importlib.util
import inspect
import json
import logging
import socket
import sys

from opp_repl.simulation.build import *
from opp_repl.simulation.project import *
from opp_repl.simulation.task import *
from opp_repl.test import *

if importlib.util.find_spec("dask"):
    from opp_repl.common.cluster import *

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

def _positive_int(text):
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"not a positive integer: {text!r}")
    return value

def _add_jobs_argument(parser):
    parser.add_argument("-j", "--jobs", type=_positive_int, default=None, metavar="N", help="run at most N jobs at the same time: tasks such as simulations and tests, and the jobs of make (default: the number of CPUs)")

def apply_jobs_argument(kwargs):
    """Sets the number of jobs of the process (:py:func:`set_num_jobs`) from the ``-j`` option of a command, and removes the option from *kwargs*."""
    jobs = kwargs.pop("jobs", None)
    if jobs is not None:
        set_num_jobs(jobs)

def apply_store_argument(kwargs, simulation_project):
    """
    Makes the files of the ``--store`` option of a fingerprint test or update the fingerprint store of the project,
    and removes the option from *kwargs*. A command is one process, so the files replace the store of the project for
    this command only. A relative path is relative to the current folder.
    """
    store = kwargs.pop("store", None)
    if store is not None:
        if kwargs.get("changes"):
            raise ValueError("--store cannot be used with --changes: the change-based test selection reads the store of the project")
        simulation_project.fingerprint_store = [os.path.abspath(path) for path in store]

def parse_run_tasks_arguments(task_name, extra_args_fn=None):
    description = "Runs all " + task_name + " concurrently in the enclosing project, recursively from the current working directory, as separate processes on localhost."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project to use (auto-detected from the working directory if not specified)")
    parser.add_argument("-m", "--mode", choices=["debug", "release", "coverage", "sanitize", "profile"], help="build mode of the simulation binaries (debug, release, coverage, sanitize, or profile)")
    parser.add_argument("--build", action="store_true", help="build the simulation executable before running (default: enabled)")
    parser.add_argument("--no-build", dest="build", action="store_false")
    parser.add_argument("--concurrent", action="store_true", help="run tasks in parallel for faster execution (default: enabled)")
    parser.add_argument("--no-concurrent", dest="concurrent", action="store_false")
    _add_jobs_argument(parser)
    parser.add_argument("--dry-run", action="store_true", help="show what would be done without actually running anything")
    parser.add_argument("--no-dry-run", dest="dry_run", action="store_false")
    parser.add_argument("-u", "--user-interface", choices=["Cmdenv", "Qtenv"], default="Cmdenv", help="simulation user interface: Cmdenv for command line, Qtenv for graphical; overrides the value from the INI file (default: Cmdenv)")
    parser.add_argument("-t", "--sim-time-limit", default=None, help="maximum simulation time to run, overrides the value from the INI file (e.g. 10s, 1h)")
    parser.add_argument("-T", "--cpu-time-limit", default=None, help="maximum CPU time allowed per simulation (e.g. 300s)")
    parser.add_argument("-f", "--filter", default=None, help="only include simulations matching this regular expression (applies to working directory, INI file, and config name)")
    parser.add_argument("--exclude-filter", default=None, help="exclude simulations matching this regular expression")
    parser.add_argument("-w", "--working-directory-filter", default=None, help="only include simulations from directories matching this regular expression")
    parser.add_argument("--exclude-working-directory-filter", default=None, help="exclude simulations from directories matching this regular expression")
    parser.add_argument("-i", "--ini-file-filter", default=None, help="only include simulations from INI files matching this regular expression")
    parser.add_argument("--exclude-ini-file-filter", default=None, help="exclude simulations from INI files matching this regular expression")
    parser.add_argument("-c", "--config-filter", default=None, help="only include simulations with config names matching this regular expression")
    parser.add_argument("--exclude-config-filter", default=None, help="exclude simulations with config names matching this regular expression")
    parser.add_argument("-r", "--run-number-filter", default=None, help="only include the specified run numbers (e.g. 0, 0..3, 0,2,4)")
    parser.add_argument("--exclude-run-number-filter", default=None, help="exclude the specified run numbers")
    parser.add_argument("--split-count", type=int, default=None, help="divide the tasks into this many slices and run only one of them, for example to spread a long test over several CI machines; use with --split-index")
    parser.add_argument("--split-index", type=int, default=None, help="the slice to run, from 0 to --split-count minus 1; with the run times of a test map the slices are balanced by time, else the slice holds every N-th task from this index")
    parser.add_argument("--split-used", type=int, default=None, help="the number of slices that hold tasks, as opp_select_tests --split-count gives it (splits.used); with the run times of a test map, the tasks go into this many slices, and a slice from this number on runs no task")
    parser.add_argument("--scheduler", choices=["process", "thread", "cluster"], default="thread", help="how to run concurrent tasks: thread (default), process, or cluster for distributed execution")
    parser.add_argument("--simulation-runner", choices=["subprocess", "inprocess"], default="subprocess", help="how to run each simulation: subprocess (default) or inprocess for running within the Python process")
    parser.add_argument("--hosts", default="localhost", help="comma-separated list of hostnames for cluster execution (default: localhost)")
    parser.add_argument("-x", "--nix-shell", default=None, help="name of the Nix shell environment to use on remote cluster nodes")
    parser.add_argument("-b", "--build-engine", choices=["makefile", "task"], default="makefile", help="build engine: makefile uses opp_makemake-generated Makefiles, task uses the built-in task system (default: makefile)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages from external commands such as simulations and build tools (default: WARN)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("--handle-exception", action="store_true", help="display errors as short messages (default: enabled)")
    parser.add_argument("--no-handle-exception", dest="handle_exception", action="store_false")
    parser.add_argument("--result-file", default=None, help="write JSON result to this file; use '-' for stdout (after the text output)")
    parser.add_argument("--keep-output", choices=["unexpected", "all", "none"], default=None, help="which runs keep their output files, such as the work folder of an opp test: unexpected keeps them only when the result is not the expected result (default), all always keeps them, none always removes them")
    parser.add_argument("--changes", default=None, help="run only the tests whose outcome this change can change, from the test map of the change-based test selection: worktree (the working tree against HEAD), a commit, a range rev1..rev2 or rev1...rev2 (rev2 can be worktree), or a patch file; a kind of test that the map does not hold runs all its tests")
    parser.add_argument("--test-map", default=None, metavar="FOLDER", help="the folder of the test map for --changes (default: coverage/test-map/map in the project root)")
    parser.add_argument("--ignore-environment", action="store_true", help="with --changes: give a warning instead of selecting all tests when the environment differs from the map (the omnetpp or opp_repl commit, the compiler, the features)")
    parser.add_argument("--sample", type=float, default=None, metavar="FRACTION", help="with --changes: also run this part of the run time of the runs whose tests the selection does not give, chosen test by test at random with the target commit as the seed (check V5 of an update of the test map)")
    parser.set_defaults(concurrent=True, build=True, dry_run=False, handle_exception=True)
    if extra_args_fn is not None:
        extra_args_fn(parser)
    return parser.parse_args(sys.argv[1:])

def process_run_tasks_arguments(args):
    logging.getLogger("distributed.deploy.ssh").setLevel(args.log_level)
    if args.load:
        for opp_file in args.load:
            load_opp_file(opp_file)
    else:
        for opp_file in find_opp_files():
            load_opp_file(opp_file)
    simulation_project = determine_default_simulation_project(name=args.simulation_project)
    kwargs = {k: v for k, v in vars(args).items() if v is not None}
    kwargs.pop("load", None)
    kwargs.pop("result_file", None)
    kwargs["simulation_project"] = simulation_project
    apply_jobs_argument(kwargs)
    apply_store_argument(kwargs, simulation_project)
    has_filter_kwarg = False
    for k in kwargs.keys():
        has_filter_kwarg = has_filter_kwarg or k.endswith("filter")
    if not has_filter_kwarg and not args.simulation_project:
        kwargs["working_directory_filter"] = os.path.relpath(os.getcwd(), os.path.realpath(simulation_project.get_full_path(".")))
    if "working_directory_filter" in kwargs:
        kwargs["working_directory_filter"] = re.sub(r"(.*)/$", "\\1", kwargs["working_directory_filter"])
    if args.simulation_runner == "inprocess":
        import omnetpp.cffi
    del kwargs["hosts"]
    if args.hosts != "localhost" and args.hosts != socket.gethostname():
        worker_hostnames = args.hosts.split(",")
        scheduler_hostname = worker_hostnames[0]
        simulation_project.copy_binary_simulation_distribution_to_cluster(worker_hostnames)
        cluster = SSHCluster(scheduler_hostname, worker_hostnames, nix_shell=args.nix_shell)
        cluster.start()
        kwargs["scheduler"] = "cluster"
        kwargs["cluster"] = cluster
    return kwargs

def run_tasks_main(main_function, task_name, extra_args_fn=None):
    try:
        args = parse_run_tasks_arguments(task_name, extra_args_fn=extra_args_fn)
        initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
        _logger.debug(f"Processing command line arguments: {args}")
        kwargs = process_run_tasks_arguments(args)
        parameters = inspect.signature(main_function).parameters
        if "changes" not in parameters:
            if kwargs.get("changes"):
                _logger.warning(f"The test selection does not hold the {task_name} yet, so all of them run")
            for name in ("changes", "test_map", "ignore_environment"):
                kwargs.pop(name, None)
        if "sample" not in parameters:
            kwargs.pop("sample", None)
        _logger.debug(f"Calling main function with: {kwargs}")
        result = main_function(**kwargs)
        _logger.debug(f"Main function returned: {result}")
        if args.result_file:
            # None: the test selection selected no test (a kind that runs all or none)
            result_dict = result.to_dict() if result is not None else None
            if args.result_file == "-":
                print(json.dumps(result_dict, default=str))
            else:
                with open(args.result_file, "w") as f:
                    json.dump(result_dict, f, default=str)
        sys.exit(0 if (result is None or result.is_all_results_expected()) else 1)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def run_simulations_main():
    run_tasks_main(run_simulations, "simulations")

def run_smoke_tests_main():
    run_tasks_main(run_smoke_tests, "smoke tests", extra_args_fn=_test_map_records_extra_args)

def _fingerprint_extra_args(parser):
    parser.add_argument("--ingredients", action="append", dest="ingredients_list", default=None, metavar="INGREDIENTS", help="the fingerprint ingredients to use, for example tplx or ~tND; can be specified multiple times (default: the project's ingredients, else all known ones)")
    parser.add_argument("--stored-only", action="store_true", default=None, help="use the runs of the fingerprint store, without collecting the simulation configs (the default of most projects)")
    parser.add_argument("--no-stored-only", dest="stored_only", action="store_false", help="use every run of the collected simulation configs; an update inserts the fingerprints that the store does not hold")
    parser.add_argument("--tag-filter", default=None, metavar="REGEX", help="only include the runs whose tags in the fingerprint store match this regular expression, which searches the tags of a run separated by spaces")
    parser.add_argument("--exclude-tag-filter", default=None, metavar="REGEX", help="exclude the runs whose tags in the fingerprint store match this regular expression")
    parser.add_argument("--append-args", nargs=argparse.REMAINDER, default=None, metavar="ARGS", help="pass all following arguments to opp_run, for example --append-args --fingerprint-modules='**.host[0].**'; must be the last option")

def _store_extra_args(parser):
    parser.add_argument("--store", action="append", default=None, metavar="FILE", help="use this fingerprint store file instead of the store of the project; can be specified multiple times for a store of several files; a relative path is relative to the current folder; cannot be used with --changes")

def _test_map_records_extra_args(parser):
    parser.add_argument("--test-map-records", default=None, metavar="FOLDER", help="write the record of each run for the test map into this folder (one folder for each run), and the profile of each run into the profile pool; needs -m coverage")

def _run_fingerprint_tests_extra_args(parser):
    _fingerprint_extra_args(parser)
    _store_extra_args(parser)
    _test_map_records_extra_args(parser)

def run_fingerprint_tests_main():
    run_tasks_main(run_fingerprint_tests, "fingerprint tests", extra_args_fn=_run_fingerprint_tests_extra_args)

def _update_test_map_extra_args(parser):
    _fingerprint_extra_args(parser)
    parser.add_argument("--kind", action="append", dest="kinds", default=None, choices=list(TEST_MAP_RUN_FUNCTIONS), help="a kind of test that runs with records; can be specified multiple times (default: fingerprint)")
    parser.add_argument("--records", action="append", dest="records_folders", default=None, metavar="FOLDER", help="a folder of the records of the runs; the run writes into the first one after it removes its records; can be specified multiple times, for example for the records of several CI jobs (default: coverage/test-map/records in the project root)")
    parser.add_argument("-o", "--output-folder", default=None, help="the folder of the test map (default: coverage/test-map/map in the project root)")
    parser.add_argument("--build-tables", dest="build_tables_file", default=None, metavar="FILE", help="read the build tables from this file instead of making them from the coverage build")
    parser.add_argument("--no-run", dest="run", action="store_false", default=True, help="do not run the tests; write the map from the records that the folders hold")
    parser.add_argument("--update-from", default=None, metavar="FOLDER", help="update this old map, which needs its build tables: run only the tests that the selection of the changes from the old map commit to HEAD gives, and keep the data of the old map for the other runs; fails after it writes the map if the new record of a run that the selection does not give differs from the old map (check V5)")

def update_test_map_main():
    run_tasks_main(update_test_map, "tests in coverage mode with records (the fingerprint tests, or the kinds of --kind), and writes the test map of the change-based test selection;", extra_args_fn=_update_test_map_extra_args)

def show_test_map_main():
    parser = argparse.ArgumentParser(description="Shows from a test map which tests used a file or the function at a line, the runs below a folder, or which files the tests that match a filter used.")
    parser.add_argument("path", nargs="?", default=None, help="a file or a folder, relative to the project root (default: the root)")
    parser.add_argument("--map", dest="map_folder", default=None, metavar="FOLDER", help="the folder of the test map (default: coverage/test-map/map in the project root)")
    parser.add_argument("--line", type=int, default=None, help="with a C++ file: the tests that ran the function whose body has this line")
    parser.add_argument("--tests", dest="list_tests", action="store_true", help="with a file: list the tests that used any part of it")
    parser.add_argument("--test", dest="test_filter", default=None, metavar="REGEX", help="the files that the runs whose key matches this regular expression used")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup (only needed for the default map folder)")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project (only needed for the default map folder)")
    args = parser.parse_args(sys.argv[1:])
    map_folder = args.map_folder
    if map_folder is None:
        for opp_file in args.load or find_opp_files():
            load_opp_file(opp_file)
        map_folder = get_default_test_map_folder(determine_default_simulation_project(name=args.simulation_project), "map")
    show_test_map(map_folder, path=args.path, line=args.line, list_tests=args.list_tests, test_filter=args.test_filter)

def list_test_outliers_main():
    parser = argparse.ArgumentParser(description="Lists the slow outlier runs of one or more test maps: the runs of at least --min-seconds that take at least --factor times the median run of their kind, grouped by their config or opp test file over all kinds, with the functions that only the runs of an entry ran over all maps. The times are the elapsed times of the maps (coverage mode).")
    parser.add_argument("map_folders", nargs="+", metavar="MAP", help="the folder of a test map, for example the full map of each kind")
    parser.add_argument("--min-seconds", type=float, default=30, help="the least time of an outlier run in seconds (default: 30)")
    parser.add_argument("--factor", type=float, default=10, help="the least ratio of an outlier run to the median run of its kind (default: 10)")
    parser.add_argument("--top", type=int, default=None, help="list only this number of entries, the entries with the most time first")
    parser.add_argument("--format", dest="output_format", choices=["markdown", "csv", "json"], default="markdown", help="the output format (default: markdown)")
    parser.add_argument("-o", "--output", default=None, metavar="FILE", help="write the list into this file (default: the standard output)")
    args = parser.parse_args(sys.argv[1:])
    # lazy: the test map imports the coverage module, which imports the simulation modules
    from opp_repl.test.test_map.outliers import format_test_map_outliers, get_test_map_outliers
    text = format_test_map_outliers(get_test_map_outliers(args.map_folders, min_seconds=args.min_seconds, factor=args.factor), args.output_format, top=args.top)
    if args.output:
        with open(args.output, "w") as f:
            f.write(text)
    else:
        sys.stdout.write(text)

def compare_test_map_runs_main():
    parser = argparse.ArgumentParser(description="Compares the records of new runs (a run in coverage mode with --test-map-records), for example with a shorter simulation time limit or with fewer run numbers, with the runs of the same configs or opp test files in a test map. It lists the functions that the old runs ran and the new runs do not, and exits with 1 if one of them runs in no other run of the map. The C++ code of the new runs must be the code of the map commit.")
    parser.add_argument("--map", dest="map_folder", required=True, metavar="FOLDER", help="the test map of the old runs, with its build tables")
    parser.add_argument("--records", dest="records_folders", action="append", required=True, metavar="FOLDER", help="a records folder of the new runs; can be specified multiple times")
    parser.add_argument("--json", action="store_true", help="write the comparison as JSON")
    args = parser.parse_args(sys.argv[1:])
    from opp_repl.test.test_map.outliers import compare_test_map_runs, format_test_map_run_comparison
    results = compare_test_map_runs(args.map_folder, args.records_folders)
    sys.stdout.write(json.dumps(results, indent=1) + "\n" if args.json else format_test_map_run_comparison(results))
    sys.exit(1 if any(result["uncovered"] for result in results) else 0)

def check_test_selection_main():
    parser = argparse.ArgumentParser(description="Checks a selection of the change-based test selection against two full runs: each test whose result differs between the previous result files and the result files must be in the selection of the change (check V4). Exits with 1 if the selection misses a test.")
    parser.add_argument("--changes", required=True, help="the change between the two runs, for example <commit of the previous run>..<commit of the run>")
    parser.add_argument("--map", dest="map_folder", required=True, metavar="FOLDER", help="the test map of the previous run")
    parser.add_argument("--results", dest="result_files", action="append", required=True, metavar="FILE", help="a result file (--result-file) of the run; can be specified multiple times")
    parser.add_argument("--previous-results", dest="previous_result_files", action="append", required=True, metavar="FILE", help="a result file of the previous run; can be specified multiple times")
    parser.add_argument("--kind", default="fingerprint", help="the kind of the tests (default: fingerprint)")
    parser.add_argument("--ignore-environment", action="store_true", help="give a warning instead of selecting all tests when the environment differs from the map")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="the log level")
    args = parser.parse_args(sys.argv[1:])
    initialize_logging(args.log_level, "WARN", None)
    for opp_file in args.load or find_opp_files():
        load_opp_file(opp_file)
    simulation_project = determine_default_simulation_project(name=args.simulation_project)
    missed = check_test_selection(simulation_project=simulation_project, changes=args.changes, map_folder=args.map_folder, result_files=args.result_files,
                                  previous_result_files=args.previous_result_files, kind=args.kind, ignore_environment=args.ignore_environment)
    sys.exit(1 if missed else 0)

def select_tests_main():
    parser = argparse.ArgumentParser(description="Selects, from the test map, the tests whose outcome a change can change, and prints them for each kind of test, with the changed files and the rules that selected them.")
    parser.add_argument("--changes", default="worktree", help="the change: worktree (the working tree against HEAD, the default), a commit, a range rev1..rev2 or rev1...rev2 (rev2 can be worktree), or a patch file")
    parser.add_argument("--map", dest="map_folder", default=None, metavar="FOLDER", help="the folder of the test map (default: coverage/test-map/map in the project root)")
    parser.add_argument("--kind", action="append", dest="kinds", default=None, metavar="KIND", help="a kind of test, for example fingerprint; can be specified multiple times (default: the kinds of the map)")
    parser.add_argument("--explain", action="store_true", help="also print the rules of each changed file and the reasons for each selected test")
    parser.add_argument("--summary", action="store_true", help="print only the number of selected tests of each kind")
    parser.add_argument("--json", action="store_true", help="print the selection as JSON")
    parser.add_argument("--split-count", type=int, default=None, metavar="N", help="with --json, add for each kind how many of N splits a run of the selected tests uses (\"splits\": count, used, weights), by the run times of the map")
    parser.add_argument("--ignore-environment", action="store_true", help="give a warning instead of selecting all tests when the environment differs from the map (the omnetpp or opp_repl commit, the compiler, the features)")
    parser.add_argument("--sample", type=float, default=None, metavar="FRACTION", help="also select this part of the run time of the runs whose tests the selection does not give, chosen test by test at random with the target commit as the seed (check V5 of an update of the test map)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project (auto-detected from the working directory if not specified)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    args = parser.parse_args(sys.argv[1:])
    initialize_logging(args.log_level, "WARN", None)
    try:
        for opp_file in args.load or find_opp_files():
            load_opp_file(opp_file)
        simulation_project = determine_default_simulation_project(name=args.simulation_project)
        test_selection = select_tests(simulation_project=simulation_project, changes=args.changes, map_folder=args.map_folder, kinds=args.kinds, ignore_environment=args.ignore_environment, sample=args.sample)
        if args.json:
            print(json.dumps(test_selection.to_dict(split_count=args.split_count), indent=1))
        else:
            print_test_selection(test_selection, explain=args.explain, list_tests=not args.summary)
    except Exception as e:
        _logger.error(str(e))
        sys.exit(1)

def run_chart_tests_main():
    run_tasks_main(run_chart_tests, "chart tests", extra_args_fn=_test_map_records_extra_args)

def run_feature_tests_main():
    run_tasks_main(run_feature_tests, "feature tests")

def run_sanitizer_tests_main():
    run_tasks_main(run_sanitizer_tests, "sanitizer tests")

def run_speed_tests_main():
    run_tasks_main(run_speed_tests, "speed tests")

def run_statistical_tests_main():
    run_tasks_main(run_statistical_tests, "statistical tests", extra_args_fn=_test_map_records_extra_args)

def run_opp_tests_main():
    run_tasks_main(lambda **kwargs: run_opp_tests(test_folder=os.getcwd(), **kwargs), "opp tests")

def run_unit_tests_main():
    run_tasks_main(run_unit_tests, "unit tests", extra_args_fn=_test_map_records_extra_args)

def run_module_tests_main():
    run_tasks_main(run_module_tests, "module tests", extra_args_fn=_test_map_records_extra_args)

def run_packet_tests_main():
    run_tasks_main(run_packet_tests, "packet tests", extra_args_fn=_test_map_records_extra_args)

def run_queueing_tests_main():
    run_tasks_main(run_queueing_tests, "queueing tests", extra_args_fn=_test_map_records_extra_args)

def run_protocol_tests_main():
    run_tasks_main(run_protocol_tests, "protocol tests", extra_args_fn=_test_map_records_extra_args)

def run_validation_tests_main():
    run_tasks_main(run_validation_tests, "validation tests")

def run_coverage_tests_main():
    run_tasks_main(run_coverage_tests, "coverage tests")

def parse_export_coverage_arguments():
    description = "Merges the profiles that the processes of a coverage build wrote, and writes the coverage of the project's C++ sources as an lcov file. Run the tests in coverage mode (-m coverage) first."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project (auto-detected from the working directory if not specified)")
    parser.add_argument("-o", "--output-file", default="coverage.lcov", help="path of the lcov file (default: coverage.lcov)")
    parser.add_argument("-t", "--test-name", default=None, help="name of the test suite, written as the lcov test name of each record, so that a report of several lcov files gives the coverage of each suite")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from llvm-profdata (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    return parser.parse_args(sys.argv[1:])

def export_coverage_main():
    args = parse_export_coverage_arguments()
    try:
        kwargs = process_build_project_arguments(args)
        print(export_coverage(simulation_project=kwargs["simulation_project"], output_file=args.output_file, test_name=args.test_name))
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def parse_coverage_report_arguments():
    description = "Merges lcov files, for example the exports of several test suites or slices, and writes the merged lcov file, a JSON summary, a history line, a Markdown summary and, with --html, the HTML report of genhtml."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("lcov_files", nargs="+", metavar="LCOV_FILE", help="the lcov files to merge")
    parser.add_argument("-o", "--output-folder", default=".", help="folder of the report files (default: the current folder)")
    parser.add_argument("--previous", dest="previous_file", default=None, metavar="FILE", help="an earlier summary.json or history file; the summary gives the change against its last entry")
    parser.add_argument("--html", action="store_true", help="also write the HTML report of genhtml into the html folder of the output folder")
    parser.add_argument("--commit", default=None, help="the commit of the report, recorded in the summary")
    parser.add_argument("--date", default=None, help="the date of that commit, recorded in the summary")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project that gives the areas of the summary and the sources of the HTML report (auto-detected from the working directory if not specified; the report works without a project too)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from genhtml (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    return parser.parse_args(sys.argv[1:])

def coverage_report_main():
    args = parse_coverage_report_arguments()
    try:
        initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
        for opp_file in args.load or find_opp_files():
            load_opp_file(opp_file)
        try:
            simulation_project = determine_default_simulation_project(name=args.simulation_project)
        except Exception:
            if args.simulation_project:
                raise
            simulation_project = None
        coverage_report(args.lcov_files, output_folder=args.output_folder, previous_file=args.previous_file, html=args.html, simulation_project=simulation_project, commit=args.commit, date=args.date)
        with open(os.path.join(args.output_folder, "summary.md")) as f:
            print(f.read())
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def run_all_tests_main():
    run_tasks_main(run_all_tests, "tests")

def run_release_tests_main():
    run_tasks_main(run_release_tests, "release tests")

def _update_fingerprint_test_results_extra_args(parser):
    _fingerprint_extra_args(parser)
    _store_extra_args(parser)

def update_fingerprint_test_results_main():
    run_tasks_main(update_fingerprint_test_results, "update fingerprint test results", extra_args_fn=_update_fingerprint_test_results_extra_args)

def convert_fingerprint_store_main():
    from opp_repl.test.fingerprint import environment
    parser = argparse.ArgumentParser(description="Converts fingerprint store files into a store file of another syntax (JSON, YAML or CSV) or layout (unrolled: one entry for each ingredient, as INET's store.json; grouped: one record for each run and limit). No information is lost: if the output cannot hold a field, the conversion stops with an error that names the entries and the fields, and writes nothing.")
    parser.add_argument("inputs", nargs="+", metavar="INPUT", help="a store file: .json, .yaml, .yml or .csv; a CSV file of a former runner, such as Simu5G's tests/fingerprint/simulations.csv, also with a name such as with-veins.csv.off")
    parser.add_argument("-o", "--output", required=True, metavar="OUTPUT", help="the output file; its extension gives its syntax: .json, .yaml, .yml or .csv")
    parser.add_argument("--layout", choices=["grouped", "unrolled"], default=None, help="the layout of the output (default: the layout of the inputs; a CSV file is grouped)")
    parser.add_argument("--drop", action="append", default=[], metavar="FIELD", help="leave this field out of the output, for example timestamp for a CSV file; notes also leaves out the notes of the files; can be specified multiple times")
    parser.add_argument("--merge", action="store_true", help="convert several inputs into one output: their entries follow each other, and two entries with the same key stop the conversion")
    parser.add_argument("--recorded-with", default=None, metavar="ENVIRONMENT",
                        help="stamp this environment on every entry that has none: an environment string such as 'omnetpp-6.4.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39', "
                             "or current for the environment of this machine, of the project of -p and the mode of -m. The stamp states that the values pass in that environment: "
                             "run the converted store there to confirm it")
    parser.add_argument("-m", "--mode", choices=environment.BUILD_MODES, default=None, help="the build mode of --recorded-with current; there is no default, since the values of two modes may differ")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories; needed for a CSV row without a sim-time limit, whose limit comes from the ini file of the project, and for --recorded-with current")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project of a CSV row without a sim-time limit and of --recorded-with current (auto-detected from the working directory if not specified)")
    args = parser.parse_args(sys.argv[1:])
    initialize_logging("WARN", "WARN", None)
    simulation_project = None
    def get_simulation_project():
        # the project is loaded only when it is needed: Simu5G's CSV files have a limit in every row
        nonlocal simulation_project
        if simulation_project is None:
            for opp_file in args.load or find_opp_files():
                load_opp_file(opp_file)
            simulation_project = determine_default_simulation_project(name=args.simulation_project)
        return simulation_project
    ini_sim_time_limits = None
    def get_ini_sim_time_limit(working_directory, ini_file, config):
        nonlocal ini_sim_time_limits
        if ini_sim_time_limits is None:
            ini_sim_time_limits = {(c.working_directory, c.ini_file, c.config): c.sim_time_limit for c in get_simulation_project().get_simulation_configs(simulation_config_filter=lambda c: True)}
        return ini_sim_time_limits.get((working_directory, ini_file, config))
    try:
        recorded_with = args.recorded_with
        if recorded_with == "current":
            if args.mode is None:
                raise FingerprintStoreError("--recorded-with current needs the build mode of the values, for example -m debug")
            recorded_with = environment.get_fingerprint_environment(get_simulation_project(), args.mode)
        elif args.mode is not None:
            raise FingerprintStoreError("-m gives the build mode of --recorded-with current, and a string names its own mode")
        output_file, entries = convert_fingerprint_store(args.inputs, args.output, layout=args.layout, drop=args.drop, merge=args.merge, recorded_with=recorded_with, get_ini_sim_time_limit=get_ini_sim_time_limit)
        records = f", {len(get_grouped_records(entries))} records" if output_file.layout == "grouped" else ""
        stamp = f"; the entries without an environment were recorded with {recorded_with}" if recorded_with is not None else ""
        print(f"Wrote {output_file.path}: {len(entries)} entries{records}, {output_file.syntax.upper()}, {output_file.layout} layout{stamp}")
    except Exception as e:
        _logger.error(str(e))
        sys.exit(1)

def update_chart_test_results_main():
    run_tasks_main(update_chart_test_results, "update chart test results")

def _module_image_extra_args(parser):
    parser.add_argument("--output-dir", default=None, help="directory the module-image PNGs are written into (required for capture)")
    parser.add_argument("--module-path-filter", default=None, help="glob pattern matched against each module's full path (e.g. '**.host[*]')")
    parser.add_argument("--exclude-module-path-filter", default=None)
    parser.add_argument("--module-type-filter", default=None, help="glob pattern matched against each module's NED type")
    parser.add_argument("--exclude-module-type-filter", default=None)
    parser.add_argument("--group-by", choices=["path", "type", "path_no_indices"], default="path", help="how to group module instances into images (default: path = one per instance)")
    parser.add_argument("--area", choices=["all_elements", "module_rectangle", "viewport"], default="all_elements", help="get_canvas_image area parameter")
    parser.add_argument("--margin", type=int, default=5, help="margin in pixels around the captured area (default: 5)")
    parser.add_argument("--startup-timeout", type=float, default=30.0, help="seconds to wait for each simulation's MCP endpoint (default: 30)")
    parser.add_argument("--metric-threshold", type=float, default=0.0, help="maximum RMSE for a test to pass (default: 0 = pixel-perfect)")

def _module_image_main(main_function, task_name, output_dir_required):
    """Run a module-image task with the standard filter args plus the
    module-image-specific args (which appear in ``--help`` thanks to the
    ``extra_args_fn`` hook in :func:`parse_run_tasks_arguments`)."""
    def add_extra_args(parser):
        _module_image_extra_args(parser)
        parser.add_argument("--baseline-simulation-project", default=None,
                            help="name of the simulation project providing the baseline images (run_module_image_tests only)")
    try:
        args = parse_run_tasks_arguments(task_name, extra_args_fn=add_extra_args)
        initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
        kwargs = process_run_tasks_arguments(args)
        # Translate the module-image-specific args into kwargs.
        for k in ("output_dir", "module_path_filter", "exclude_module_path_filter",
                  "module_type_filter", "exclude_module_type_filter",
                  "group_by", "area", "margin", "startup_timeout",
                  "metric_threshold"):
            v = getattr(args, k, None)
            if v is not None:
                kwargs[k] = v
        if args.baseline_simulation_project:
            ws = get_default_simulation_workspace()
            kwargs["baseline_simulation_project"] = ws.get_simulation_project(
                args.baseline_simulation_project, None)
        # Strip args that don't apply to this main_function.
        if main_function is not run_module_image_tests:
            kwargs.pop("metric_threshold", None)
            kwargs.pop("baseline_simulation_project", None)
        if main_function is not capture_module_images:
            kwargs.pop("output_dir", None)
        if output_dir_required and kwargs.get("output_dir") is None:
            raise Exception("--output-dir is required for this command")
        result = main_function(**kwargs)
        if args.result_file:
            # None: the test selection selected no test (a kind that runs all or none)
            result_dict = result.to_dict() if result is not None else None
            if args.result_file == "-":
                print(json.dumps(result_dict, default=str))
            else:
                with open(args.result_file, "w") as f:
                    json.dump(result_dict, f, default=str)
        sys.exit(0 if (result is None or result.is_all_results_expected()) else 1)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def capture_module_images_main():
    _module_image_main(capture_module_images, "module image capture", output_dir_required=True)

def update_module_image_test_results_main():
    _module_image_main(update_module_image_test_results, "update module image baselines", output_dir_required=False)

def run_module_image_tests_main():
    _module_image_main(run_module_image_tests, "module image tests", output_dir_required=False)

def update_smoke_test_sim_time_limits_main():
    run_tasks_main(update_smoke_test_sim_time_limits, "smoke tests with only their CPU-time limit, and writes the simulation time that each run reached into the store of the simulation-time limits of the project;")

def update_statistical_test_results_main():
    run_tasks_main(update_statistical_test_results, "update statistical test results")

def update_speed_test_results_main():
    run_tasks_main(update_speed_test_results, "update speed test results")

def run_self_test_main():
    import unittest
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(["opp_repl.test.self.dependency", "opp_repl.test.self.coverage", "opp_repl.test.self.opp", "opp_repl.test.self.compare", "opp_repl.test.self.scalar_comparison", "opp_repl.test.self.result_files", "opp_repl.test.self.fingerprint", "opp_repl.test.self.fingerprint_store", "opp_repl.test.self.fingerprint_environment", "opp_repl.test.self.speed", "opp_repl.test.self.worktree", "opp_repl.test.self.baseline", "opp_repl.test.self.test_map", "opp_repl.test.self.test_selection", "opp_repl.test.self.test_bin_scripts", "opp_repl.test.self.num_runs", "opp_repl.test.self.options", "opp_repl.test.self.simulation_config", "opp_repl.test.self.disabled_features", "opp_repl.test.self.sanitizer"])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)

def parse_checkout_test_baselines_arguments():
    description = "Checks out the baseline repositories that the tests of the specified or enclosing simulation project declare, at the commits that the project declares."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("kinds", nargs="*", metavar="KIND", help="test kinds whose baseline repository is checked out, for example statistical or chart (default: all kinds that declare a baseline repository)")
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project to use (auto-detected from the working directory if not specified)")
    parser.add_argument("--commit", default="HEAD", help="the commit of the project whose baselines a baseline entry with a trailer gives (default: HEAD)")
    parser.add_argument("--target", default=None, help="the target branch of the project for a baseline entry with a trailer, for example origin/master (default: the first of origin/HEAD, origin/master, origin/main, master and main that the project repository has)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages from external commands (default: WARN)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    return parser.parse_args(sys.argv[1:])

def checkout_test_baselines_main():
    try:
        args = parse_checkout_test_baselines_arguments()
        initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
        for opp_file in args.load or find_opp_files():
            load_opp_file(opp_file)
        simulation_project = determine_default_simulation_project(name=args.simulation_project)
        kinds = args.kinds or get_test_baseline_kinds(simulation_project)
        if not kinds:
            print(f"The project {simulation_project.get_name()} declares no baseline repository")
        for kind in kinds:
            commit = checkout_test_baseline(kind, simulation_project=simulation_project, target=args.target, project_commit=args.commit)
            baseline = simulation_project.get_test_baseline(kind)
            print(f"{kind} baseline: {baseline['repository']} at {commit} in {baseline.get('folder') or '.'}")
            if baseline.get("trailer") and not baseline.get("ref"):
                # the checkout made the rebased commits already, so this needs no fetch
                for line in resolve_test_baseline(kind, simulation_project=simulation_project, target=args.target, project_commit=args.commit, fetch=False).get_description():
                    print(f"  {line}")
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def parse_build_project_arguments():
    description = "Builds the specified or enclosing simulation project."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project to build (auto-detected from the working directory if not specified)")
    parser.add_argument("-m", "--mode", choices=["debug", "release", "coverage", "sanitize", "profile"], help="build mode of the simulation binaries (debug, release, coverage, sanitize, or profile)")
    parser.add_argument("--concurrent", default=True, action=argparse.BooleanOptionalAction, help="build multiple targets in parallel for faster compilation (default: enabled)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from build tools and compilers (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("-b", "--build-engine", choices=["makefile", "task"], default="makefile", help="build engine: makefile uses opp_makemake-generated Makefiles, task uses the built-in task system (default: makefile)")
    _add_jobs_argument(parser)
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    return parser.parse_args(sys.argv[1:])

def process_build_project_arguments(args):
    initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
    if args.load:
        for opp_file in args.load:
            load_opp_file(opp_file)
    else:
        for opp_file in find_opp_files():
            load_opp_file(opp_file)
    simulation_project = determine_default_simulation_project(name=args.simulation_project)
    kwargs = {k: v for k, v in vars(args).items() if v is not None}
    kwargs.pop("load", None)
    apply_jobs_argument(kwargs)
    kwargs["simulation_project"] = simulation_project
    return kwargs

def build_project_main():
    try:
        args = parse_build_project_arguments()
        kwargs = process_build_project_arguments(args)
        simulation_project = kwargs.pop("simulation_project")
        # Build against a fully-featured project so every test kind run against
        # this build sees all NED packages and feature-gated C++. Mirrors what
        # run_release_tests does; the feature test kind builds in-process and
        # does not go through this CLI, so it is unaffected.
        from opp_repl.simulation.features import enable_all_features
        enable_all_features(simulation_project)
        result = simulation_project.build(**kwargs)
        if result:
            print(result)
        sys.exit(0 if (result is None or result.is_all_results_expected()) else 1)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def parse_build_omnetpp_arguments():
    description = "Builds the specified or default OMNeT++ installation."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("-p", "--omnetpp-project", default=None, help="name of the OMNeT++ project to build (uses the workspace default if not specified)")
    parser.add_argument("-m", "--mode", choices=["debug", "release"], help="build mode of the OMNeT++ binaries (debug or release)")
    parser.add_argument("--concurrent", default=True, action=argparse.BooleanOptionalAction, help="build multiple targets in parallel for faster compilation (default: enabled)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from build tools and compilers (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("-b", "--build-engine", choices=["makefile", "task"], default="makefile", help="build engine: makefile invokes make in the OMNeT++ tree, task uses the built-in task system (default: makefile)")
    _add_jobs_argument(parser)
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    return parser.parse_args(sys.argv[1:])

def _determine_default_omnetpp_project(name=None):
    ws = get_default_simulation_workspace()
    if name:
        projects = ws.get_omnetpp_projects()
        for (proj_name, _), project in projects.items():
            if proj_name == name:
                return project
        raise Exception(f"OMNeT++ project '{name}' is not defined")
    project = ws.get_default_omnetpp_project()
    if project is not None:
        return project
    # Fall back to the OMNeT++ project of an enclosing simulation project (if any)
    sim_project = ws.find_simulation_project_from_current_working_directory()
    if sim_project is not None:
        project = sim_project.get_omnetpp_project()
        if project is not None:
            return project
    raise Exception("No OMNeT++ project is defined; specify one with --omnetpp-project or load an .opp file that defines one")

def process_build_omnetpp_arguments(args):
    initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
    if args.load:
        for opp_file in args.load:
            load_opp_file(opp_file)
    else:
        for opp_file in find_opp_files():
            load_opp_file(opp_file)
    omnetpp_project = _determine_default_omnetpp_project(name=args.omnetpp_project)
    kwargs = {k: v for k, v in vars(args).items() if v is not None}
    kwargs.pop("load", None)
    apply_jobs_argument(kwargs)
    kwargs.pop("omnetpp_project", None)
    kwargs["omnetpp_project"] = omnetpp_project
    return kwargs

def build_omnetpp_main():
    try:
        args = parse_build_omnetpp_arguments()
        kwargs = process_build_omnetpp_arguments(args)
        omnetpp_project = kwargs.pop("omnetpp_project")
        result = omnetpp_project.build(**kwargs)
        if result:
            print(result)
        sys.exit(0 if (result is None or result.is_all_results_expected()) else 1)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def parse_clean_omnetpp_arguments():
    description = "Cleans the specified or default OMNeT++ installation."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("-p", "--omnetpp-project", default=None, help="name of the OMNeT++ project to clean (uses the workspace default if not specified)")
    parser.add_argument("-m", "--mode", choices=["debug", "release"], help="build mode to clean (debug or release)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from build tools (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("-b", "--build-engine", choices=["makefile", "task"], default="makefile", help="clean engine: makefile uses make clean, task removes build artifacts directly (default: makefile)")
    _add_jobs_argument(parser)
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    return parser.parse_args(sys.argv[1:])

def process_clean_omnetpp_arguments(args):
    initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
    if args.load:
        for opp_file in args.load:
            load_opp_file(opp_file)
    else:
        for opp_file in find_opp_files():
            load_opp_file(opp_file)
    omnetpp_project = _determine_default_omnetpp_project(name=args.omnetpp_project)
    kwargs = {k: v for k, v in vars(args).items() if v is not None}
    kwargs.pop("load", None)
    apply_jobs_argument(kwargs)
    kwargs.pop("omnetpp_project", None)
    kwargs["omnetpp_project"] = omnetpp_project
    return kwargs

def clean_omnetpp_main():
    try:
        args = parse_clean_omnetpp_arguments()
        kwargs = process_clean_omnetpp_arguments(args)
        omnetpp_project = kwargs.pop("omnetpp_project")
        result = omnetpp_project.clean(**kwargs)
        if result:
            print(result)
        sys.exit(0)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e

def parse_clean_project_arguments():
    description = "Cleans the specified or enclosing simulation project."
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("-p", "--simulation-project", default=None, help="name of the simulation project to clean (auto-detected from the working directory if not specified)")
    parser.add_argument("-m", "--mode", choices=["debug", "release"], help="build mode to clean (debug or release)")
    parser.add_argument("-l", "--log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="WARN", help="controls the verbosity of log messages (default: WARN)")
    parser.add_argument("-L", "--external-command-log-level", choices=["ERROR", "WARN", "INFO", "DEBUG"], default="INFO", help="controls the verbosity of log messages from build tools (default: INFO)")
    parser.add_argument("--log-file", default=None, help="write all log messages to this file (disabled by default)")
    parser.add_argument("-b", "--build-engine", choices=["makefile", "task"], default="makefile", help="clean engine: makefile uses make clean, task removes build artifacts directly (default: makefile)")
    _add_jobs_argument(parser)
    parser.add_argument("--handle-exception", default=True, action=argparse.BooleanOptionalAction, help="when enabled, errors are displayed as short messages; use --no-handle-exception to show full stack traces for debugging (default: enabled)")
    parser.add_argument("--load", action="append", default=[], metavar="OPP_FILE", help="load one or more .opp configuration files or directories at startup, can be specified multiple times and supports glob patterns (e.g. --load '*.opp'); when a directory is given, all *.opp files in it are loaded; use --load @opp to load the bundled .opp files shipped with opp_repl; if not specified, the *.opp files of the current working directory, or else of its nearest parent directory that has any, are loaded automatically")
    return parser.parse_args(sys.argv[1:])

def process_clean_project_arguments(args):
    initialize_logging(args.log_level, args.external_command_log_level, args.log_file)
    if args.load:
        for opp_file in args.load:
            load_opp_file(opp_file)
    else:
        for opp_file in find_opp_files():
            load_opp_file(opp_file)
    simulation_project = determine_default_simulation_project(name=args.simulation_project)
    kwargs = {k: v for k, v in vars(args).items() if v is not None}
    kwargs.pop("load", None)
    apply_jobs_argument(kwargs)
    kwargs["simulation_project"] = simulation_project
    return kwargs

def clean_project_main():
    try:
        args = parse_clean_project_arguments()
        kwargs = process_clean_project_arguments(args)
        simulation_project = kwargs.pop("simulation_project")
        result = simulation_project.clean(**kwargs)
        if result:
            print(result)
        sys.exit(0)
    except KeyboardInterrupt:
        _logger.warn("Program interrupted by user")
    except Exception as e:
        if args.handle_exception:
            _logger.error(str(e))
            sys.exit(1)
        else:
            raise e
