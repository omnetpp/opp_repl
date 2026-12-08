#!/usr/bin/env python3
"""
Tests of the comparison of two scalar result frames with infinite and NaN values, and of the
comparison of the text of two result files that comes before it.

The tests build and run no simulation. They make a stored and a current frame of scalar results,
as the statistical test reads them from its two result files, and call the comparison and the
verdict of the statistical test. For the text, they write the two result files.
"""

import math
import os
import tempfile
import unittest
from unittest import mock

import pandas

import opp_repl.test.statistical as statistical_module
from opp_repl.common.util import compare_scalar_dataframes, relative_error, symmetric_relative_error, unbounded_relative_error
from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.project import SimulationProject
from opp_repl.test.statistical import StatisticalResultsUpdateTask, StatisticalTestTask, StatisticalTestTaskResult

INF = float("inf")
NAN = float("nan")

def _make_frame(values):
    """Makes a scalar result frame with one row for each name of the dictionary."""
    return pandas.DataFrame([dict(experiment="General", measurement="#0", replication="#0", module="Net.host", name=name, value=value) for name, value in values.items()],
                            columns=["experiment", "measurement", "replication", "module", "name", "value"])

def _compare(stored, current, **kwargs):
    return compare_scalar_dataframes(_make_frame(stored), _make_frame(current), suffixes=("_stored", "_current"), **kwargs)

def _get_names(frame):
    return list(frame["name"])

def _get_errors(frame, name):
    row = frame[frame["name"] == name].iloc[0]
    return row["absolute_error"], row["relative_error"], row["unbounded_relative_error"]

class ErrorFunctionsTestCase(unittest.TestCase):
    def test_a_value_that_goes_to_or_from_infinity_has_an_infinite_error_with_the_sign_of_the_change(self):
        for old, new, sign in [(4294967295.0, INF, 1), (-5.0, INF, 1), (0.0, INF, 1), (5.0, -INF, -1),
                               (INF, 4294967295.0, -1), (-INF, 5.0, 1), (INF, 0.0, -1), (INF, -INF, -1), (-INF, INF, 1)]:
            with self.subTest(old=old, new=new):
                self.assertEqual(relative_error(old, new), INF)
                self.assertEqual(symmetric_relative_error(old, new), 2.0 * sign)
                self.assertEqual(unbounded_relative_error(old, new), sign * INF)

    def test_the_same_values_have_no_error(self):
        for value in [3.0, 0.0, INF, -INF, NAN]:
            with self.subTest(value=value):
                self.assertEqual(relative_error(value, value), 0.0)
                self.assertEqual(symmetric_relative_error(value, value), 0.0)
                self.assertEqual(unbounded_relative_error(value, value), 0.0)

    def test_a_nan_against_another_value_has_a_nan_error(self):
        for old, new in [(NAN, 1.0), (1.0, NAN), (NAN, 0.0), (0.0, NAN), (NAN, INF), (INF, NAN)]:
            with self.subTest(old=old, new=new):
                self.assertTrue(math.isnan(relative_error(old, new)))
                self.assertTrue(math.isnan(symmetric_relative_error(old, new)))
                self.assertTrue(math.isnan(unbounded_relative_error(old, new)))

    def test_the_errors_of_finite_values(self):
        self.assertEqual(relative_error(2.0, 3.0), 0.5)
        self.assertEqual(relative_error(-2.0, 3.0), 2.5)
        self.assertEqual(relative_error(0.0, 5.0), INF)
        self.assertAlmostEqual(symmetric_relative_error(2.0, 3.0), 0.4)
        self.assertEqual(symmetric_relative_error(0.0, 5.0), 2.0)
        self.assertAlmostEqual(unbounded_relative_error(2.0, 3.0), 2.0 * math.atanh(0.2))
        self.assertEqual(unbounded_relative_error(0.0, 5.0), INF)

