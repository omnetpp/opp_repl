#!/usr/bin/env python3
"""
Tests the result of a fingerprint test task that runs by itself, for example as the only selected ingredient of its
group, when its simulation does not end with DONE: the store gives the expected result, as in the run of a group.
"""

import types
import unittest

from opp_repl.simulation.fingerprint import Fingerprint
from opp_repl.test.fingerprint.task import FingerprintTestTask

def make_simulation_result(result):
    # a simulation that stops in its initialization; the expected result of a simulation is DONE
    return types.SimpleNamespace(result=result, expected_result="DONE", expected=result == "DONE", reason="Non-zero exit code: 1",
                                 time_limit_reached=None, last_simulation_time="0s", elapsed_wall_time=None,
                                 subprocess_result=types.SimpleNamespace(stdout="", stderr="<!> Error: the run stops"))

def make_task(test_result, simulation_result):
    simulation_task = types.SimpleNamespace(simulation_config=types.SimpleNamespace(user_interface=None), user_interface=None,
                                            run_protected=lambda **kwargs: simulation_result)
    return FingerprintTestTask(simulation_task=simulation_task, sim_time_limit="5s", ingredients="tplx",
                               fingerprint=Fingerprint("1111-1111", "tplx"), test_result=test_result)

class SingleFingerprintTestTaskTestCase(unittest.TestCase):
    def test_an_expected_error(self):
        result = make_task("ERROR", make_simulation_result("ERROR")).run_protected()
        self.assertEqual((result.result, result.expected_result, result.expected), ("ERROR", "ERROR", True))

    def test_an_unexpected_error(self):
        result = make_task("PASS", make_simulation_result("ERROR")).run_protected()
        self.assertEqual((result.result, result.expected_result, result.expected), ("ERROR", "PASS", False))

    def test_a_cancel(self):
        result = make_task("PASS", make_simulation_result("CANCEL")).run_protected()
        self.assertEqual(result.result, "CANCEL")

if __name__ == "__main__":
    unittest.main()
