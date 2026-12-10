#!/usr/bin/env python3
"""
Tests the fingerprint store: how it reads and writes its files, and the checks of a file when it is read.

The tests build and run no simulation. They write store files into a temporary folder.
"""

import importlib
import json
import os
import sys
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

    def test_the_writer_orders_the_fields(self):
        entries = json.loads(INET_STORE_SLICE)
        shuffled = [{field: entry[field] for field in reversed(list(entry))} for entry in entries]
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
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"other\.json: item 1 is not an entry of a fingerprint store: it has no fingerprints, and no ingredients and fingerprint"):
            self.make_store("other.json").get_entries()

# the record of Simu5G's MultihopD2D row in the grouped YAML layout, as the plan of the change shows it
MULTIHOP_D2D_YAML = """\
format: opp-fingerprint-store
version: 1
records:
- working_directory: simulations/lte/d2d_multihop
  config: MultihopD2D
  sim_time_limit: 1.5s
  append_args: [--warmup-period=0s]
  tags: [radio]
  fingerprints:
    tplx: 9f17-605d
    tilx: 38a7-1d23
    ~tNl: 79d7-72ec
    sz: b0ab-80ed
"""

def parse(text, name):
    return formats.parse_fingerprint_store(text, name)[1]

def format_entries(entries, name, **kwargs):
    return formats.format_fingerprint_store(formats.FingerprintStoreFile(name, **kwargs), entries)

def make_labeled_entries():
    """Entries with all the fields that Simu5G's CSV files give, and without timestamps."""
    entries = []
    for ingredients, fingerprint in [("tplx", "9f17-605d"), ("tilx", "38a7-1d23"), ("~tNl", "79d7-72ec"), ("sz", "b0ab-80ed")]:
        entry = make_entry(ingredients, fingerprint, working_directory="simulations/lte/d2d_multihop", config="MultihopD2D", sim_time_limit="1.5s",
                           append_args=["--warmup-period=0s"], tags=["radio", "nofading"], notes=["a comment of the row"])
        del entry["timestamp"]
        entries.append(entry)
    entry = make_entry("tplx", "aaaa-0005", run_number=5, tags=["radio"])
    del entry["timestamp"]
    entries.append(entry)
    return entries

