#!/usr/bin/env python3
"""
Tests how the fingerprint test and the fingerprint update treat a run that a time limit stops, and a run whose
simulation did not start.

The tests build and run no simulation. The output of Cmdenv is a copy of real output; a stub takes the place
of the run of the simulation task.
"""

import importlib
import io
import tempfile
import types
import unittest

from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.fingerprint import Fingerprint
from opp_repl.simulation.project import SimulationProject
from opp_repl.simulation.task import SimulationTask, SimulationTaskResult

# the package attribute opp_repl.test.fingerprint is not this package after the star imports
fingerprint_task = importlib.import_module("opp_repl.test.fingerprint.task")

# the end of a run of examples/mrp LargeNetworkWithTraffic -r 15 with --cpu-time-limit=2s
cpu_time_limit_stdout = """
<!> CPU time limit reached -- at t=0.710039s, event #1167360

Calling finish() at end of Run #15...

<!> Fingerprint mismatch! calculated: b1b6-a675/tplx, expected: e432-18b7/tplx
"""

sim_time_limit_stdout = """
<!> Simulation time limit reached -- at t=2.2s, event #4634112

Calling finish() at end of Run #15...

<!> Fingerprint mismatch! calculated: b1b6-a675/tplx, expected: e432-18b7/tplx
"""

def _make_simulation_task_result(stdout):
    return SimulationTaskResult(subprocess_result=types.SimpleNamespace(stdout=stdout, stderr="", returncode=0))

def _make_test_task():
    return fingerprint_task.FingerprintTestTask(simulation_task=types.SimpleNamespace(), sim_time_limit="2.2s", ingredients="tplx",
                                                fingerprint=Fingerprint("e432-18b7", "tplx"), test_result="PASS")

class TimeLimitTestCase(unittest.TestCase):
    def test_the_simulation_result_keeps_the_message_of_the_time_limit(self):
        simulation_task_result = _make_simulation_task_result(cpu_time_limit_stdout)
        self.assertEqual(simulation_task_result.time_limit_reached, "CPU time limit reached")
        self.assertEqual(simulation_task_result.last_simulation_time, "0.710039s")
        self.assertEqual(simulation_task_result.last_event_number, 1167360)
        simulation_task_result = _make_simulation_task_result(sim_time_limit_stdout)
        self.assertEqual(simulation_task_result.time_limit_reached, "Simulation time limit reached")
        self.assertEqual(simulation_task_result.last_simulation_time, "2.2s")

    def test_a_cpu_time_limit_gives_an_error_and_no_mismatch(self):
        test_result = _make_test_task().check_simulation_task_result(_make_simulation_task_result(cpu_time_limit_stdout))
        self.assertEqual(test_result.result, "ERROR")
        self.assertEqual(test_result.reason, "CPU time limit reached at t=0.710039s")
        self.assertIsNone(test_result.calculated_fingerprint)
        self.assertFalse(test_result.fingerprint_mismatch)
        self.assertNotIn("calculated", test_result.get_description())
        self.assertIn("the run stopped before its sim-time-limit 2.2s", test_result.get_description())
        self.assertNotIn("<No error message>", test_result.get_description())

    def test_a_realtime_limit_gives_an_error(self):
        stdout = cpu_time_limit_stdout.replace("CPU time limit reached", "Realtime limit reached")
        test_result = _make_test_task().check_simulation_task_result(_make_simulation_task_result(stdout))
        self.assertEqual(test_result.result, "ERROR")
        self.assertEqual(test_result.reason, "Realtime limit reached at t=0.710039s")

    def test_the_sim_time_limit_still_gives_a_mismatch(self):
        test_result = _make_test_task().check_simulation_task_result(_make_simulation_task_result(sim_time_limit_stdout))
        self.assertEqual(test_result.result, "FAIL")
        self.assertEqual(test_result.reason, "Fingerprint mismatch")
        self.assertTrue(test_result.fingerprint_mismatch)
        self.assertIn("calculated b1b6-a675/tplx (correct e432-18b7/tplx)", test_result.get_description())

    def test_a_cpu_time_limit_gives_an_update_error_that_stores_nothing(self):
        simulation_task = types.SimpleNamespace(sim_time_limit="2.2s", run_protected=lambda **kwargs: _make_simulation_task_result(cpu_time_limit_stdout))
        update_task = fingerprint_task.FingerprintUpdateTask(simulation_task=simulation_task, ingredients_list=["tplx"])
        update_result = update_task.run_protected(output_stream=io.StringIO())
        self.assertEqual(update_result.result, "ERROR")
        self.assertEqual(update_result.reason, "CPU time limit reached at t=0.710039s")
        self.assertEqual(update_result.error_message, "the run stopped before its sim-time-limit 2.2s")
        self.assertEqual(update_result.ingredient_updates, [])

