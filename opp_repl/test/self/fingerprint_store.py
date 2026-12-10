#!/usr/bin/env python3
"""
Tests the fingerprint store: how it reads and writes its files, and the checks of a file when it is read.

The tests build and run no simulation. They write store files into a temporary folder.
"""

import importlib
import json
import os
import tempfile
import unittest

# the package attribute opp_repl.test.fingerprint is not this package after the star imports
store_module = importlib.import_module("opp_repl.test.fingerprint.store")

def make_entry(ingredients="tplx", fingerprint="1111-1111", **fields):
    return {"working_directory": "examples/x", "ini_file": "omnetpp.ini", "config": "General", "run_number": 0, "sim_time_limit": "10s",
            "test_result": "PASS", "ingredients": ingredients, "fingerprint": fingerprint, "timestamp": 1.0, "itervars": "$repetition==0", **fields}

ENTRY_KEY = dict(working_directory="examples/x", ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit="10s")

class StoreFileTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def get_path(self, name):
        return os.path.join(self.folder.name, name)

    def write_file(self, name, text):
        path = self.get_path(name)
        with open(path, "w") as file:
            file.write(text)
        return path

    def read_file(self, name):
        with open(self.get_path(name)) as file:
            return file.read()

    def make_store(self, *names):
        return store_module.FingerprintStore(None, self.get_path(names[0]) if len(names) == 1 else [self.get_path(name) for name in names])

class DuplicateEntryTestCase(StoreFileTestCase):
    def test_a_duplicated_entry_stops_the_load(self):
        self.write_file("store.json", json.dumps([make_entry(), make_entry()]))
        with self.assertRaisesRegex(Exception, r"store\.json: entries 1 and 2 are both the entry of examples/x -f omnetpp\.ini -c General -r 0 10s tplx"):
            self.make_store("store.json").get_entries()

    def test_entries_that_differ_in_the_ingredients_or_the_limit_are_not_duplicates(self):
        self.write_file("store.json", json.dumps([make_entry(), make_entry(ingredients="~tNl"), make_entry(sim_time_limit="20s")]))
        self.assertEqual(len(self.make_store("store.json").get_entries()), 3)

if __name__ == "__main__":
    unittest.main()
