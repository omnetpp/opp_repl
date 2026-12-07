#!/usr/bin/env python3
"""
Tests the verdict of the speed test.

The tests build and run no simulation: a stub takes the place of the run of the simulation task.
"""

import importlib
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
