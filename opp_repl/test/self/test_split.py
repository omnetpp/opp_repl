#!/usr/bin/env python3
"""
Tests the split of a run by time: the LPT assignment, the number of used splits, the weights of the
tests from the map, the round-robin fallback, and the ``splits`` field of the selection JSON.
"""

import types
import unittest

from opp_repl.common.task import MultipleTasks, Task, get_group_split, get_split_plan, get_split_used
from opp_repl.test.test_map.select import TestSelection, KindSelection, get_split_summary, get_split_weights, set_split_weights

class NamedTask(Task):
    def __init__(self, name, weight=None):
        super().__init__()
        self.name = name
        if weight is not None:
            self.split_weight = weight

    def get_description(self):
        return self.name

    def run_protected(self, **kwargs):
        return self.task_result_class(task=self, result="DONE")

class OppLikeTask(NamedTask):
    """A task with the description of each opp test and the name of its .test file in the test map."""
    def get_description(self):
        return "test"

    def get_test_map_name(self):
        return f"tests/x/{self.name}.test"

def make_multiple(weights, total=None):
    multiple = MultipleTasks(tasks=[NamedTask(name, weight) for name, weight in weights.items()], name="x test")
    if total is not None:
        multiple.split_total_weight = total
    return multiple

def split(multiple, count, index):
    return [result.task.name for result in multiple.run(split_count=count, split_index=index).results]

def fake_map(times, kind="statistical"):
    """times: test key -> elapsed or None; each test has its own run."""
    runs = {f"r{i}": {"elapsed": t} for i, t in enumerate(times.values())}
    tests = {kind: {key: [f"r{i}"] for i, key in enumerate(times)}}
    return types.SimpleNamespace(runs=runs, tests=tests)

class SplitPlanTestCase(unittest.TestCase):
    def test_lpt_is_balanced(self):
        items = [("a", 7), ("b", 5), ("c", 4), ("d", 3), ("e", 1)]
        used, bins = get_split_plan(2, items, 20)
        self.assertEqual(used, 2)
        self.assertEqual([sum(items[i][1] for i in b) for b in bins], [10, 10])

    def test_lpt_is_deterministic_and_ties_go_by_id_and_lowest_bin(self):
        items = [("b", 1), ("a", 1), ("c", 1), ("d", 1)]
        first = get_split_plan(2, items, 4)
        self.assertEqual(first, get_split_plan(2, list(items), 4))
        # a, b, c, d in id order go to bins 0, 1, 0, 1
        self.assertEqual([[items[i][0] for i in b] for b in first[1]], [["a", "c"], ["b", "d"]])

    def test_used_for_a_small_selection_is_one(self):
        self.assertEqual(get_split_used(4, 0.5, 100), 1)
        self.assertEqual(get_split_used(4, 0, 100), 1)

    def test_used_for_a_full_selection_is_all(self):
        self.assertEqual(get_split_used(4, 100, 100), 4)

    def test_used_in_between(self):
        self.assertEqual(get_split_used(4, 30, 100), 2)
        self.assertEqual(get_split_used(4, 60, 100), 3)

