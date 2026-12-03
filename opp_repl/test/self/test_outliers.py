#!/usr/bin/env python3
"""
Tests the outlier list of the test maps and the comparison of the functions of new runs with a map
(opp_repl.test.test_map.outliers), with a small map in a temporary folder.
"""

import gzip
import json
import os
import tempfile
import unittest

from opp_repl.test.test_map.build import TEST_MAP_BUILD_TABLES_VERSION
from opp_repl.test.test_map.outliers import compare_test_map_runs, format_test_map_outliers, get_run_entry, get_test_map_outliers

def make_run(kind, key, elapsed, working_directory=None, ini_file=None, config=None, run_number=0, sim_time_limit=None, event=None):
    return {"kind": kind, "key": key, "elapsed": elapsed, "working_directory": working_directory, "ini_file": ini_file, "config": config,
            "run_number": run_number, "sim_time_limit": sim_time_limit,
            "end": {"event": event, "text": "Simulation time limit reached -- at t=1s"} if event else None}

# the runs: four short fingerprint runs, two long runs of the config Slow, and three protocol tests, one of them long
RUNS = {
    "r1": make_run("fingerprint", "fingerprint:examples/a/omnetpp.ini:A:#0:1s", 1.0, "examples/a", "omnetpp.ini", "A"),
    "r2": make_run("fingerprint", "fingerprint:examples/b/omnetpp.ini:B:#0:1s", 2.0, "examples/b", "omnetpp.ini", "B"),
    "r3": make_run("fingerprint", "fingerprint:examples/c/omnetpp.ini:C:#0:1s", 2.0, "examples/c", "omnetpp.ini", "C"),
    "r4": make_run("fingerprint", "fingerprint:examples/d/omnetpp.ini:D:#0:1s", 3.0, "examples/d", "omnetpp.ini", "D"),
    "r5": make_run("fingerprint", "fingerprint:examples/e/omnetpp.ini:Slow:#0:9s", 100.0, "examples/e", "omnetpp.ini", "Slow", 0, "9s", 500000),
    "r6": make_run("fingerprint", "fingerprint:examples/e/omnetpp.ini:Slow:#1:9s", 60.0, "examples/e", "omnetpp.ini", "Slow", 1, "9s", 300000),
    "p1": make_run("protocol", "protocol:tests/protocol/x/Fast.test", 1.0),
    "p2": make_run("protocol", "protocol:tests/protocol/x/Short.test", 1.0),
    "p3": make_run("protocol", "protocol:tests/protocol/x/Long.test", 40.0),
}

# the functions of src/inet/A.cc: (lines, name, mangled name, runs)
FUNCTIONS = [
    ([10, 12], "inet::common()", "_ZN4inet6commonEv", "all"),
    ([20, 22], "inet::most()", "_ZN4inet4mostEv", {"except": ["r1"]}),
    ([30, 32], "inet::slowOnly()", "_ZN4inet8slowOnlyEv", ["r5", "r6"]),
    ([40, 42], "inet::slowFirstRun()", "_ZN4inet12slowFirstRunEv", ["r5"]),
    ([50, 52], "inet::slowAndB()", "_ZN4inet8slowAndBEv", ["r6", "r2"]),
    ([60, 62], "inet::longTest()", "_ZN4inet8longTestEv", ["p3"]),
]

def write_map(folder):
    os.makedirs(os.path.join(folder, "src", "inet"))
    with open(os.path.join(folder, "header.json"), "w") as f:
        json.dump({"version": 4}, f)
    with open(os.path.join(folder, "runs.json"), "w") as f:
        json.dump(RUNS, f)
    with open(os.path.join(folder, "tests.json"), "w") as f:
        json.dump({kind: {run["key"]: [run_id] for run_id, run in RUNS.items() if run["kind"] == kind} for kind in ("fingerprint", "protocol")}, f)
    with open(os.path.join(folder, "src", "inet", "A.cc.json"), "w") as f:
        json.dump({"functions": [{"lines": lines, "name": name, "runs": runs} for lines, name, _, runs in FUNCTIONS]}, f)
    with gzip.open(os.path.join(folder, "build-tables.json.gz"), "wt") as f:
        json.dump({"version": TEST_MAP_BUILD_TABLES_VERSION, "functions": [[mangled, "src/inet/A.cc", lines[0], lines[1]] for lines, _, mangled, _ in FUNCTIONS],
                   "emitters": {}, "includes": {}, "ned_types": {}}, f)

def write_record(folder, run_id, run, functions):
    os.makedirs(os.path.join(folder, run_id))
    with open(os.path.join(folder, run_id, "run.json"), "w") as f:
        json.dump(dict(run, id=run_id, elapsed_wall_time=run["elapsed"]), f)
    with gzip.open(os.path.join(folder, run_id, "functions.txt.gz"), "wt") as f:
        f.write("\n".join(functions) + "\n")

class OutliersTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary_folder = tempfile.TemporaryDirectory()
        self.map_folder = os.path.join(self.temporary_folder.name, "map")
        write_map(self.map_folder)

    def tearDown(self):
        self.temporary_folder.cleanup()

    def test_the_entry_of_a_run(self):
        self.assertEqual(get_run_entry(RUNS["r5"]), "examples/e/omnetpp.ini [Slow]")
        self.assertEqual(get_run_entry(RUNS["p3"]), "tests/protocol/x/Long.test")

    def test_the_outliers(self):
        outliers = get_test_map_outliers([self.map_folder], min_seconds=30, factor=10)
        # the median of the fingerprint runs is 2.5 s, so both runs of Slow are outliers; the median of the protocol runs is 1 s
        self.assertEqual(outliers["kinds"]["fingerprint"]["median"], 2.5)
        self.assertEqual((outliers["kinds"]["fingerprint"]["outlier_runs"], outliers["kinds"]["protocol"]["outlier_runs"]), (2, 1))
        self.assertEqual([entry["entry"] for entry in outliers["entries"]], ["examples/e/omnetpp.ini [Slow]", "tests/protocol/x/Long.test"])
        slow = outliers["entries"][0]
        self.assertEqual((slow["seconds"], slow["runs"], slow["outlier_runs"]), (160.0, {"fingerprint": 2}, 2))
        self.assertEqual((slow["slowest"]["seconds"], slow["slowest"]["factor"], slow["slowest"]["events_per_second"]), (100.0, 40.0, 5000))
        # only the runs of Slow ran slowOnly and slowFirstRun; slowAndB also runs in r2
        self.assertEqual((slow["unique_functions"], slow["unique_examples"]), (2, ["inet::slowFirstRun()", "inet::slowOnly()"]))
        self.assertEqual(outliers["entries"][1]["unique_functions"], 1)
        self.assertEqual(outliers["seconds"], 210.0)

    def test_the_thresholds(self):
        outliers = get_test_map_outliers([self.map_folder], min_seconds=70, factor=10)
        self.assertEqual([(entry["entry"], entry["outlier_runs"]) for entry in outliers["entries"]], [("examples/e/omnetpp.ini [Slow]", 1)])

    def test_the_formats(self):
        outliers = get_test_map_outliers([self.map_folder])
        self.assertIn("| 1 | `examples/e/omnetpp.ini [Slow]` | 2.7 |", format_test_map_outliers(outliers))
        self.assertEqual(len(format_test_map_outliers(outliers, "csv").splitlines()), 3)
        self.assertEqual(len(json.loads(format_test_map_outliers(outliers, "json", top=1))["entries"]), 1)

    def test_the_same_runs_lose_nothing(self):
        records = os.path.join(self.temporary_folder.name, "records")
        write_record(records, "r5", RUNS["r5"], ["_ZN4inet6commonEv", "_ZN4inet4mostEv", "_ZN4inet8slowOnlyEv", "_ZN4inet12slowFirstRunEv"])
        write_record(records, "r6", RUNS["r6"], ["_ZN4inet6commonEv", "_ZN4inet4mostEv", "_ZN4inet8slowOnlyEv", "_ZN4inet8slowAndBEv"])
        [result] = compare_test_map_runs(self.map_folder, [records])
        self.assertEqual((result["old_runs"], result["new_runs"], result["old_functions"], result["new_functions"]), (2, 2, 5, 5))
        self.assertEqual((result["lost"], result["uncovered"], result["gained"], result["unknown"]), ([], [], 0, 0))

    def test_fewer_and_shorter_runs(self):
        # only run 0 of Slow, shorter: it no longer reaches slowFirstRun, which no other run runs, and run 1 alone ran slowAndB, which r2 also runs
        records = os.path.join(self.temporary_folder.name, "records")
        write_record(records, "n5", dict(RUNS["r5"], key="fingerprint:examples/e/omnetpp.ini:Slow:#0:3s", sim_time_limit="3s", elapsed=30.0),
                     ["_ZN4inet6commonEv", "_ZN4inet4mostEv", "_ZN4inet8slowOnlyEv", "_ZN7unknownEv"])
        [result] = compare_test_map_runs(self.map_folder, [records])
        self.assertEqual((result["kind"], result["entry"], result["old_runs"], result["new_runs"]), ("fingerprint", "examples/e/omnetpp.ini [Slow]", 2, 1))
        self.assertEqual((result["old_seconds"], result["new_seconds"]), (160.0, 30.0))
        self.assertEqual(result["lost"], ["src/inet/A.cc:40 inet::slowFirstRun()", "src/inet/A.cc:50 inet::slowAndB()"])
        self.assertEqual(result["uncovered"], ["src/inet/A.cc:40 inet::slowFirstRun()"])
        self.assertEqual(result["unknown"], 1)

if __name__ == "__main__":
    unittest.main()
