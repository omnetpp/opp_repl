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

from opp_repl.test.self.fingerprint_store_fixtures import *

# the package attribute opp_repl.test.fingerprint is not this package after the star imports
store_module = importlib.import_module("opp_repl.test.fingerprint.store")
formats = importlib.import_module("opp_repl.test.fingerprint.formats")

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
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: entry 1 and entry 2 are both the entry of examples/x -f omnetpp\.ini -c General -r 0 10s tplx"):
            self.make_store("store.json").get_entries()

    def test_entries_that_differ_in_the_ingredients_or_the_limit_are_not_duplicates(self):
        self.write_file("store.json", json.dumps([make_entry(), make_entry(ingredients="~tNl"), make_entry(sim_time_limit="20s")]))
        self.assertEqual(len(self.make_store("store.json").get_entries()), 3)

class UnrolledJsonTestCase(StoreFileTestCase):
    """The unrolled JSON layout of INET's tests/fingerprint/store.json."""
    def test_reading_and_writing_inet_s_store_gives_the_same_bytes(self):
        self.write_file("store.json", INET_STORE_SLICE)
        store = self.make_store("store.json")
        self.assertEqual(len(store.get_entries()), 23)
        store.write()
        self.assertEqual(self.read_file("store.json"), INET_STORE_SLICE)

    def test_the_writer_sorts_the_entries_and_orders_the_fields(self):
        entries = json.loads(INET_STORE_SLICE)
        shuffled = [{field: entry[field] for field in reversed(list(entry))} for entry in reversed(entries)]
        self.write_file("store.json", json.dumps(shuffled))
        store = self.make_store("store.json")
        store.write()
        self.assertEqual(self.read_file("store.json"), INET_STORE_SLICE)

    def test_a_filter_run_keeps_its_inner_spaces(self):
        self.write_file("store.json", INET_STORE_SLICE)
        run_numbers = {entry["run_number"] for entry in self.make_store("store.json").get_entries()}
        self.assertIn("$distance=100  && $bitrate=54 && $repetition=0", run_numbers)
        self.assertIn("$datarate==5Gbps   && $duplex==false", run_numbers)

    def test_a_missing_file_is_created_empty(self):
        store = self.make_store("store.json")
        self.assertEqual(store.get_entries(), [])
        self.assertEqual(self.read_file("store.json"), "[]")

    def test_the_new_fields_and_other_fields_follow_the_ten_fields(self):
        entry = make_entry(other="x", notes=["a note"], tags=["radio"], append_args=["--warmup-period=0s"])
        self.write_file("store.json", json.dumps([entry]))
        store = self.make_store("store.json")
        store.write()
        self.assertEqual(list(json.loads(self.read_file("store.json"))[0]),
                         formats.ENTRY_FIELDS + ["append_args", "tags", "notes", "other"])

    def test_an_empty_list_field_is_the_same_as_an_absent_one(self):
        self.write_file("store.json", json.dumps([make_entry(tags=[])]))
        store = self.make_store("store.json")
        self.assertNotIn("tags", store.get_entries()[0])
        store.write()
        self.assertNotIn("tags", self.read_file("store.json"))

    def test_an_entry_without_a_timestamp_stays_without_one(self):
        entry = make_entry()
        del entry["timestamp"]
        self.write_file("store.json", json.dumps([entry]))
        store = self.make_store("store.json")
        store.write()
        self.assertEqual(json.loads(self.read_file("store.json")), [entry])

    def test_an_update_changes_only_the_fingerprint_and_the_timestamp(self):
        entry = make_entry(tags=["radio"], notes=["a note"], append_args=["--warmup-period=0s"], other="x")
        self.write_file("store.json", json.dumps([entry]))
        store = self.make_store("store.json")
        store.update_fingerprint("2222-2222", ingredients="tplx", **ENTRY_KEY)
        updated_entry, = store.get_entries()
        self.assertEqual(updated_entry["fingerprint"], "2222-2222")
        self.assertNotEqual(updated_entry["timestamp"], 1.0)
        self.assertEqual({**updated_entry, "fingerprint": "1111-1111", "timestamp": 1.0}, entry)

class FieldCheckTestCase(StoreFileTestCase):
    """The checks of the fields of the entries when a file is read."""
    def check_error(self, entry, pattern, name="store.json"):
        self.write_file(name, json.dumps([entry]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
            self.make_store(name).get_entries()

    def test_a_field_of_the_wrong_type_stops_the_load(self):
        self.check_error(make_entry(config=False), r"store\.json: entry 1 \(examples/x -f omnetpp\.ini -c False -r 0 10s tplx\): config must be a string, not False")
        self.check_error(make_entry(run_number=True), r"run_number must be an integer or an iteration-variable filter string, not True")
        self.check_error(make_entry(run_number=1.5), r"run_number must be an integer")
        self.check_error(make_entry(sim_time_limit=10), r"sim_time_limit must be a string such as 10s, not 10")
        self.check_error(make_entry(fingerprint=1234), r"fingerprint must be a string, not 1234")
        self.check_error(make_entry(timestamp="now"), r"timestamp must be a number, not 'now'")
        self.check_error(make_entry(tags="radio"), r"tags must be a list of strings, not 'radio'")
        self.check_error(make_entry(append_args=[1]), r"append_args must be a list of strings, not \[1\]")

    def test_an_unknown_test_result_stops_the_load(self):
        self.check_error(make_entry(test_result="OK"), r"test_result must be one of PASS, FAIL, ERROR, not 'OK'")

    def test_a_missing_field_stops_the_load(self):
        entry = make_entry()
        del entry["itervars"]
        self.check_error(entry, r"store\.json: entry 1 .*: no itervars")

    def test_a_limit_can_be_null(self):
        self.write_file("store.json", json.dumps([make_entry(sim_time_limit=None)]))
        self.assertIsNone(self.make_store("store.json").get_entries()[0]["sim_time_limit"])

    def test_a_key_twice_in_one_entry_stops_the_load(self):
        self.write_file("store.json", '[{"config": "A", "config": "B"}]')
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: the key 'config' is twice in one mapping"):
            self.make_store("store.json").get_entries()

    def test_a_file_that_is_not_a_store_stops_the_load(self):
        self.write_file("store.json", '{"x": 1}')
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: not a fingerprint store"):
            self.make_store("store.json").get_entries()
        self.write_file("other.json", '[{"x": 1}]')
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"other\.json: entry 1 is not an entry of a fingerprint store"):
            self.make_store("other.json").get_entries()

if __name__ == "__main__":
    unittest.main()
