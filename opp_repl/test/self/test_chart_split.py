#!/usr/bin/env python3
"""
Tests the folders of the simulations that a chart test reads, and the split of the chart tests: a split runs the
simulations of all folders that its chart tests read, also the folders of the input patterns of their ``.anf`` files.
"""

import types
import unittest
from unittest import mock

try:
    import matplotlib  # noqa: F401  the chart module needs it
except ImportError:
    raise unittest.SkipTest("the chart tests need matplotlib")

import opp_repl.common.task as task_module
from opp_repl.test.chart import ChartTestTask, MultipleChartTestTasks, get_analysis_simulation_folders, is_chart_simulation

class AnalysisSimulationFoldersTestCase(unittest.TestCase):
    def test_the_folder_of_the_file(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/a/A.anf", ["results/*.vec", "results/*.sca"]), ["showcases/a"])
        self.assertEqual(get_analysis_simulation_folders("A.anf", ["results/*.vec"]), ["."])

    def test_an_input_of_another_folder(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/tsn/gatescheduling/sat/SatShowcase.anf", ["results/SAT-#0.vec", "../eager/results/Eager-#0.vec"]),
                         ["showcases/tsn/gatescheduling/sat", "showcases/tsn/gatescheduling/eager"])

    def test_a_folder_in_the_results_folder(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/a/A.anf", ["results/General/*.vec"]), ["showcases/a"])

    def test_a_wildcard_ends_the_folder(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/a/b/B.anf", ["../*/results/*.vec"]), ["showcases/a/b", "showcases/a"])

    def test_no_folder_for_a_workspace_path_or_a_path_outside_the_project(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/A.anf", ["/inet/examples/results/*.vec", "../../results/*.vec"]), ["showcases"])

def make_chart_test_task(analysis_file_name, simulation_folders, split_weight):
    chart_test_task = ChartTestTask(analysis_file_name, "1", "chart", simulation_folders=simulation_folders)
    chart_test_task.split_weight = split_weight
    return chart_test_task

def make_simulation_task(working_directory, index):
    return types.SimpleNamespace(name=f"{working_directory}/s{index}", simulation_config=types.SimpleNamespace(working_directory=working_directory))

class ChartSplitTestCase(unittest.TestCase):
    def test_a_split_runs_the_simulations_of_all_input_folders(self):
        sat = make_chart_test_task("g/sat/Sat.anf", ["g/sat", "g/eager"], 60.0)
        eager = make_chart_test_task("g/eager/Eager.anf", ["g/eager"], 40.0)
        simulation_tasks = [make_simulation_task(folder, index) for folder in ("g/sat", "g/eager", "g/other") for index in range(2)]
        multiple_chart_test_tasks = MultipleChartTestTasks(tasks=[sat, eager], multiple_simulation_tasks=types.SimpleNamespace(tasks=list(simulation_tasks)))
        multiple_chart_test_tasks.split_total_weight = 100.0
        runs = []
        def run(self, **kwargs):
            runs.append(([task.analysis_file_name for task in self.tasks], [task.name for task in self.multiple_simulation_tasks.tasks]))
        with mock.patch.object(task_module.MultipleTasks, "run", run):
            for split_index in range(2):
                multiple_chart_test_tasks.run(split_count=2, split_index=split_index, output_stream=None)
        self.assertEqual(runs, [(["g/sat/Sat.anf"], ["g/sat/s0", "g/sat/s1", "g/eager/s0", "g/eager/s1"]),
                                (["g/eager/Eager.anf"], ["g/eager/s0", "g/eager/s1"])])
        self.assertEqual(multiple_chart_test_tasks.multiple_simulation_tasks.tasks, simulation_tasks)

    def test_a_simulation_below_a_folder(self):
        chart_test_task = make_chart_test_task("g/sat/Sat.anf", ["g/sat", "g/eager"], 1.0)
        self.assertTrue(is_chart_simulation(chart_test_task, make_simulation_task("g/eager/sub", 0)))
        self.assertFalse(is_chart_simulation(chart_test_task, make_simulation_task("g/eagerness", 0)))

if __name__ == "__main__":
    unittest.main()
