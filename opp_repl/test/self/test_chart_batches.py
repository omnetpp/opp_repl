#!/usr/bin/env python3
"""
Tests the batches of the chart tests: one process does several runs of a simulation config with many runs.
"""

import types
import unittest
from unittest import mock

try:
    import matplotlib  # noqa: F401  the chart module needs it
except ImportError:
    raise unittest.SkipTest("the chart tests need matplotlib")

import opp_repl.simulation.task as task_module
import opp_repl.test.chart as chart_module
from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.task import SimulationTask
from opp_repl.test.chart import get_simulation_batches, reads_simulation

def make_simulation_tasks(config, run_numbers, working_directory="showcases/a", **kwargs):
    project = types.SimpleNamespace(get_full_path=lambda path: path, get_executable=lambda mode: "opp_run", get_default_args=lambda: [],
                                    opp_env_workspace=None, get_hash=lambda **kwargs: b"")
    simulation_config = SimulationConfig(project, working_directory, config=config, sim_time_limit="1s")
    return [SimulationTask(simulation_config=simulation_config, run_number=run_number, sim_time_limit="1s", build=False, **kwargs) for run_number in run_numbers]

def get_run_numbers(simulation_tasks):
    return [(simulation_task.simulation_config.config, simulation_task.run_number) for simulation_task in simulation_tasks]

class SimulationBatchesTestCase(unittest.TestCase):
    def test_no_batches_without_a_batch_size(self):
        simulation_tasks = make_simulation_tasks("Study", range(100))
        self.assertIs(get_simulation_batches(simulation_tasks, None), simulation_tasks)

    def test_only_a_config_with_enough_runs_has_batches(self):
        simulation_tasks = make_simulation_tasks("Large", range(120)) + make_simulation_tasks("Small", range(2)) + make_simulation_tasks("Exact", range(50))
        self.assertEqual(get_run_numbers(get_simulation_batches(simulation_tasks, 50)),
                         [("Large", "0..49"), ("Large", "50..99"), ("Large", "100..119"), ("Small", 0), ("Small", 1), ("Exact", "0..49")])

    def test_runs_with_gaps(self):
        self.assertEqual(get_run_numbers(get_simulation_batches(make_simulation_tasks("Study", [0, 1, 4, 5, 6, 7, 9]), 3)),
                         [("Study", "0,1,4"), ("Study", "5..7"), ("Study", "9")])

    def test_the_same_config_name_in_two_folders(self):
        simulation_tasks = make_simulation_tasks("General", range(2)) + make_simulation_tasks("General", range(2), working_directory="showcases/b")
        self.assertEqual([batch.simulation_config.working_directory for batch in get_simulation_batches(simulation_tasks, 2)], ["showcases/a", "showcases/b"])

    def test_a_chart_reads_a_batch_as_its_runs(self):
        batch, = get_simulation_batches(make_simulation_tasks("Study", range(5)), 5)
        with mock.patch.object(chart_module, "has_custom_result_names", return_value=False):
            self.assertTrue(reads_simulation([("showcases/a", "Study*.sca")], batch))
            self.assertFalse(reads_simulation([("showcases/a", "Other*.sca")], batch))

    def test_the_command_line_of_a_batch(self):
        batch, = get_simulation_batches(make_simulation_tasks("Study", range(5), mode="release", inifile_entries=["record-eventlog=false"]), 5)
        runner = mock.Mock()
        runner.return_value.run.return_value = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(task_module, "SubprocessSimulationRunner", runner):
            self.assertEqual(batch.run_protected().result, "DONE")
        _, args = runner.return_value.run.call_args.args
        self.assertEqual(args, ["opp_run", "-s", "-u", "Cmdenv", "-f", "omnetpp.ini", "-c", "Study", "-r", "0..4", "--record-eventlog=false",
                                "--cmdenv-stop-batch-on-error=false", "--sim-time-limit", "1s"])
        self.assertEqual(batch.get_parameters_string(), "showcases/a -c Study -r 0..4 for 1s")

class ChartTestBatchSizeTestCase(unittest.TestCase):
    def get_batch_size(self, **kwargs):
        project = types.SimpleNamespace(test_parameters={"chart": {"defaults": {"batch_size": 50}}})
        with mock.patch.object(chart_module, "check_test_baseline"), mock.patch.object(chart_module, "write_chart_test_members"), \
             mock.patch("opp_repl.test.test_map.select.apply_test_map_options", side_effect=lambda kind, tasks, kwargs, **options: kwargs), \
             mock.patch.object(chart_module, "get_chart_test_tasks") as get_chart_test_tasks:
            chart_module.run_chart_tests(simulation_project=project, **kwargs)
        return get_chart_test_tasks.call_args.kwargs["batch_size"]

    def test_the_default_of_the_project(self):
        self.assertEqual(self.get_batch_size(), 50)
        self.assertIsNone(self.get_batch_size(batch_size=None))

    def test_no_batches_with_test_map_records(self):
        self.assertIsNone(self.get_batch_size(test_map_records="records"))

if __name__ == "__main__":
    unittest.main()
