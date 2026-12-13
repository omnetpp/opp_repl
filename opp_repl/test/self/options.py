#!/usr/bin/env python3
"""
Tests the options of the commands that the project's settings do not give: the number of jobs (``-j``), the
fingerprint store of one command (``--store``), and that a dry run (``--dry-run``) builds nothing.

The tests build and run no simulation.
"""

import importlib
import io
import multiprocessing
import os
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

from opp_repl.common.task import MultipleTasks, Task
from opp_repl.simulation.project import SimulationProject

from opp_repl.test.self.fingerprint_store_fixtures import *

# the package attributes are not these modules after the star imports
util = importlib.import_module("opp_repl.common.util")
main = importlib.import_module("opp_repl.main")
store_module = importlib.import_module("opp_repl.test.fingerprint.store")
formats = importlib.import_module("opp_repl.test.fingerprint.formats")
fingerprint_task = importlib.import_module("opp_repl.test.fingerprint.task")
simulation_task_module = importlib.import_module("opp_repl.simulation.task")

_PACKAGE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

class NumJobsTestCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(util.set_num_jobs, util._num_jobs)

    def test_the_number_of_cpus_is_the_default(self):
        util.set_num_jobs(None)
        self.assertEqual(util.get_num_jobs(), multiprocessing.cpu_count())

    def test_a_number_of_jobs(self):
        util.set_num_jobs(3)
        self.assertEqual(util.get_num_jobs(), 3)
        util.set_num_jobs(None)
        self.assertEqual(util.get_num_jobs(), multiprocessing.cpu_count())
        for value in [0, -1, 1.5, "2"]:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "positive integer"):
                util.set_num_jobs(value)

    def test_a_task_list_runs_at_most_that_number_of_tasks_at_the_same_time(self):
        lock = threading.Lock()
        running = [0, 0]  # running now, most running at the same time
        class SleepTask(Task):
            def run_protected(self, **kwargs):
                with lock:
                    running[0] += 1
                    running[1] = max(running)
                time.sleep(0.05)
                with lock:
                    running[0] -= 1
                return self.task_result_class(task=self, result="DONE")
        util.set_num_jobs(2)
        results = MultipleTasks(tasks=[SleepTask() for _ in range(8)], concurrent=True).run(output_stream=io.StringIO())
        self.assertEqual([result.result for result in results.results], ["DONE"] * 8)
        self.assertEqual(running[1], 2)

    def test_every_number_of_cpus_is_the_number_of_jobs(self):
        # make -j and the pools take the number of get_num_jobs(), so that -j limits them all
        for folder, _, files in os.walk(_PACKAGE):
            for name in files:
                path = os.path.join(folder, name)
                if not name.endswith(".py") or os.path.relpath(path, _PACKAGE).startswith(os.path.join("test", "self")):
                    continue
                with open(path) as file:
                    for number, line in enumerate(file, 1):
                        if "cpu_count()" in line and not (path == util.__file__ and "return _num_jobs or multiprocessing.cpu_count()" in line):
                            self.fail(f"{os.path.relpath(path, _PACKAGE)}:{number} takes the number of CPUs instead of get_num_jobs(): {line.strip()}")

class JobsOptionTestCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(util.set_num_jobs, util._num_jobs)

    def parse(self, function, *args, **kwargs):
        with unittest.mock.patch.object(sys, "argv", ["command", *args]):
            return function(**kwargs)

    def test_the_commands_that_run_tasks_or_make_have_the_option(self):
        self.assertEqual(self.parse(main.parse_run_tasks_arguments, "-j", "4", task_name="tests").jobs, 4)
        self.assertEqual(self.parse(main.parse_run_tasks_arguments, "--jobs", "2", task_name="tests").jobs, 2)
        self.assertEqual(self.parse(main.parse_run_tasks_arguments, task_name="tests").jobs, None)
        for function in [main.parse_build_project_arguments, main.parse_build_omnetpp_arguments, main.parse_clean_project_arguments, main.parse_clean_omnetpp_arguments]:
            with self.subTest(function=function.__name__):
                self.assertEqual(self.parse(function, "-j", "4").jobs, 4)

    def test_the_number_must_be_positive(self):
        for value in ["0", "-2", "x"]:
            with self.subTest(value=value), unittest.mock.patch.object(sys, "stderr", io.StringIO()) as stderr, self.assertRaises(SystemExit):
                self.parse(main.parse_run_tasks_arguments, "-j", value, task_name="tests")
            self.assertIn("argument -j/--jobs: not a positive integer", stderr.getvalue())

    def test_the_option_sets_the_number_of_jobs_and_leaves_the_arguments(self):
        kwargs = {"jobs": 5, "mode": "debug"}
        main.apply_jobs_argument(kwargs)
        self.assertEqual((util.get_num_jobs(), kwargs), (5, {"mode": "debug"}))
        util.set_num_jobs(None)
        kwargs = {"mode": "debug"}
        main.apply_jobs_argument(kwargs)
        self.assertEqual((util.get_num_jobs(), kwargs), (multiprocessing.cpu_count(), {"mode": "debug"}))