class GroupedLayoutTestCase(StoreFileTestCase):
    """The grouped layout: one record for each run and limit."""
    def test_a_record_holds_the_fingerprints_of_its_run(self):
        entries = parse(MULTIHOP_D2D_YAML, "store.yaml")
        self.assertEqual([(entry["ingredients"], entry["fingerprint"]) for entry in entries], [("tplx", "9f17-605d"), ("tilx", "38a7-1d23"), ("~tNl", "79d7-72ec"), ("sz", "b0ab-80ed")])
        self.assertEqual(dict(entries[0]), {"working_directory": "simulations/lte/d2d_multihop", "ini_file": "omnetpp.ini", "config": "MultihopD2D", "run_number": 0, "sim_time_limit": "1.5s",
                                            "test_result": "PASS", "ingredients": "tplx", "fingerprint": "9f17-605d", "itervars": "$repetition==0",
                                            "append_args": ["--warmup-period=0s"], "tags": ["radio"]})
        # the record keeps the order of its ingredients
        self.assertEqual(format_entries(entries, "store.yaml", sorted=False), MULTIHOP_D2D_YAML)

    def test_inet_s_store_through_the_grouped_layout_gives_the_same_bytes(self):
        entries = parse(INET_STORE_SLICE, "store.json")
        for name in ["store.yaml", "store.json"]:
            with self.subTest(name=name):
                text = format_entries(entries, name, layout="grouped")
                self.assertEqual(format_entries(parse(text, name), "store.json"), INET_STORE_SLICE)

    def test_the_timestamps_of_a_record(self):
        text = format_entries(parse(INET_STORE_SLICE, "store.json"), "store.yaml")
        # the ingredients of examples/adhoc/hostautoconf have different timestamps, and those of the ERROR run share one
        self.assertIn("  timestamps: {tplx: 1795460115.3316286, tyf: 1792589940.0, ~tND: 1792589940.0, ~tNl: 1792589940.0}\n", text)
        self.assertIn("  test_result: ERROR\n  fingerprints:\n    tplx: 440f-48d2\n    tyf: 35a9-4790\n    ~tND: 20ab-844f\n    ~tNl: 968b-aa6f\n  timestamp: 1792589940.0\n", text)
        self.assertIn("  run_number: $distance=100  && $bitrate=54 && $repetition=0\n", text)

    def test_the_defaults_are_left_out_and_restored(self):
        text = "- {working_directory: x, config: General, ini_file: omnetpp.ini, run_number: 0, test_result: PASS, itervars: $repetition==0, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n"
        entries = parse(text, "store.yaml")
        self.assertEqual(entries, parse("- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n", "store.yaml"))
        self.assertEqual(format_entries(entries, "store.yaml"),
                         "format: opp-fingerprint-store\nversion: 1\nrecords:\n- working_directory: x\n  config: General\n  sim_time_limit: 1s\n  fingerprints:\n    tplx: 1111-1111\n")
        # a value of another type than the default is not the default
        entries = parse("- {working_directory: x, config: General, run_number: '0', sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n", "store.yaml")
        self.assertEqual(entries[0]["run_number"], "0")
        self.assertIn("  run_number: '0'\n", format_entries(entries, "store.yaml"))

    def test_a_run_whose_ingredients_differ_in_a_field_gives_two_records(self):
        entries = [make_entry("tplx"), make_entry("~tNl", test_result="ERROR")]
        text = format_entries(entries, "store.yaml")
        self.assertEqual(text.count("- working_directory"), 2)
        self.assertEqual(parse(text, "store.yaml"), entries)

    def test_two_records_of_one_run_may_hold_different_ingredients(self):
        text = "- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n" \
               "- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {~tNl: 2222-2222}}\n"
        self.assertEqual(len(parse(text, "store.yaml")), 2)
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.yaml: record 1 and record 2 are both the entry of x -f omnetpp\.ini -c General -r 0 1s tplx"):
            parse(text.replace("~tNl", "tplx"), "store.yaml")

    def test_the_header_is_optional(self):
        text = "- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n"
        store_file, entries = formats.parse_fingerprint_store(text, "store.yaml")
        self.assertEqual(store_file.layout, "grouped")
        self.assertTrue(format_entries(entries, "store.yaml").startswith("format: opp-fingerprint-store\nversion: 1\nrecords:\n"))

    def test_a_new_yaml_store_is_grouped_and_a_new_json_store_unrolled(self):
        self.assertEqual(self.make_store("store.yaml").get_entries(), [])
        self.assertEqual(self.read_file("store.yaml"), "format: opp-fingerprint-store\nversion: 1\nrecords: []\n")
        self.assertEqual(formats.parse_fingerprint_store(self.read_file("store.yaml"), "store.yaml")[0].layout, "grouped")
        self.assertEqual(formats.parse_fingerprint_store("[]\n", "store.yaml")[0].layout, "unrolled")

    def test_the_notes_of_a_file_are_in_its_header(self):
        store_file = formats.FingerprintStoreFile("store.yaml", notes=["first"], trailing_notes=["last"])
        text = formats.format_fingerprint_store(store_file, make_labeled_entries())
        self.assertTrue(text.startswith("format: opp-fingerprint-store\nversion: 1\nnotes:\n- first\nrecords:\n"))
        self.assertTrue(text.endswith("trailing_notes:\n- last\n"))
        read_file, entries = formats.parse_fingerprint_store(text, "store.yaml")
        self.assertEqual((read_file.notes, read_file.trailing_notes), (["first"], ["last"]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: the unrolled layout has no place for the notes of the file: 'first'"):
            formats.format_fingerprint_store(formats.FingerprintStoreFile("store.json", notes=["first"]), entries)

    def test_other_fields_stay(self):
        entries = [make_entry(other=[], more={"a": 1})]
        for name, layout in [("store.yaml", "grouped"), ("store.json", "grouped"), ("store.yaml", "unrolled")]:
            with self.subTest(name=name, layout=layout):
                self.assertEqual(parse(format_entries(entries, name, layout=layout), name), entries)

    def test_all_four_formats_convert_into_each_other(self):
        formats_ = [("store.json", "unrolled"), ("store.json", "grouped"), ("store.yaml", "unrolled"), ("store.yaml", "grouped")]
        # the files of this test are sorted, and the two sort orders are the same if no run has two limits
        for entries in [parse(INET_STORE_SLICE, "store.json"), sorted(make_labeled_entries(), key=formats.get_unrolled_sort_key)]:
            for name, layout in formats_:
                text = format_entries(entries, name, layout=layout)
                for other_name, other_layout in formats_:
                    with self.subTest(source=(name, layout), target=(other_name, other_layout)):
                        other_text = format_entries(parse(text, name), other_name, layout=other_layout)
                        self.assertEqual(parse(other_text, other_name), entries)
                        self.assertEqual(format_entries(parse(other_text, other_name), name, layout=layout), text)

class YamlCheckTestCase(StoreFileTestCase):
    """The checks of a YAML file, whose values can have types that the store does not expect."""
    def check_error(self, text, pattern):
        with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
            parse(text, "store.yaml")

    def test_an_unquoted_config_named_no_is_not_a_string(self):
        self.check_error("- {working_directory: x, config: No, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n",
                         r"store\.yaml: record 1 \(x -f omnetpp\.ini -c False -r 0 1s tplx\): config must be a string, not False \(quote it in a YAML file\)")
        entries = [make_entry(config="No")]
        text = format_entries(entries, "store.yaml")
        self.assertIn("  config: 'No'\n", text)
        self.assertEqual(parse(text, "store.yaml"), entries)

    def test_a_fingerprint_that_looks_like_a_number(self):
        self.check_error("- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 12345678}}\n",
                         r"fingerprint must be a string, not 12345678 \(quote it in a YAML file\)")
        entries = [make_entry(fingerprint="12345678", sim_time_limit="100")]
        text = format_entries(entries, "store.yaml")
        self.assertIn("tplx: '12345678'", text)
        self.assertEqual(parse(text, "store.yaml"), entries)

    def test_a_key_twice_in_a_mapping(self):
        self.check_error("- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111, tplx: 2222-2222}}\n",
                         r"store\.yaml: line 1: the key 'tplx' is twice in one mapping")

    def test_a_file_that_mixes_the_two_layouts(self):
        text = format_entries([make_entry()], "store.yaml", layout="unrolled") + "- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111}}\n"
        self.check_error(text, r"store\.yaml: the file mixes the two layouts: item 1 is an entry with ingredients and fingerprint, item 2 is a record with fingerprints")
        self.check_error("- {working_directory: x, config: General, sim_time_limit: 1s, ingredients: tplx, fingerprints: {tplx: 1111-1111}}\n",
                         r"store\.yaml: record 1 mixes the two layouts")

    def test_a_record_without_a_required_field(self):
        self.check_error("- {working_directory: x, fingerprints: {tplx: 1111-1111}}\n", r"store\.yaml: record 1 has no config, sim_time_limit")

    def test_an_unknown_version(self):
        self.check_error("format: opp-fingerprint-store\nversion: 2\nrecords: []\n", r"version 2 of the opp-fingerprint-store format is unknown")
        self.check_error("format: something-else\n", r"not a fingerprint store")
        self.check_error("", r"not a fingerprint store: the file is empty")

    def test_without_pyyaml_a_json_store_works_and_a_yaml_store_names_the_package(self):
        saved_classes, saved_module = formats._yaml_classes, sys.modules.get("yaml")
        def restore():
            formats._yaml_classes = saved_classes
            if saved_module is None:
                sys.modules.pop("yaml", None)
            else:
                sys.modules["yaml"] = saved_module
        self.addCleanup(restore)
        formats._yaml_classes = None
        sys.modules["yaml"] = None
        self.assertEqual(len(parse(INET_STORE_SLICE, "store.json")), 23)
        self.check_error(MULTIHOP_D2D_YAML, r"reading or writing a YAML fingerprint store needs the PyYAML package \(pip install pyyaml\)")

class OrderTestCase(StoreFileTestCase):
    """A file that is sorted is written sorted, and another file keeps its order (decision D4)."""
    def test_a_file_in_another_order_keeps_it(self):
        entries = list(reversed(json.loads(INET_STORE_SLICE)))
        text = json.dumps(entries, indent=True)
        self.write_file("store.json", text)
        store = self.make_store("store.json")
        self.assertFalse(store.get_entries() and store.store_file.sorted)
        store.write()
        self.assertEqual(self.read_file("store.json"), text)
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        store = self.make_store("store.yaml")
        store.write()
        self.assertEqual(self.read_file("store.yaml"), MULTIHOP_D2D_YAML)

    def test_a_sorted_file_stays_sorted(self):
        self.write_file("store.json", INET_STORE_SLICE)
        store = self.make_store("store.json")
        self.assertTrue(store.get_entries() and store.store_file.sorted)
        store.insert_fingerprint("0000-0000", ingredients="tplx", test_result="PASS", working_directory="examples/a", ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit="1s")
        store.write()
        entries = json.loads(self.read_file("store.json"))
        self.assertEqual(entries[0]["working_directory"], "examples/a")
        self.assertEqual(entries, sorted(entries, key=formats.get_unrolled_sort_key))

    def test_each_layout_has_its_sort_order(self):
        # the unrolled order puts the ingredients before the limit, the grouped order the limit before the ingredients
        entries = [make_entry("tplx", sim_time_limit="10s"), make_entry("tplx", sim_time_limit="20s"), make_entry("~tNl", sim_time_limit="10s")]
        self.assertTrue(formats.is_sorted(entries, "unrolled"))
        self.assertFalse(formats.is_sorted(entries, "grouped"))
        store_file, read_entries = formats.parse_fingerprint_store(format_entries(entries, "store.yaml", layout="grouped"), "store.yaml")
        self.assertTrue(store_file.sorted)
        self.assertEqual(format_entries(read_entries, "store.json"), format_entries(entries, "store.json"))

if __name__ == "__main__":
    unittest.main()
