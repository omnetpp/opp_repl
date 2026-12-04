#!/usr/bin/env python3
"""
Tests the simulations that a chart test reads, and the split of the chart tests: the inputs of an ``.anf`` file name
the folders and the result files of its simulations, and a split takes the chart tests of whole ``.anf`` files and
runs only the simulations that their inputs name.
"""

import os
import tempfile
import types
import unittest
from unittest import mock

try:
    import matplotlib  # noqa: F401  the chart module needs it
except ImportError:
    raise unittest.SkipTest("the chart tests need matplotlib")

import opp_repl.common.task as task_module
from opp_repl.test.chart import ChartTestTask, MultipleChartTestTasks, get_analysis_simulation_folders, get_analysis_simulation_inputs, is_chart_simulation, reads_simulation

class AnalysisSimulationInputsTestCase(unittest.TestCase):
    def test_the_folder_of_the_file(self):
        self.assertEqual(get_analysis_simulation_folders("showcases/a/A.anf", ["results/*.vec", "results/*.sca"]), ["showcases/a"])
        self.assertEqual(get_analysis_simulation_folders("A.anf", ["results/*.vec"]), ["."])

    def test_an_input_of_another_folder(self):
        self.assertEqual(get_analysis_simulation_inputs("showcases/tsn/gatescheduling/sat/SatShowcase.anf", ["results/SAT-#0.vec", "../eager/results/Eager-#0.vec"]),
                         [("showcases/tsn/gatescheduling/sat", "SAT-#0.vec"), ("showcases/tsn/gatescheduling/eager", "Eager-#0.vec")])

    def test_a_folder_in_the_results_folder(self):
        self.assertEqual(get_analysis_simulation_inputs("showcases/a/A.anf", ["results/General/*.vec"]), [("showcases/a", "*.vec")])

    def test_a_wildcard_in_the_folder_reads_any_name(self):
        self.assertEqual(get_analysis_simulation_inputs("showcases/a/b/B.anf", ["../*/results/*.vec"]), [("showcases/a", None)])

    def test_a_file_without_a_usable_input_reads_its_folder(self):
        self.assertEqual(get_analysis_simulation_inputs("showcases/A.anf", ["/inet/examples/results/*.vec", "../../results/*.vec"]), [("showcases", None)])
        self.assertEqual(get_analysis_simulation_inputs("showcases/A.anf", []), [("showcases", None)])

def make_simulation_task(working_directory, config, index=0, simulation_project=None):
    return types.SimpleNamespace(name=f"{working_directory}/{config}/s{index}", simulation_config=types.SimpleNamespace(
        working_directory=working_directory, ini_file="omnetpp.ini", config=config, simulation_project=simulation_project))

class ReadsSimulationTestCase(unittest.TestCase):
    def test_the_config_names_of_the_result_files(self):
        inputs = get_analysis_simulation_inputs("f/Fragmentation.anf", ["results/TxPower*.sca", "results/DCFfrag-#0.sca", "results/PacketSize*.vec"])
        read = lambda config: reads_simulation(inputs, make_simulation_task("f", config))
        self.assertTrue(read("TxPowerHCFfrag") and read("DCFfrag") and read("PacketSizeDCFfrag"))
        self.assertFalse(read("DCFnofrag") or read("DCFfragblockack") or read("OnlyPacketSizeDCFfrag") or read("ThresholdDCFfrag"))

    def test_any_name(self):
        inputs = get_analysis_simulation_inputs("f/F.anf", ["results/*.vec"])
        self.assertTrue(reads_simulation(inputs, make_simulation_task("f", "Anything")))
        self.assertFalse(reads_simulation(inputs, make_simulation_task("g", "Anything")))

    def test_an_ini_file_that_changes_the_result_names(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "f"))
            with open(os.path.join(folder, "f", "omnetpp.ini"), "w") as f:
                f.write("[General]\noutput-scalar-file = ${resultdir}/${runnumber}.sca\n")
            project = types.SimpleNamespace(get_full_path=lambda path: os.path.join(folder, path))
            inputs = get_analysis_simulation_inputs("f/F.anf", ["results/TxPower*.sca"])
            self.assertTrue(reads_simulation(inputs, make_simulation_task("f", "Other", simulation_project=project)))

    def test_an_included_ini_file(self):
        # an include that sets no result option keeps the names; one that sets it, or that is missing, does not
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "f"))
            files = {"base.ini": "[General]\nsim-time-limit = 1s\n", "study.ini": "include base.ini\n[Config TxPower]\n",
                     "custom.ini": "result-dir = results/${configname}\n", "other.ini": "include custom.ini\n", "broken.ini": "include missing.ini\n"}
            for name, text in files.items():
                with open(os.path.join(folder, "f", name), "w") as f:
                    f.write(text)
            project = types.SimpleNamespace(get_full_path=lambda path: os.path.join(folder, path))
            inputs = get_analysis_simulation_inputs("f/F.anf", ["results/Threshold*.sca"])
            def read(ini_file):
                simulation_task = make_simulation_task("f", "TxPower", simulation_project=project)
                simulation_task.simulation_config.ini_file = ini_file
                return reads_simulation(inputs, simulation_task)
            self.assertEqual([read(ini) for ini in ("study.ini", "other.ini", "broken.ini")], [False, True, True])