class SplitRunTestCase(unittest.TestCase):
    def test_small_selection_runs_in_the_first_split_only(self):
        multiple = make_multiple({"a": 1, "b": 1}, total=100)
        self.assertEqual(sorted(split(multiple, 4, 0)), ["a", "b"])
        for index in (1, 2, 3):
            self.assertEqual(split(multiple, 4, index), [])
        self.assertEqual(len(multiple.tasks), 2)

    def test_full_selection_is_balanced(self):
        multiple = make_multiple({"a": 7, "b": 5, "c": 4, "d": 3, "e": 1}, total=20)
        parts = [split(multiple, 2, i) for i in range(2)]
        self.assertEqual(sorted(parts[0] + parts[1]), ["a", "b", "c", "d", "e"])
        self.assertEqual(sum({"a": 7, "b": 5, "c": 4, "d": 3, "e": 1}[n] for n in parts[0]), 10)

    def test_the_empty_split_reports_zero_tests(self):
        multiple = make_multiple({"a": 1}, total=100)
        results = multiple.run(split_count=3, split_index=2)
        self.assertEqual(len(results.results), 0)

    def test_without_weights_the_split_is_round_robin(self):
        multiple = MultipleTasks(tasks=[NamedTask(n) for n in "abcde"], name="x test")
        self.assertEqual(split(multiple, 2, 0), ["a", "c", "e"])
        self.assertEqual(split(multiple, 2, 1), ["b", "d"])

    def test_the_round_robin_split_does_not_depend_on_the_order_of_the_list(self):
        # each split job lists the tasks itself, for example the .test files in the order of the file system of its
        # machine, and each opp test has the description "test"; the splits of two orders are the same, so together
        # they run each task once
        names = ["d", "a", "e", "c", "b", "f", "g"]
        tasks = lambda order: [OppLikeTask(n) for n in order]
        first = [split(MultipleTasks(tasks=tasks(names), name="x test"), 3, i) for i in range(3)]
        second = [split(MultipleTasks(tasks=tasks(reversed(names)), name="x test"), 3, i) for i in range(3)]
        self.assertEqual([sorted(part) for part in first], [sorted(part) for part in second])
        self.assertEqual(sorted(sum(first, [])), sorted(names))
        # a split keeps the order of the list
        self.assertEqual(first[0], ["d", "a", "g"])

    def test_the_split_by_time_does_not_depend_on_the_order_of_the_list(self):
        # equal weights, for example the median of the tests without a time: the ids decide, not the positions
        names = ["d", "a", "e", "c", "b", "f"]
        def parts(order):
            multiple = MultipleTasks(tasks=[OppLikeTask(n, 1) for n in order], name="x test")
            multiple.split_total_weight = 6
            return [sorted(split(multiple, 3, i)) for i in range(3)]
        self.assertEqual(parts(names), parts(reversed(names)))

    def test_the_used_splits_of_the_selection_hold_all_tasks(self):
        # the run weighs 4 of 4 splits, but the workflow started only the 2 splits that the selection gave
        multiple = make_multiple({"a": 4, "b": 3, "c": 2, "d": 1}, total=10)
        parts = [[result.task.name for result in multiple.run(split_count=4, split_index=i, split_used=2).results] for i in range(4)]
        self.assertEqual(sorted(parts[0] + parts[1]), ["a", "b", "c", "d"])
        self.assertEqual(parts[2:], [[], []])
        self.assertEqual(get_split_plan(4, [("a", 1)], 100, used=9)[0], 4)

    def test_a_task_without_weight_gives_round_robin(self):
        multiple = make_multiple({"a": 1, "b": 1, "c": 1}, total=3)
        multiple.tasks[1].split_weight = None
        self.assertEqual(split(multiple, 2, 0), ["a", "c"])

class GroupSplitTestCase(unittest.TestCase):
    """The chart tests of a folder read the same simulations, so they go into one split (get_group_split)."""
    def make_tasks(self, weights=True):
        # three folders: a has 3 charts of 60 s of shared simulations, b 2 charts of 30 s, c 1 chart of 20 s
        folders = {"a": (3, 60.0), "b": (2, 30.0), "c": (1, 20.0)}
        tasks = []
        for folder, (count, weight) in folders.items():
            for index in range(count):
                task = NamedTask(f"{folder}/{index}", weight if weights else None)
                task.folder = folder
                tasks.append(task)
        return tasks

    def split(self, tasks, count, index, used=None, total=110.0):
        return [task.name for task in get_group_split(tasks, lambda task: task.folder, count, index, split_used=used, total_weight=total)]

    def test_a_group_stays_in_one_split_and_each_task_runs_once(self):
        tasks = self.make_tasks()
        for count in (1, 2, 3, 6):
            splits = [self.split(tasks, count, index) for index in range(count)]
            self.assertEqual(sorted(name for names in splits for name in names), sorted(task.name for task in tasks))
            for folder in "abc":
                self.assertEqual(sum(1 for names in splits if any(name.startswith(folder + "/") for name in names)), 1, (count, folder))

    def test_the_groups_go_into_the_splits_by_the_time_of_their_shared_work(self):
        # a group weighs 60, 30 and 20 s, not 180, 60 and 20 s: with 2 splits, a alone and b with c
        tasks = self.make_tasks()
        self.assertEqual(self.split(tasks, 2, 0), ["a/0", "a/1", "a/2"])
        self.assertEqual(self.split(tasks, 2, 1), ["b/0", "b/1", "c/0"])

    def test_the_used_splits_of_a_selection(self):
        tasks = self.make_tasks()
        self.assertEqual(self.split(tasks, 3, 0, used=1), [task.name for task in tasks])
        self.assertEqual(self.split(tasks, 3, 1, used=1), [])

    def test_without_weights_the_groups_go_round_robin_by_name(self):
        tasks = self.make_tasks(weights=False)
        self.assertEqual(self.split(tasks, 2, 0, total=None), ["a/0", "a/1", "a/2", "c/0"])
        self.assertEqual(self.split(tasks, 2, 1, total=None), ["b/0", "b/1"])