class ScalarComparisonTestCase(unittest.TestCase):
    def test_a_value_that_goes_to_infinity_is_a_difference_with_an_infinite_error(self):
        comparison = _compare({"a": 4294967295.0}, {"a": INF})
        self.assertEqual(_get_names(comparison.different), ["a"])
        self.assertEqual(_get_errors(comparison.different, "a"), (INF, INF, INF))
        self.assertTrue(comparison.only_stored.empty)
        self.assertTrue(comparison.only_current.empty)

    def test_a_value_that_goes_from_infinity_is_a_difference_with_an_infinite_error(self):
        comparison = _compare({"a": INF}, {"a": 4294967295.0})
        self.assertEqual(_get_names(comparison.different), ["a"])
        self.assertEqual(_get_errors(comparison.different, "a"), (INF, INF, -INF))
        self.assertTrue(comparison.only_stored.empty)
        self.assertTrue(comparison.only_current.empty)

    def test_a_value_that_goes_from_infinity_to_minus_infinity_is_a_difference(self):
        comparison = _compare({"a": INF, "b": -INF}, {"a": -INF, "b": INF})
        self.assertEqual(_get_errors(comparison.different, "a"), (INF, INF, -INF))
        self.assertEqual(_get_errors(comparison.different, "b"), (INF, INF, INF))

    def test_the_same_infinity_is_equal(self):
        comparison = _compare({"a": INF, "b": -INF, "c": 1.0}, {"a": INF, "b": -INF, "c": 2.0})
        self.assertEqual(_get_names(comparison.different), ["c"])
        self.assertEqual(sorted(_get_names(comparison.identical)), ["a", "b"])

    def test_nan_on_both_sides_is_equal(self):
        comparison = _compare({"a": NAN, "b": 1.0}, {"a": NAN, "b": 2.0})
        self.assertEqual(_get_names(comparison.different), ["b"])
        self.assertEqual(_get_names(comparison.identical), ["a"])
        self.assertTrue(comparison.only_stored.empty)
        self.assertTrue(comparison.only_current.empty)

    def test_nan_against_a_number_is_a_difference_and_not_a_missing_row(self):
        comparison = _compare({"a": NAN, "b": 1.0}, {"a": 2.0, "b": NAN})
        self.assertEqual(sorted(_get_names(comparison.different)), ["a", "b"])
        self.assertTrue(comparison.only_stored.empty)
        self.assertTrue(comparison.only_current.empty)
        for name in ["a", "b"]:
            self.assertTrue(all(math.isnan(error) for error in _get_errors(comparison.different, name)))

    def test_a_row_that_one_side_lacks_is_only_stored_or_only_current_also_with_a_nan_value(self):
        comparison = _compare({"a": 1.0, "b": NAN, "c": 1.0}, {"c": 1.0, "d": 2.0, "e": NAN})
        self.assertEqual(sorted(_get_names(comparison.only_stored)), ["a", "b"])
        self.assertEqual(sorted(_get_names(comparison.only_current)), ["d", "e"])
        self.assertEqual(_get_names(comparison.identical), ["c"])
        self.assertTrue(comparison.different.empty)

    def test_the_default_suffixes_give_only_1_and_only_2(self):
        comparison = compare_scalar_dataframes(_make_frame({"a": NAN, "b": NAN, "c": INF}), _make_frame({"b": NAN, "c": 1.0, "d": NAN}))
        self.assertEqual(_get_names(comparison.only_1), ["a"])
        self.assertEqual(_get_names(comparison.only_2), ["d"])
        self.assertEqual(_get_names(comparison.identical), ["b"])
        self.assertEqual(_get_errors(comparison.different, "c"), (INF, INF, -INF))

    def test_the_frames_of_the_result_have_no_column_of_the_merge(self):
        comparison = _compare({"a": 1.0, "b": 1.0, "c": 1.0}, {"a": 2.0, "c": 1.0, "d": 1.0})
        columns = ["experiment", "measurement", "replication", "module", "name", "value_stored", "value_current"]
        self.assertEqual(list(comparison.only_stored.columns), columns)
        self.assertEqual(list(comparison.only_current.columns), columns)
        self.assertEqual(list(comparison.different.columns), columns + ["absolute_error", "relative_error", "unbounded_relative_error"])

    def test_the_differences_are_sorted_by_the_absolute_error_with_the_rows_with_a_nan_error_last(self):
        comparison = _compare({"nan": NAN, "small": 1.0, "up": 1.0, "down": INF}, {"nan": 1.0, "small": 1.5, "up": INF, "down": 1.0})
        self.assertEqual(_get_names(comparison.different)[2:], ["small", "nan"])
        self.assertEqual(sorted(_get_names(comparison.different)[:2]), ["down", "up"])

    def test_a_threshold_does_not_hide_a_difference_with_an_infinite_or_a_nan_error(self):
        comparison = _compare({"up": 1.0, "nan": NAN, "small": 1.0}, {"up": INF, "nan": 1.0, "small": 1.0000001}, unbounded_relative_error_threshold=1e-3)
        self.assertEqual(sorted(_get_names(comparison.different)), ["nan", "up"])
        self.assertEqual(comparison.num_below_threshold, 1)