class StoreOptionTestCase(unittest.TestCase):
    """A store of other files for one command, for example to try converted store files before they replace the project's."""
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        for name, csv_text in [("simulations.yaml", SIMU5G_SIMULATIONS_CSV_SLICE), ("simulations_d2d.yaml", SIMU5G_SIMULATIONS_D2D_CSV_SLICE)]:
            store_file, entries = formats.parse_fingerprint_store(csv_text, "simulations.csv", syntax="csv")
            target_file = formats.FingerprintStoreFile(name, sorted=store_file.sorted, notes=store_file.notes, trailing_notes=store_file.trailing_notes)
            with open(os.path.join(self.folder.name, name), "w") as file:
                file.write(formats.format_fingerprint_store(target_file, entries))
        self.project = SimulationProject(name="store_option_test", root_folder=self.folder.name, test_parameters={"fingerprint": {"store": ["simulations.yaml", "simulations_d2d.yaml"]}})
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.folder.name)

    def parse(self, function, *args, **kwargs):
        with unittest.mock.patch.object(sys, "argv", ["command", *args]):
            return function(**kwargs)

    def test_the_fingerprint_test_and_update_commands_have_the_option(self):
        args = self.parse(main.parse_run_tasks_arguments, "--store", "a.yaml", "--store", "b.yaml", task_name="fingerprint tests", extra_args_fn=main._run_fingerprint_tests_extra_args)
        self.assertEqual(args.store, ["a.yaml", "b.yaml"])
        args = self.parse(main.parse_run_tasks_arguments, "--store", "a.yaml", task_name="update fingerprint test results", extra_args_fn=main._update_fingerprint_test_results_extra_args)
        self.assertEqual(args.store, ["a.yaml"])
        for task_name, extra_args_fn in [("smoke tests", None), ("test map", main._update_test_map_extra_args)]:
            with self.subTest(task_name=task_name), unittest.mock.patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
                self.parse(main.parse_run_tasks_arguments, "--store", "a.yaml", task_name=task_name, extra_args_fn=extra_args_fn)

    def test_the_files_of_the_option_are_the_store_of_the_command(self):
        self.assertEqual(len(store_module.get_correct_fingerprint_store(self.project).get_entries()), 40 + 32)
        os.makedirs("sub")
        os.chdir("sub")
        kwargs = {"store": ["../simulations_d2d.yaml"], "mode": "debug"}
        main.apply_store_argument(kwargs, self.project)
        self.assertEqual(kwargs, {"mode": "debug"})
        # relative to the current folder, and the store of the project is not read again
        self.assertEqual(self.project.fingerprint_store, [os.path.join(self.folder.name, "simulations_d2d.yaml")])
        store = store_module.get_correct_fingerprint_store(self.project)
        self.assertEqual(store.file_names, [os.path.join(self.folder.name, "simulations_d2d.yaml")])
        self.assertEqual(len(store.get_entries()), 32)
        self.assertIs(store_module.get_correct_fingerprint_store(self.project), store)

    def test_the_option_cannot_be_used_with_the_change_based_test_selection(self):
        with self.assertRaisesRegex(ValueError, "--store cannot be used with --changes"):
            main.apply_store_argument({"store": ["simulations.yaml"], "changes": "worktree"}, self.project)
        self.assertEqual(self.project.fingerprint_store, ["simulations.yaml", "simulations_d2d.yaml"])

    def test_without_the_option_the_store_of_the_project_stays(self):
        kwargs = {"mode": "debug"}
        main.apply_store_argument(kwargs, self.project)
        self.assertEqual((kwargs, self.project.fingerprint_store), ({"mode": "debug"}, ["simulations.yaml", "simulations_d2d.yaml"]))

class DryRunTestCase(unittest.TestCase):
    """--dry-run shows what a command would do: it builds nothing, neither to collect the configs nor before the tasks."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.makedirs(os.path.join(folder.name, "examples", "x"))
        with open(os.path.join(folder.name, "examples", "x", "omnetpp.ini"), "w") as file:
            file.write("[General]\nnetwork = N\nsim-time-limit = 1s\n")
        self.project = SimulationProject(name="dry_run_test", root_folder=folder.name, ini_file_folders=["examples"],
                                         test_parameters={"fingerprint": {"store": [os.path.join(folder.name, "store.json")]}})
        self.builds = []
        patcher = unittest.mock.patch.object(self.project, "build", lambda **kwargs: self.builds.append(kwargs))
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, get_tasks):
        output_stream = io.StringIO()
        # a command gives the same arguments to both
        kwargs = dict(simulation_project=self.project, mode="debug", build=True, dry_run=True, concurrent=False)
        tasks = get_tasks(**kwargs)
        results = tasks.run(output_stream=output_stream, **kwargs)
        self.assertEqual(self.builds, [])
        self.assertEqual(output_stream.getvalue().count("Would build dry_run_test in debug mode"), 1)
        # nothing ran
        self.assertEqual({result.result for result in results.results}, {"SKIP"})

    def test_the_fingerprint_tests(self):
        self.check(lambda **kwargs: fingerprint_task.get_fingerprint_test_tasks(stored_only=False, **kwargs))

    def test_the_fingerprint_update(self):
        self.check(lambda **kwargs: fingerprint_task.get_update_correct_fingerprint_tasks(stored_only=False, **kwargs))

    def test_the_simulations(self):
        self.check(simulation_task_module.get_simulation_tasks)

if __name__ == "__main__":
    unittest.main()