class WeightsTestCase(unittest.TestCase):
    def test_missing_time_gets_the_median(self):
        test_map = fake_map({"t1": 1.0, "t2": 9.0, "t3": 5.0, "t4": None})
        weights, median = get_split_weights(test_map, "statistical")
        self.assertEqual(median, 5.0)
        self.assertIsNone(weights["t4"])
        multiple = MultipleTasks(tasks=[], name="statistical test")
        tasks = [types.SimpleNamespace(key=key) for key in ("t1", "t4")]
        multiple.tasks = tasks
        import opp_repl.test.test_map.select as select
        original = select.get_test_key
        select.get_test_key = lambda kind, task: task.key
        try:
            set_split_weights("statistical", multiple, test_map)
        finally:
            select.get_test_key = original
        self.assertEqual([t.split_weight for t in tasks], [1.0, 5.0])
        self.assertEqual(multiple.split_total_weight, 1.0 + 9.0 + 5.0 + 5.0)

    def test_chart_tests_that_share_their_simulations_count_them_once(self):
        # two chart tests of a folder read the runs r0 and r1 (10 s and 20 s), a third chart test of another folder r2 (5 s)
        test_map = types.SimpleNamespace(runs={"r0": {"elapsed": 10.0}, "r1": {"elapsed": 20.0}, "r2": {"elapsed": 5.0}},
                                         tests={"chart": {"a:1": ["r0", "r1"], "a:2": ["r0", "r1"], "b:1": ["r2"]}})
        from opp_repl.test.test_map.select import get_selection_split_weights
        self.assertEqual(get_selection_split_weights(test_map, "chart", ["a:1", "a:2"]), (30.0, 35.0))
        summary = get_split_summary(2, test_map, "chart", ["a:1", "a:2", "b:1"])
        self.assertEqual(summary, {"count": 2, "used": 2, "weights": [30.0, 5.0]})

    def test_no_time_at_all_sets_nothing(self):
        test_map = fake_map({"t1": None})
        multiple = MultipleTasks(tasks=[], name="statistical test")
        set_split_weights("statistical", multiple, test_map)
        self.assertFalse(hasattr(multiple, "split_total_weight"))
        self.assertIsNone(get_split_summary(2, test_map, "statistical", ["t1"]))

class SplitsJsonTestCase(unittest.TestCase):
    def make_selection(self, test_map, selected):
        kind_selection = KindSelection("statistical", tests=list(test_map.tests["statistical"]))
        kind_selection.selected = {key: ["r"] for key in selected}
        selection = TestSelection(test_map, types.SimpleNamespace(describe=lambda: "x"), "m", [], [], {"statistical": kind_selection})
        selection.test_map.header = {"commit": "c"}
        return selection

    def test_splits_field(self):
        test_map = fake_map({"t1": 40.0, "t2": 30.0, "t3": 20.0, "t4": 10.0})
        selection = self.make_selection(test_map, ["t1", "t4"])
        self.assertNotIn("splits", selection.to_dict()["kinds"]["statistical"])
        splits = selection.to_dict(split_count=4)["kinds"]["statistical"]["splits"]
        self.assertEqual(splits, {"count": 4, "used": 2, "weights": [40.0, 10.0]})
        full = self.make_selection(test_map, list(test_map.tests["statistical"])).to_dict(split_count=4)["kinds"]["statistical"]["splits"]
        self.assertEqual(full["used"], 4)
        self.assertEqual(full["weights"], [40.0, 30.0, 20.0, 10.0])

if __name__ == "__main__":
    unittest.main()
