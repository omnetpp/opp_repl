#!/usr/bin/env python3
"""
Tests the options of the commands that the project's settings do not give: the number of jobs (``-j``).

The tests build and run no simulation.
"""

import importlib
import io
import multiprocessing
import os
import sys
import threading
import time
import unittest
import unittest.mock

from opp_repl.common.task import MultipleTasks, Task

# the package attributes are not these modules after the star imports
util = importlib.import_module("opp_repl.common.util")
main = importlib.import_module("opp_repl.main")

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

if __name__ == "__main__":
    unittest.main()