def _raise_file_not_found(**kwargs):
    # what subprocess raises for a working directory that does not exist
    raise FileNotFoundError(2, "No such file or directory")

class ConfigWhoseRunsCannotBeCountedTestCase(unittest.TestCase):
    """A config whose runs opp_run cannot count, for example because it extends a config that does not exist."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        simulation_project = SimulationProject(name="fingerprint_test", root_folder=folder.name)
        simulation_config = SimulationConfig(simulation_project, "examples/x", config="C", sim_time_limit="5s", num_runs_error="<!> Error: No such config: Missing\n")
        self.simulation_task = SimulationTask(simulation_config=simulation_config, run_number=0, sim_time_limit="5s", build=False)
        self.reason = "Cannot count the runs of the config: <!> Error: No such config: Missing"

    def test_the_simulation_gives_error_with_the_error_of_opp_run(self):
        result = self.simulation_task.run(output_stream=io.StringIO())
        self.assertEqual((result.result, result.reason, result.error_message), ("ERROR", self.reason, "<!> Error: No such config: Missing\n"))

    def test_the_fingerprint_test_gives_error(self):
        task = fingerprint_task.FingerprintTestTask(simulation_task=self.simulation_task, sim_time_limit="5s", ingredients="tplx", fingerprint=Fingerprint("1111-1111", "tplx"), test_result="PASS")
        result = task.run(output_stream=io.StringIO())
        self.assertEqual((result.result, result.expected, result.reason), ("ERROR", False, self.reason))

    def test_the_fingerprint_update_gives_error(self):
        task = fingerprint_task.FingerprintUpdateTask(simulation_task=self.simulation_task, ingredients_list=["tplx"])
        result = task.run(output_stream=io.StringIO())
        self.assertEqual((result.result, result.reason), ("ERROR", self.reason))

class SimulationThatDidNotStartTestCase(unittest.TestCase):
    """A simulation that raised an exception before opp_run started, for example in a working directory that is gone."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        simulation_project = SimulationProject(name="fingerprint_test", root_folder=folder.name)
        self.simulation_task = SimulationTask(simulation_config=SimulationConfig(simulation_project, "examples/gone"), run_number=0, sim_time_limit="5s", build=False)
        self.simulation_task.run_protected = _raise_file_not_found

    def test_the_error_names_the_exception(self):
        result = self.simulation_task.run(output_stream=io.StringIO())
        self.assertEqual((result.result, result.reason, result.error_message), ("ERROR", "Exception during task execution", "FileNotFoundError(2, 'No such file or directory')"))

    def test_each_ingredient_of_a_group_reports_the_error_of_the_simulation(self):
        group = fingerprint_task.FingerprintTestGroupTask(sim_time_limit="5s", tasks=[fingerprint_task.FingerprintTestTask(simulation_task=self.simulation_task, sim_time_limit="5s", ingredients=ingredients,
                                                                                                                           fingerprint=Fingerprint("1111-1111", ingredients), test_result="PASS")
                                                                                      for ingredients in ["tplx", "~tNl"]])
        results = group.run(output_stream=io.StringIO())
        self.assertEqual([(result.result, result.expected, result.reason, result.error_message) for result in results.results],
                         [("ERROR", False, "Exception during task execution", "FileNotFoundError(2, 'No such file or directory')")] * 2)