class StatisticalVerdictTestCase(unittest.TestCase):
    def _make_result(self, stored, current, **kwargs):
        result = StatisticalTestTaskResult()
        result.stored_df = _make_frame(stored)
        result.current_df = _make_frame(current)
        return result.recheck(**kwargs)

    def test_a_test_whose_values_go_to_infinity_and_nan_fails_with_its_details(self):
        # the INET tests with the values 4294967295, inf and nan ended with an error ("Encountered all NA values") of idxmax()
        result = self._make_result({"a": 4294967295.0, "b": 4294967295.0}, {"a": INF, "b": NAN})
        self.assertEqual(result.result, "FAIL")
        self.assertIn("2 different", result.reason)
        self.assertIn("name = a", result.reason)
        self.assertIn("value_current = inf", result.reason)
        self.assertIn("unbounded_relative_error = inf", result.reason)

    def test_a_test_whose_changed_rows_all_have_a_nan_error_fails_with_its_first_changed_row(self):
        result = self._make_result({"a": NAN, "b": 1.0, "c": 3.0}, {"a": 2.0, "b": NAN, "c": 3.0})
        self.assertEqual(result.result, "FAIL")
        self.assertIn("2 different", result.reason)
        self.assertIn("largest difference: ", result.reason)
        self.assertIn("name = a", result.reason)
        self.assertNotIn("only_stored", result.reason)
        self.assertNotIn("only_current", result.reason)

    def test_the_largest_difference_is_the_largest_absolute_error(self):
        result = self._make_result({"a": 1.0, "b": 1.0, "c": 1.0}, {"a": 2.0, "b": 0.1, "c": 1.1})
        self.assertEqual(result.result, "FAIL")
        self.assertIn("name = b", result.reason)

    def test_an_infinite_error_is_the_largest_difference(self):
        result = self._make_result({"a": 1.0, "b": 1.0, "c": NAN}, {"a": 1000.0, "b": -INF, "c": 1.0})
        self.assertIn("name = b", result.reason)

    def test_a_test_whose_values_are_infinite_and_nan_on_both_sides_passes(self):
        result = self._make_result({"a": INF, "b": NAN, "c": -INF, "d": 1.0}, {"a": INF, "b": NAN, "c": -INF, "d": 1.0})
        self.assertEqual(result.result, "PASS")
        self.assertEqual(result.reason, "4 compared")

    def test_a_threshold_keeps_the_fail_of_a_difference_with_an_infinite_error(self):
        result = self._make_result({"a": 1.0, "b": 1.0}, {"a": INF, "b": 1.0000001}, unbounded_relative_error_threshold=1e-3)
        self.assertEqual(result.result, "FAIL")
        self.assertIn("1 below threshold", result.reason)
        self.assertIn("name = a", result.reason)

def _make_result_text(values, process_id=1, replication="#0"):
    """Makes the text of a scalar result file: the lines of the run, which have its date and process number, and one scalar for each name of the dictionary."""
    lines = ["version 3", f"run General-0-20261208-17:33:30-{process_id}", "attr experiment General", 'attr measurement ""', f"attr processid {process_id}", f"attr replication {replication}",
             f"config sim-time-limit {process_id}s", ""]
    return "\n".join(lines + [f"scalar Net.host {name} {value}" for name, value in values.items()]) + "\n"

