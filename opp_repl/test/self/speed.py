#!/usr/bin/env python3
"""
Tests the verdict of the speed test and what the speed update stores.

The tests build and run no simulation: a stub takes the place of the run of the simulation task.
"""

import importlib
import io
import json
import os
import tempfile
import types
import unittest

from opp_repl.simulation.task import SimulationTaskResult

# the package attribute opp_repl.test.speed is not this package after the star imports
speed_task = importlib.import_module("opp_repl.test.speed.task")

def _make_simulation_task_result(num_cpu_instructions):
    stdout = f"Simulation CPU usage: elapsedTime = 0.1, numCycles = 500, numInstructions = {num_cpu_instructions}\n"
    return SimulationTaskResult(subprocess_result=types.SimpleNamespace(stdout=stdout, stderr="", returncode=0))

def _make_test_task(expected_num_cpu_instructions):
    return speed_task.SpeedTestTask(simulation_task=types.SimpleNamespace(), expected_num_cpu_instructions=expected_num_cpu_instructions)

class SpeedTestTestCase(unittest.TestCase):
    def test_the_verdict_compares_the_number_of_instructions(self):
        for num_cpu_instructions, result in ((1000, "PASS"), (1099, "PASS"), (1101, "FAIL"), (899, "FAIL")):
            test_result = _make_test_task(1000).check_simulation_task_result(_make_simulation_task_result(num_cpu_instructions))
            self.assertEqual(test_result.result, result, num_cpu_instructions)

    def test_a_run_without_a_stored_measurement_is_an_error(self):
        test_result = _make_test_task(None).check_simulation_task_result(_make_simulation_task_result(1000))
        self.assertEqual(test_result.result, "ERROR")
        self.assertFalse(test_result.expected)
        self.assertEqual(test_result.reason, "Stored speed measurement is not found")

    def test_the_result_file_has_the_numbers(self):
        simulation_task = types.SimpleNamespace(get_parameters_string=lambda **kwargs: "a")
        def to_dict(expected_num_cpu_instructions, **kwargs):
            test_task = speed_task.SpeedTestTask(simulation_task=simulation_task, expected_num_cpu_instructions=expected_num_cpu_instructions)
            if kwargs:
                test_result = test_task.task_result_class(task=test_task, **kwargs)
            else:
                test_result = test_task.check_simulation_task_result(_make_simulation_task_result(1050))
            result = test_result.to_dict()
            return result["result"], result["num_cpu_instructions"], result["expected_num_cpu_instructions"]
        self.assertEqual(to_dict(1000), ("PASS", 1050, 1000))
        self.assertEqual(to_dict(None), ("ERROR", 1050, None))
        self.assertEqual(to_dict(1000, result="ERROR", error_message="simulation exited with error"), ("ERROR", None, None))

class SpeedUpdateTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.simulation_project = types.SimpleNamespace(speed_store="speed.json", get_full_path=lambda path: os.path.join(self.folder.name, path), get_name=lambda: "project")
        # a SimpleNamespace has no hash, and the stores are in a dictionary
        self.store = speed_task.SpeedMeasurementStore(self.simulation_project, self.simulation_project.get_full_path("speed.json"))
        get_speed_measurement_store = speed_task.get_speed_measurement_store
        self.addCleanup(setattr, speed_task, "get_speed_measurement_store", get_speed_measurement_store)
        speed_task.get_speed_measurement_store = lambda simulation_project: self.store

    def update(self, simulation_task_result, sim_time_limit="1s", **kwargs):
        """Runs the update of one run and returns its result and the entries of the written store."""
        simulation_config = types.SimpleNamespace(simulation_project=self.simulation_project, working_directory="a", ini_file="omnetpp.ini", config="General", user_interface=None)
        simulation_task = types.SimpleNamespace(simulation_config=simulation_config, run_number=0, sim_time_limit=sim_time_limit, user_interface="Cmdenv",
                                                run_protected=lambda **kwargs: simulation_task_result, get_parameters_string=lambda **kwargs: "a", set_cancel=lambda cancel: None)
        update_task = speed_task.SpeedUpdateTask(simulation_task=simulation_task, **kwargs)
        update_tasks = speed_task.MultipleSpeedUpdateTasks(types.SimpleNamespace(simulation_project=self.simulation_project), tasks=[update_task], simulation_project=self.simulation_project, build=False, concurrent=False)
        update_results = update_tasks.run(build=False, output_stream=io.StringIO())
        with open(self.store.file_name) as file:
            return update_results.results[0], json.load(file)

    def test_a_new_run_is_inserted(self):
        update_result, entries = self.update(_make_simulation_task_result(1000))
        self.assertEqual(update_result.result, "INSERT")
        self.assertEqual([entry["num_cpu_instructions"] for entry in entries], [1000])

    def test_a_failed_simulation_stores_nothing(self):
        stderr = "<!> Error: Cannot open cycles counter: Operation not permitted -- in module (omnetpp::cModule) Network (id=1), during network initialization\n"
        failed = SimulationTaskResult(result="ERROR", subprocess_result=types.SimpleNamespace(stdout="", stderr=stderr, returncode=1))
        update_result, entries = self.update(failed)
        self.assertEqual(update_result.result, "ERROR")
        self.assertIn("Cannot open cycles counter", update_result.get_description())
        self.assertEqual(entries, [])
        self.update(_make_simulation_task_result(1000))
        update_result, entries = self.update(failed)
        self.assertEqual(update_result.result, "ERROR")
        self.assertEqual([entry["num_cpu_instructions"] for entry in entries], [1000])

    def test_an_update_changes_the_entry_only_above_the_limit(self):
        self.update(_make_simulation_task_result(1000))
        update_result, entries = self.update(_make_simulation_task_result(1050))
        self.assertEqual(update_result.result, "KEEP")
        self.assertEqual([entry["num_cpu_instructions"] for entry in entries], [1000])
        update_result, entries = self.update(_make_simulation_task_result(1200))
        self.assertEqual(update_result.result, "UPDATE")
        self.assertEqual([entry["num_cpu_instructions"] for entry in entries], [1200])

    def test_the_test_and_the_update_have_the_same_limit(self):
        self.update(_make_simulation_task_result(1000))
        for num_cpu_instructions, test_result, update_result in ((1029, "PASS", "KEEP"), (1031, "FAIL", "UPDATE")):
            test_task = speed_task.SpeedTestTask(simulation_task=types.SimpleNamespace(), expected_num_cpu_instructions=1000, max_relative_error=0.03)
            self.assertEqual(test_task.check_simulation_task_result(_make_simulation_task_result(num_cpu_instructions)).result, test_result)
            self.assertEqual(self.update(_make_simulation_task_result(num_cpu_instructions), max_relative_error=0.03)[0].result, update_result)

    def test_a_new_sim_time_limit_replaces_the_entry(self):
        self.update(_make_simulation_task_result(1000), sim_time_limit=None)
        update_result, entries = self.update(_make_simulation_task_result(2000), sim_time_limit="2s")
        self.assertEqual(update_result.result, "UPDATE")
        self.assertEqual([(entry["sim_time_limit"], entry["num_cpu_instructions"]) for entry in entries], [("2s", 2000)])

    def test_the_update_builds_the_mode_of_the_simulations(self):
        builds = []
        self.simulation_project.build = lambda **kwargs: builds.append(kwargs["mode"])
        get_simulation_tasks = speed_task.get_simulation_tasks
        self.addCleanup(setattr, speed_task, "get_simulation_tasks", get_simulation_tasks)
        modes = []
        def get_simulation_tasks_stub(mode=None, **kwargs):
            modes.append(mode)
            return types.SimpleNamespace(simulation_project=self.simulation_project, tasks=[])
        speed_task.get_simulation_tasks = get_simulation_tasks_stub
        # the project selects release mode for its speed tests, and an argument has priority
        self.simulation_project.test_parameters = {"speed": {"defaults": {"mode": "release"}}}
        speed_task.update_speed_test_results(simulation_project=self.simulation_project, build=True)
        speed_task.update_speed_test_results(simulation_project=self.simulation_project, build=True, mode="profile")
        self.assertEqual(modes, ["release", "profile"])
        self.assertEqual(builds, ["release", "profile"])