def make_chart_test_task(analysis_file_name, inputs, split_weight):
    chart_test_task = ChartTestTask(analysis_file_name, "1", "chart", simulation_inputs=get_analysis_simulation_inputs(analysis_file_name, inputs))
    chart_test_task.split_weight = split_weight
    return chart_test_task

class ChartSplitTestCase(unittest.TestCase):
    def run_splits(self, chart_test_tasks, simulation_tasks, split_count, total_weight):
        multiple_chart_test_tasks = MultipleChartTestTasks(tasks=list(chart_test_tasks), multiple_simulation_tasks=types.SimpleNamespace(tasks=list(simulation_tasks)))
        multiple_chart_test_tasks.split_total_weight = total_weight
        runs = []
        def run(self, **kwargs):
            runs.append(([task.analysis_file_name for task in self.tasks], [task.name for task in self.multiple_simulation_tasks.tasks]))
        with mock.patch.object(task_module.MultipleTasks, "run", run):
            for split_index in range(split_count):
                multiple_chart_test_tasks.run(split_count=split_count, split_index=split_index, output_stream=None)
        self.assertEqual(multiple_chart_test_tasks.multiple_simulation_tasks.tasks, simulation_tasks)
        return runs

    def test_a_split_runs_the_simulations_of_all_input_folders(self):
        sat = make_chart_test_task("g/sat/Sat.anf", ["results/*.sca", "../eager/results/*.sca"], 60.0)
        eager = make_chart_test_task("g/eager/Eager.anf", ["results/*.sca"], 40.0)
        simulation_tasks = [make_simulation_task(folder, "General", index) for folder in ("g/sat", "g/eager", "g/other") for index in range(2)]
        runs = self.run_splits([sat, eager], simulation_tasks, 2, 100.0)
        self.assertEqual(runs, [(["g/sat/Sat.anf"], ["g/sat/General/s0", "g/sat/General/s1", "g/eager/General/s0", "g/eager/General/s1"]),
                                (["g/eager/Eager.anf"], ["g/eager/General/s0", "g/eager/General/s1"])])

    def test_the_files_of_one_folder_go_into_different_splits(self):
        # two .anf files of one folder that read different configs: each split runs only the configs of its file
        txpower = make_chart_test_task("f/TxPower.anf", ["results/TxPower*.sca"], 60.0)
        threshold = make_chart_test_task("f/Threshold.anf", ["results/Threshold*.sca"], 40.0)
        simulation_tasks = [make_simulation_task("f", config) for config in ("TxPowerDCF", "TxPowerHCF", "ThresholdDCF", "Unread")]
        runs = self.run_splits([txpower, threshold], simulation_tasks, 2, 100.0)
        self.assertEqual(runs, [(["f/TxPower.anf"], ["f/TxPowerDCF/s0", "f/TxPowerHCF/s0"]), (["f/Threshold.anf"], ["f/ThresholdDCF/s0"])])

    def test_a_simulation_below_a_folder(self):
        chart_test_task = make_chart_test_task("g/sat/Sat.anf", ["results/*.sca", "../eager/results/*.sca"], 1.0)
        self.assertTrue(is_chart_simulation(chart_test_task, make_simulation_task("g/eager/sub", "General")))
        self.assertFalse(is_chart_simulation(chart_test_task, make_simulation_task("g/eagerness", "General")))

if __name__ == "__main__":
    unittest.main()