def _read_frame(file_name):
    """Reads a file of _make_result_text() as the statistical test does with the omnetpp Python package."""
    with open(file_name) as file:
        rows = [line.split() for line in file if line.startswith("scalar ")]
    return _make_frame({name: float(value) for _, _, name, value in rows})

class ResultTextTestCase(unittest.TestCase):
    """The statistical test and update make the data frames only when the two result files have a different text."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        simulation_project = SimulationProject(name="demo", root_folder=self.folder.name, statistics_folder="statistics")
        self.simulation_config = SimulationConfig(simulation_project, "simulations/demo", "omnetpp.ini", "General", num_runs=1)
        for folder in ["results", "statistics"]:
            os.makedirs(self._get_folder(folder))

    def _get_folder(self, folder):
        return os.path.join(self.folder.name, "statistics/simulations/demo" if folder == "statistics" else "simulations/demo/results")

    def _check(self, task_class, stored, current):
        """Returns the result of the task for the two texts, and the number of data frames that it read."""
        task = task_class(simulation_config=self.simulation_config, run_number=0)
        for folder, text in [("statistics", stored), ("results", current)]:
            if text is not None:
                with open(os.path.join(self._get_folder(folder), task.get_result_file_name("sca")), "w") as file:
                    file.write(text)
        with mock.patch.object(statistical_module, "run_command_with_logging"), \
             mock.patch.object(statistical_module, "_read_scalar_result_file", side_effect=_read_frame) as read_scalar_result_file:
            task_result = task.check_simulation_task_result(None)
        return task_result, read_scalar_result_file.call_count

    def _assert_results(self, stored, current, test_result, update_result, num_frames):
        for task_class, result in [(StatisticalTestTask, test_result), (StatisticalResultsUpdateTask, update_result)]:
            with self.subTest(task_class=task_class.__name__):
                task_result, num_read_frames = self._check(task_class, stored, current)
                self.assertEqual((task_result.result, num_read_frames), (result, num_frames))

    def test_the_same_results_of_two_runs_need_no_data_frames(self):
        values = {"a": "1.5", "b": "nan", "c": "inf"}
        self._assert_results(_make_result_text(values, process_id=1), _make_result_text(values, process_id=2), "PASS", "KEEP", 0)

    def test_two_files_without_results_need_no_data_frames(self):
        self._assert_results(_make_result_text({}, process_id=1), _make_result_text({}, process_id=2), "PASS", "KEEP", 0)

    def test_the_same_values_in_another_number_format(self):
        self._assert_results(_make_result_text({"a": "3.7835960592918001"}), _make_result_text({"a": "3.7835960592918"}), "PASS", "KEEP", 2)

    def test_another_value(self):
        self._assert_results(_make_result_text({"a": "1", "b": "2"}), _make_result_text({"a": "1", "b": "3"}), "FAIL", "UPDATE", 2)

    def test_a_missing_result_at_the_start_and_at_the_end(self):
        for values in [{"b": "2"}, {"a": "1"}, {}]:
            with self.subTest(values=values):
                self._assert_results(_make_result_text({"a": "1", "b": "2"}), _make_result_text(values), "FAIL", "UPDATE", 2)

    def test_no_stored_file(self):
        self._assert_results(None, _make_result_text({"a": "1"}), "ERROR", "INSERT", 0)

    def test_a_run_attribute_that_is_a_column_of_the_data_frame_is_a_part_of_the_text(self):
        _, num_read_frames = self._check(StatisticalTestTask, _make_result_text({"a": "1"}, replication="#0"), _make_result_text({"a": "1"}, replication="#1"))
        self.assertEqual(num_read_frames, 2)

    def test_a_recheck_keeps_the_verdict_of_the_same_text(self):
        task_result, _ = self._check(StatisticalTestTask, _make_result_text({"a": "1"}), _make_result_text({"a": "1"}))
        self.assertEqual((task_result.stored_df, task_result.current_df, task_result.comparison), (None, None, None))
        self.assertEqual(task_result.recheck(exclude_name_filter="a").result, "PASS")

if __name__ == "__main__":
    unittest.main()
