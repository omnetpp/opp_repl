#!/usr/bin/env python3
"""
Tests the sanitizer test of a simulation that does not run.

The tests build and run no simulation.
"""

import io
import tempfile
import unittest

from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.project import SimulationProject
from opp_repl.simulation.task import SimulationTask
from opp_repl.test.sanitizer import SanitizerTestTask

class SanitizerTestOfASimulationThatDoesNotRunTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.simulation_project = SimulationProject(name="sanitizer_test", root_folder=folder.name)

    def run_test(self, simulation_config):
        task = SanitizerTestTask(simulation_task=SimulationTask(simulation_config=simulation_config, run_number=0, build=False))
        result = task.run(output_stream=io.StringIO())
        return (result.result, result.expected, result.reason)

    def test_an_unbounded_simulation_is_skipped(self):
        self.assertEqual(self.run_test(SimulationConfig(self.simulation_project, "examples/x")), ("SKIP", True, "Unbounded simulation"))

    def test_a_simulation_of_a_disabled_feature_is_skipped(self):
        simulation_config = SimulationConfig(self.simulation_project, "examples/x", sim_time_limit="1s", disabled_feature="FeatureB")
        self.assertEqual(self.run_test(simulation_config), ("SKIP", True, "Disabled feature FeatureB"))

if __name__ == "__main__":
    unittest.main()
