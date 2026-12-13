#!/usr/bin/env python3
"""
Tests the fingerprint store: how it reads and writes its files, and the checks of a file when it is read.

The tests build and run no simulation. They write store files into a temporary folder.
"""

import importlib
import io
import json
import os
import re
import sys
import tempfile
import types
import unittest
import unittest.mock

from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.project import SimulationProject
from opp_repl.simulation.task import SimulationTaskResult

from opp_repl.test.self.fingerprint_store_fixtures import *

# the package attribute opp_repl.test.fingerprint is not this package after the star imports
store_module = importlib.import_module("opp_repl.test.fingerprint.store")
formats = importlib.import_module("opp_repl.test.fingerprint.formats")
fingerprint_task = importlib.import_module("opp_repl.test.fingerprint.task")
features = importlib.import_module("opp_repl.simulation.features")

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
        self.assertFalse(store.get_entries() and store.store_files[0].sorted)
        store.write()
        self.assertEqual(self.read_file("store.json"), text)
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        store = self.make_store("store.yaml")
        store.write()
        self.assertEqual(self.read_file("store.yaml"), MULTIHOP_D2D_YAML)

    def test_a_sorted_file_stays_sorted(self):
        self.write_file("store.json", INET_STORE_SLICE)
        store = self.make_store("store.json")
        self.assertTrue(store.get_entries() and store.store_files[0].sorted)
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

def parse_csv(text, name="simulations.csv", **kwargs):
    return formats.parse_fingerprint_store(text, name, syntax="csv", **kwargs)

def convert(store_file, entries, name, **kwargs):
    """Writes the entries of a file into a file of another format, with the properties of the file."""
    target_file = formats.FingerprintStoreFile(name, sorted=store_file.sorted, notes=store_file.notes, trailing_notes=store_file.trailing_notes, **kwargs)
    return formats.format_fingerprint_store(target_file, entries)

def get_csv_lines_without_padding(text):
    return [re.sub(r",\s+", ",", line.strip()) for line in text.splitlines() if line.strip()]

class CsvTestCase(StoreFileTestCase):
    """The import and the export of the CSV files of the former runners."""
    def test_simu5g_s_files_convert_to_yaml_and_back(self):
        for name, text in [("simulations.csv", SIMU5G_SIMULATIONS_CSV_SLICE), ("simulations_d2d.csv", SIMU5G_SIMULATIONS_D2D_CSV_SLICE), ("with-veins.csv.off", WITH_VEINS_CSV_OFF)]:
            with self.subTest(name=name):
                store_file, entries = parse_csv(text, name)
                yaml_file, yaml_entries = formats.parse_fingerprint_store(convert(store_file, entries, "store.yaml"), "store.yaml")
                self.assertEqual(yaml_entries, entries)
                csv_text = convert(yaml_file, yaml_entries, name, syntax="csv")
                self.assertEqual(parse_csv(csv_text, name)[1], entries)
                # what changes is the padding of the columns, and the header line of with-veins.csv.off, which is
                # worded differently from the other files
                original_lines = get_csv_lines_without_padding(text)
                if name == "with-veins.csv.off":
                    original_lines[1] = "# workingdir,args,simtimelimit,fingerprint,expected result,tags"
                self.assertEqual(get_csv_lines_without_padding(csv_text), original_lines)

    def test_the_fields_of_a_row(self):
        store_file, entries = parse_csv(SIMU5G_SIMULATIONS_D2D_CSV_SLICE, "simulations_d2d.csv")
        self.assertEqual((store_file.layout, store_file.sorted, store_file.notes), ("grouped", False, []))
        multihop_entries = [entry for entry in entries if entry["config"] == "MultihopD2D"]
        self.assertEqual(multihop_entries, parse(MULTIHOP_D2D_YAML, "store.yaml"))
        self.assertEqual(multihop_entries[0].location, "line 5")
        numerology_entry = [entry for entry in entries if entry["config"] == "MultiCell-CBR-DL"][0]
        self.assertEqual((numerology_entry["run_number"], numerology_entry["tags"]), (1, ["radio", "interference", "multicarrier"]))
        # the rows keep their order: lte/d2d_multicast and lte/d2d_multihop before lte/d2d
        self.assertEqual([entry["working_directory"] for entry in entries[::4]],
                         ["simulations/lte/d2d_multicast"] * 3 + ["simulations/lte/d2d_multihop"] * 3 + ["simulations/lte/d2d", "simulations/nr/test_numerology"])

    def test_the_comments(self):
        text = "# first\n# workingdir, args, simtimelimit, fingerprint, expected result, tags\n" \
               "/x/, -f omnetpp.ini -c A -r 0, 1s, 1111-1111/tplx, PASS, radio # at the end\n" \
               "# before B\n#\n" \
               "/x/, -f omnetpp.ini -c B -r 0, 1s, 2222-2222/tplx, PASS,\n" \
               "# last\n"
        store_file, entries = parse_csv(text)
        self.assertEqual((store_file.notes, store_file.trailing_notes), (["first"], ["last"]))
        self.assertEqual([entry.get("notes") for entry in entries], [["at the end"], ["before B", ""]])
        csv_text = convert(store_file, entries, "simulations.csv", syntax="csv")
        self.assertEqual(csv_text, "# first\n"
                                   "# workingdir, args,                     simtimelimit, fingerprint,    expected result, tags\n"
                                   "# at the end\n"
                                   "/x/,          -f omnetpp.ini -c A -r 0, 1s,           1111-1111/tplx, PASS,            radio\n"
                                   "# before B\n"
                                   "#\n"
                                   "/x/,          -f omnetpp.ini -c B -r 0, 1s,           2222-2222/tplx, PASS,\n"
                                   "# last\n")
        self.assertEqual(parse_csv(csv_text)[1], entries)
        # without a header line, the comments before the first row are the comments of the file
        store_file, entries_without_header = parse_csv("\n".join(line for line in text.split("\n") if "workingdir" not in line))
        self.assertEqual((store_file.notes, entries_without_header[0].get("notes")), (["first"], ["at the end"]))
        # the grouped layout holds all of them, the unrolled layout has no place for the notes of the file
        yaml_text = convert(store_file, entries, "store.yaml")
        self.assertEqual(formats.parse_fingerprint_store(yaml_text, "store.yaml")[1], entries)
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"the unrolled layout has no place for the notes of the file: 'first'"):
            convert(store_file, entries, "store.json")

    def test_the_args_column(self):
        def parse_args(args):
            return parse_csv(f"/x/, {args}, 1s, 1111-1111/tplx, PASS, radio\n")[1][0]
        entry = parse_args("-f other.ini -c A -r '$distance=100  && $bitrate=54' --warmup-period=0s -u Cmdenv")
        self.assertEqual((entry["ini_file"], entry["config"], entry["run_number"], entry["append_args"]),
                         ("other.ini", "A", "$distance=100  && $bitrate=54", ["--warmup-period=0s", "-u", "Cmdenv"]))
        entry = parse_args("-c A")
        self.assertEqual((entry["ini_file"], entry["run_number"]), ("omnetpp.ini", 0))
        self.assertEqual(parse_args("-c A --fingerprint-modules=**.host").get("append_args"), ["--fingerprint-modules=**.host"])
        for args, pattern in [("-c A --sim-time-limit=5s", r"line 1: the args column has --sim-time-limit=5s, which the store holds in a field of its own"),
                              ("-c A --fingerprint 1111-1111/tplx", r"the args column has --fingerprint, which the store holds in a field of its own"),
                              ("-c A -c B", r"the args column has a second -c"),
                              ("-c A -r", r"the args column has -r without a value"),
                              ("simu5g -c A", r"the args column starts with a program name, 'simu5g'")]:
            with self.subTest(args=args):
                with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
                    parse_args(args)

    def test_a_quoted_column(self):
        entries = [make_entry(append_args=["--**.checksumMode=\"computed\"", "--x=a,b"])]
        del entries[0]["timestamp"]
        text = formats.format_fingerprint_store(formats.FingerprintStoreFile("simulations.csv"), entries)
        self.assertIn('"-f omnetpp.ini -c General -r 0 \'--**.checksumMode=""computed""\' --x=a,b"', text)
        self.assertEqual(parse_csv(text)[1], entries)

    def test_the_rows_of_a_wrong_file(self):
        for row, pattern in [("/x/, -c A, 1s, 1111-1111/tplx, PASS", r"line 1: a row has 6 columns .*, not 5"),
                             ("/x/, -c A, 1s, 1111-1111/tplx, OK, radio", r"the expected result must be one of PASS, FAIL, ERROR, not 'OK'"),
                             ("/x/, -c A, 1s, 1111-1111, PASS, radio", r"a fingerprint is a value and its ingredients, such as 9f17-605d/tplx, not '1111-1111'"),
                             ("/x/, -c A, 1s, , PASS, radio", r"the row has no fingerprint"),
                             ("x/, -c A, 1s, 1111-1111/tplx, PASS, radio", r"line 1: the working directory 'x/' is relative to the folder of the runner, which the file does not name"),
                             ("., -c A, 1s, 1111-1111/tplx, PASS, radio", r"the working directory '\.' is relative to the folder of the runner")]:
            with self.subTest(row=row):
                with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
                    parse_csv(row + "\n")

    def test_the_root_of_the_project_as_the_working_directory(self):
        entries = parse_csv("/, -c A, 1s, 1111-1111/tplx, PASS, radio\n")[1]
        self.assertEqual(entries[0]["working_directory"], ".")
        text = formats.format_fingerprint_store(formats.FingerprintStoreFile("simulations.csv"), entries)
        self.assertEqual(text.splitlines()[1].split(",")[0], "/./")
        self.assertEqual(parse_csv(text)[1], entries)

    def test_an_empty_limit_is_the_limit_of_the_ini_file(self):
        text = "/x/, -c A, , 1111-1111/tplx, PASS, radio\n"
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"line 1: the row has no sim-time limit, and there is no simulation project to take it from the ini file"):
            parse_csv(text)
        limits = {("x", "omnetpp.ini", "A"): "7s"}
        self.assertEqual(parse_csv(text, get_ini_sim_time_limit=lambda *key: limits.get(key))[1][0]["sim_time_limit"], "7s")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"neither the row nor the ini file has a sim-time limit for x -f omnetpp.ini -c B"):
            parse_csv(text.replace("-c A", "-c B"), get_ini_sim_time_limit=lambda *key: limits.get(key))

    def test_inet_s_entries_without_their_timestamps(self):
        entries = parse(INET_STORE_SLICE, "store.json")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"simulations\.csv: the CSV file cannot hold the timestamp of 23 entries \(examples/adhoc/hostautoconf .*and 20 more\): a CSV file has no timestamps"):
            formats.format_fingerprint_store(formats.FingerprintStoreFile("simulations.csv"), entries)
        for entry in entries:
            del entry["timestamp"]
        text = formats.format_fingerprint_store(formats.FingerprintStoreFile("simulations.csv"), entries)
        self.assertIn("-f ethernet-nonstandardspeed.ini -c General -r '$datarate==5Gbps   && $duplex==false', 5s", text)
        self.assertEqual(parse_csv(text)[1], entries)

    def test_what_a_csv_file_cannot_hold(self):
        for fields, pattern in [(dict(itervars="$repetition==1"), r"the itervars of 1 entries .*: a CSV file has no itervars, and reading it gives \$repetition==0"),
                                (dict(run_number="5"), r"the run_number of 1 entries .*: a CSV file gives an integer run number for it"),
                                (dict(sim_time_limit=None), r"the sim_time_limit of 1 entries .*: an empty limit of a CSV file is the limit of the ini file"),
                                (dict(tags=["two words"]), r"the tags of 1 entries .*: the tags of a CSV row are separated by spaces"),
                                (dict(tags=["a,b"]), r"the tags of 1 entries"),
                                (dict(config="A#B"), r"the config of 1 entries .*: the reader of a CSV file strips the spaces at its ends, and cuts a line at its first #"),
                                (dict(notes=["two\nlines"]), r"the notes of 1 entries"),
                                (dict(other="x"), r"the other of 1 entries .*: a CSV file has no column for it"),
                                (dict(working_directory="/x"), r"the working_directory of 1 entries .*: a CSV file spells it /x/")]:
            with self.subTest(fields=fields):
                entry = make_entry(**fields)
                del entry["timestamp"]
                with self.assertRaisesRegex(formats.FingerprintStoreError, r"simulations\.csv: the CSV file cannot hold " + pattern):
                    formats.format_fingerprint_store(formats.FingerprintStoreFile("simulations.csv"), [entry])

    def test_a_csv_file_is_not_a_store(self):
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"simulations\.csv: a CSV file is not a fingerprint store; convert it"):
            self.make_store("simulations.csv")
        self.assertEqual(formats.get_store_file_syntax("with-veins.csv.off", explicit=True), "csv")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"with-veins\.csv\.off: unknown kind of fingerprint store file"):
            formats.get_store_file_syntax("with-veins.csv.off")

class SeveralFilesTestCase(StoreFileTestCase):
    """A store of several files, such as Simu5G's simulations.csv and simulations_d2d.csv converted (decision D3)."""
    def setUp(self):
        super().setUp()
        self.texts = dict()
        for name, csv_text in [("simulations.yaml", SIMU5G_SIMULATIONS_CSV_SLICE), ("simulations_d2d.yaml", SIMU5G_SIMULATIONS_D2D_CSV_SLICE)]:
            store_file, entries = parse_csv(csv_text)
            self.texts[name] = convert(store_file, entries, name)
            self.write_file(name, self.texts[name])

    def make_simu5g_store(self):
        return self.make_store("simulations.yaml", "simulations_d2d.yaml")

    def test_each_entry_goes_back_into_its_file(self):
        store = self.make_simu5g_store()
        self.assertEqual(len(store.get_entries()), 40 + 32)
        self.assertEqual([store_file.sorted for store_file in store.store_files], [False, False])
        store.write()
        for name, text in self.texts.items():
            self.assertEqual(self.read_file(name), text)

    def test_an_entry_in_two_files(self):
        self.write_file("other.yaml", MULTIHOP_D2D_YAML)
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"simulations_d2d\.yaml: record 4 and .*other\.yaml: record 1 are both the entry of simulations/lte/d2d_multihop -f omnetpp\.ini -c MultihopD2D -r 0 1\.5s tplx"):
            self.make_store("simulations.yaml", "simulations_d2d.yaml", "other.yaml").get_entries()

    def test_a_new_ingredient_joins_the_record_of_its_run(self):
        store = self.make_simu5g_store()
        store.update_fingerprint("1234-abcd", ingredients="~tND", test_result="PASS", working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini",
                                 config="MultihopD2D", run_number=0, sim_time_limit="1.5s")
        store.write()
        self.assertEqual(self.read_file("simulations.yaml"), self.texts["simulations.yaml"])
        self.assertEqual(self.read_file("simulations_d2d.yaml"), self.texts["simulations_d2d.yaml"].replace("    sz: b0ab-80ed\n", "    sz: b0ab-80ed\n    ~tND: 1234-abcd\n"))

    def test_a_new_run_goes_after_its_working_directory_or_at_the_end_of_the_first_file(self):
        store = self.make_simu5g_store()
        key = dict(ini_file="omnetpp.ini", run_number=0, sim_time_limit="5s", ingredients="tplx", test_result="PASS")
        store.insert_fingerprint("1111-1111", working_directory="simulations/channelmodel", config="Other", **key)
        store.insert_fingerprint("2222-2222", working_directory="simulations/new", config="General", **key)
        store.write()
        configs = [entry["config"] for entry in parse(self.read_file("simulations.yaml"), "simulations.yaml")]
        self.assertEqual(list(dict.fromkeys(configs)),
                         ["Standalone", "VoIP-DL", "VoIP-UL", "InH-38901", "UMi-38901", "UMa-38901", "RMa-38901", "Other", "CBR-DL", "CBR-UL", "SchedulersTest", "General"])
        self.assertEqual(self.read_file("simulations_d2d.yaml"), self.texts["simulations_d2d.yaml"])

    def test_a_new_limit_of_a_stored_run_has_its_arguments_and_tags(self):
        store = self.make_simu5g_store()
        store.insert_fingerprint("1111-1111", working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini", config="MultihopD2D-rangeCheck", run_number=0,
                                 sim_time_limit="3s", ingredients="tplx", test_result="PASS")
        entry = store.find_entry(working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini", config="MultihopD2D-rangeCheck", run_number=0, sim_time_limit="3s", ingredients="tplx")
        self.assertEqual((entry["append_args"], entry["tags"], "notes" in entry, "timestamp" in entry), (["--warmup-period=0s"], ["radio", "nofading"], False, False))
        self.assertIs(entry.file, store.store_files[1])

    def test_a_missing_file_is_created(self):
        store = self.make_store("simulations.yaml", "new.yaml")
        self.assertEqual(len(store.get_entries()), 40)
        self.assertEqual(self.read_file("new.yaml"), "format: opp-fingerprint-store\nversion: 1\nrecords: []\n")
        self.assertEqual(self.read_file("simulations.yaml"), self.texts["simulations.yaml"])

    def test_the_store_of_a_project_with_two_files(self):
        folder = self.folder.name
        class Project:
            fingerprint_store = ["simulations.yaml", "simulations_d2d.yaml"]
            def get_full_path(self, path):
                return os.path.join(folder, path)
        store = store_module.get_correct_fingerprint_store(Project())
        self.assertEqual(store.file_names, [self.get_path("simulations.yaml"), self.get_path("simulations_d2d.yaml")])
        self.assertEqual(len(store.get_entries()), 72)

class TimestampTestCase(StoreFileTestCase):
    """A store keeps timestamps if its file had any (decision D5)."""
    def test_a_store_with_timestamps_sets_them(self):
        self.write_file("store.json", INET_STORE_SLICE)
        store = self.make_store("store.json")
        key = dict(working_directory="examples/adhoc/hostautoconf", ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit="100s")
        store.update_fingerprint("2222-2222", ingredients="tplx", **key)
        store.update_fingerprint("3333-3333", ingredients="~tNlb", **key)
        self.assertGreater(store.find_entry(ingredients="tplx", **key)["timestamp"], 1795460115.3316286)
        self.assertEqual(list(store.find_entry(ingredients="~tNlb", **key)), formats.ENTRY_FIELDS)

    def test_a_store_without_timestamps_gets_none(self):
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        store = self.make_store("store.yaml")
        key = dict(working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini", config="MultihopD2D", run_number=0, sim_time_limit="1.5s")
        store.update_fingerprint("2222-2222", ingredients="tplx", **key)
        store.update_fingerprint("3333-3333", ingredients="~tND", test_result="PASS", **key)
        store.write()
        self.assertEqual(self.read_file("store.yaml"), MULTIHOP_D2D_YAML.replace("9f17-605d", "2222-2222").replace("    sz: b0ab-80ed\n", "    sz: b0ab-80ed\n    ~tND: 3333-3333\n"))

    def test_a_new_store(self):
        for name, has_timestamp in [("store.json", True), ("store.yaml", False)]:
            with self.subTest(name=name):
                store = self.make_store(name)
                store.insert_fingerprint("1111-1111", test_result="PASS", **ENTRY_KEY)
                self.assertEqual("timestamp" in store.get_entries()[0], has_timestamp)

class InsertTestCase(StoreFileTestCase):
    def test_a_new_entry_without_a_test_result_passes(self):
        store = self.make_store("store.json")
        store.insert_fingerprint("1111-1111", ingredients="tplx", **ENTRY_KEY)
        store.update_fingerprint("2222-2222", ingredients="~tNl", **ENTRY_KEY)
        store.write()
        self.assertEqual([entry["test_result"] for entry in self.make_store("store.json").get_entries()], ["PASS", "PASS"])

    def test_a_store_that_the_reader_would_refuse_is_not_written(self):
        self.write_file("store.json", INET_STORE_SLICE)
        store = self.make_store("store.json")
        store.get_entries()[0]["config"] = 5
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: entry 1 .*: config must be a string, not 5"):
            store.write()
        self.assertEqual(self.read_file("store.json"), INET_STORE_SLICE)

class AppendArgsCheckTestCase(StoreFileTestCase):
    def test_the_ingredients_of_a_run_and_limit_have_the_same_arguments(self):
        self.write_file("store.json", json.dumps([make_entry(append_args=["--warmup-period=0s"]), make_entry("~tNl")]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: entry 1 and entry 2 have different append_args, \['--warmup-period=0s'\] and \[\], "
                                                                   r"for the run examples/x -f omnetpp\.ini -c General -r 0 10s: the ingredients of a run and limit run in one simulation"):
            self.make_store("store.json").get_entries()
        # another limit is another simulation
        self.write_file("store.json", json.dumps([make_entry(append_args=["--warmup-period=0s"]), make_entry("~tNl", sim_time_limit="20s")]))
        self.assertEqual(len(self.make_store("store.json").get_entries()), 2)

# three of the runs of SIMU5G_SIMULATIONS_D2D_CSV_SLICE, in the order of their keys
THREE_D2D_RUNS = dict(config_filter="MultihopD2D|D2DMulticast-1to2|MultiCell-CBR-DL", full_match=True)

class RunnerTestCase(StoreFileTestCase):
    """The fingerprint tests and updates use the arguments and the tags of the store (section 4.10 of the plan)."""
    def setUp(self):
        super().setUp()
        store_file, entries = parse_csv(SIMU5G_SIMULATIONS_D2D_CSV_SLICE)
        self.write_file("simulations_d2d.yaml", convert(store_file, entries, "simulations_d2d.yaml"))
        self.project = SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, test_parameters={"fingerprint": {"store": ["simulations_d2d.yaml"]}})
        # the stored runs come from the store; the configs are set here for the runs without stored_only, thus the
        # tests need no simulation project on the disk
        self.project.simulation_configs = [SimulationConfig(self.project, working_directory, "omnetpp.ini", config, num_runs=2)
                                           for working_directory, config in [("simulations/lte/d2d_multihop", "MultihopD2D"), ("simulations/lte/d2d_multicast", "D2DMulticast-1to2"),
                                                                             ("simulations/nr/test_numerology", "MultiCell-CBR-DL")]]
        self.project._simulation_configs_freshness_key = self.project._compute_simulation_configs_freshness_key()

    def get_test_groups(self, **kwargs):
        return fingerprint_task.get_fingerprint_test_tasks(simulation_project=self.project, stored_only=True, ingredients_list=["tplx", "tilx", "~tNl", "sz"], build=False, **THREE_D2D_RUNS, **kwargs).tasks

    def get_configs(self, tasks):
        # a test group runs the simulation of its tests, an update task its own
        return [(task.tasks[0] if hasattr(task, "tasks") else task).simulation_task.simulation_config.config for task in tasks]

    def test_a_test_has_the_arguments_and_the_tags_of_its_run(self):
        groups = self.get_test_groups()
        self.assertEqual(self.get_configs(groups), ["D2DMulticast-1to2", "MultihopD2D", "MultiCell-CBR-DL"])
        multicast_group, multihop_group, numerology_group = groups
        self.assertEqual([(task.ingredients, task.run_append_args, task.tags) for task in multihop_group.tasks],
                         [(ingredients, ["--warmup-period=0s"], ["radio"]) for ingredients in ["tplx", "tilx", "~tNl", "sz"]])
        self.assertEqual((multicast_group.tasks[0].run_append_args, numerology_group.tasks[0].simulation_task.run_number), ([], 1))
        # the arguments change the hash of a test, and a test without them keeps its hash
        task = multihop_group.tasks[0]
        with unittest.mock.patch.object(fingerprint_task.SimulationTestTask, "get_hash", lambda self, **kwargs: b"hash"):
            hash_with_arguments = task.get_hash()
            task.run_append_args = []
            self.assertNotEqual(hash_with_arguments, task.get_hash())
            self.assertEqual(task.get_hash(), fingerprint_task.FingerprintTestTask(simulation_task=task.simulation_task, ingredients="tplx").get_hash())

    def test_the_tag_filters(self):
        self.assertEqual(self.get_configs(self.get_test_groups(tag_filter="interference")), ["MultiCell-CBR-DL"])
        self.assertEqual(self.get_configs(self.get_test_groups(tag_filter="^radio$")), ["D2DMulticast-1to2", "MultihopD2D"])
        self.assertEqual(self.get_configs(self.get_test_groups(exclude_tag_filter="multicarrier")), ["D2DMulticast-1to2", "MultihopD2D"])
        self.assertEqual(fingerprint_task.matches_tag_filter([], "radio"), False)
        self.assertEqual(fingerprint_task.matches_tag_filter([], None, "radio"), True)

    def test_the_simulation_of_a_test_gets_the_arguments_of_its_run(self):
        multihop_group = self.get_test_groups()[1]
        calls = []
        def run(**kwargs):
            calls.append(kwargs)
            return SimulationTaskResult(subprocess_result=types.SimpleNamespace(returncode=0, stderr="",
                                        stdout="Fingerprint successfully verified: 9f17-605d/tplx, 38a7-1d23/tilx, 79d7-72ec/~tNl, b0ab-80ed/sz\n"))
        multihop_group.tasks[0].simulation_task.run = run
        results = multihop_group.run(output_stream=io.StringIO(), append_args=["--from-the-command-line"])
        self.assertEqual([result.result for result in results.results], ["PASS"] * 4)
        append_args = calls[0]["append_args"]
        self.assertEqual(append_args[-2:], ["--warmup-period=0s", "--from-the-command-line"])
        self.assertIn("--fingerprint", append_args)
        # a test that runs by itself
        task = multihop_group.tasks[1]
        with unittest.mock.patch.object(fingerprint_task.SimulationTestTask, "run", lambda self, **kwargs: kwargs):
            self.assertEqual(task.run(output_stream=io.StringIO())["append_args"][-1], "--warmup-period=0s")

    def test_an_update_runs_with_the_arguments_of_its_run(self):
        update_tasks = fingerprint_task.get_update_correct_fingerprint_tasks(simulation_project=self.project, stored_only=True, ingredients_list=["tplx", "tilx", "~tNl", "sz"],
                                                                             build=False, tag_filter="radio", exclude_tag_filter="interference", **THREE_D2D_RUNS).tasks
        self.assertEqual([(self.get_configs([task]), task.ingredients_list, task.run_append_args) for task in update_tasks],
                         [(["D2DMulticast-1to2"], ["tplx", "tilx", "~tNl", "sz"], []), (["MultihopD2D"], ["tplx", "tilx", "~tNl", "sz"], ["--warmup-period=0s"])])
        calls = []
        def run_protected(**kwargs):
            calls.append(kwargs)
            return SimulationTaskResult(subprocess_result=types.SimpleNamespace(returncode=0, stderr="",
                                        stdout="Fingerprint mismatch! calculated: 9f17-605d/tplx, 38a7-1d23/tilx, 79d7-72ec/~tNl, b0ab-80ed/sz expected\n"))
        update_tasks[1].simulation_task.run_protected = run_protected
        result = update_tasks[1].run_protected(output_stream=io.StringIO(), append_args=["--from-the-command-line"])
        self.assertEqual(calls[0]["append_args"][-2:], ["--warmup-period=0s", "--from-the-command-line"])
        self.assertEqual(result.result, "KEEP")
        # a run that the store does not hold has no arguments, and no tags for a tag filter
        update_tasks = fingerprint_task.get_update_correct_fingerprint_tasks(simulation_project=self.project, ingredients_list=["tplx"], build=False, run_number=1).tasks
        self.assertEqual([(self.get_configs([task]), task.run_append_args) for task in update_tasks],
                         [(["MultihopD2D"], []), (["D2DMulticast-1to2"], []), (["MultiCell-CBR-DL"], [])])

ITERATION_RUN = "$x==2 && $repetition==0"

class StoredRunsTestCase(StoreFileTestCase):
    """
    With stored_only, the fingerprint tests and updates take their runs from the store: the simulation configs of the
    project are not collected, so a stored run is never left out.
    """
    def setUp(self):
        super().setUp()
        # the entries of a run with two ingredients are one run; the folder holds no ini file at all
        self.write_file("store.json", json.dumps([make_entry(working_directory="examples/b", run_number=1), make_entry(working_directory="examples/b", run_number=ITERATION_RUN),
                                                  make_entry(working_directory="examples/b"), make_entry("~tNl", working_directory="examples/b"),
                                                  make_entry(working_directory="examples/a", config="Ext"), make_entry(working_directory="examples/a", sim_time_limit="20s")]))
        self.project = SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, test_parameters={"fingerprint": {"store": ["store.json"]}})
        def get_simulation_configs(**kwargs):
            raise AssertionError("the simulation configs were collected")
        self.project.get_simulation_configs = get_simulation_configs

    def get_test_groups(self, **kwargs):
        return fingerprint_task.get_fingerprint_test_tasks(simulation_project=self.project, stored_only=True, ingredients_list=["tplx", "~tNl"], build=False, concurrent=False, **kwargs).tasks

    def get_runs(self, tasks):
        # a test group runs the simulation of its tests, an update task its own
        return [(simulation_task.simulation_config.working_directory, simulation_task.simulation_config.config, simulation_task.run_number)
                for simulation_task in ((task.tasks[0] if hasattr(task, "tasks") else task).simulation_task for task in tasks)]

    def test_the_tests_are_the_runs_of_the_store_in_the_order_of_their_keys(self):
        groups = self.get_test_groups()
        self.assertEqual(self.get_runs(groups), [("examples/a", "Ext", 0), ("examples/a", "General", 0), ("examples/b", "General", 0), ("examples/b", "General", 1), ("examples/b", "General", ITERATION_RUN)])
        self.assertEqual([[task.ingredients for task in group.tasks] for group in groups], [["tplx"], ["tplx"], ["tplx", "~tNl"], ["tplx"], ["tplx"]])
        # the limit of a test comes from the store; the config only names the run
        self.assertEqual([group.tasks[0].simulation_task.sim_time_limit for group in groups], ["10s", "20s", "10s", "10s", "10s"])
        simulation_config = groups[0].tasks[0].simulation_task.simulation_config
        self.assertEqual((simulation_config.ini_file, simulation_config.sim_time_limit, simulation_config.abstract, simulation_config.emulation, simulation_config.user_interface),
                         ("omnetpp.ini", None, False, False, "Cmdenv"))

    def test_an_update_records_the_runs_of_the_store(self):
        update_tasks = fingerprint_task.get_update_correct_fingerprint_tasks(simulation_project=self.project, stored_only=True, ingredients_list=["tplx", "~tNl"], build=False, concurrent=False).tasks
        self.assertEqual(self.get_runs(update_tasks), [("examples/a", "Ext", 0), ("examples/a", "General", 0), ("examples/b", "General", 0), ("examples/b", "General", 1), ("examples/b", "General", ITERATION_RUN)])
        self.assertEqual([(task.ingredients_list, task.simulation_task.sim_time_limit) for task in update_tasks], [(["tplx"], "10s"), (["tplx"], "20s"), (["tplx", "~tNl"], "10s"), (["tplx"], "10s"), (["tplx"], "10s")])

    def test_the_filters_select_stored_runs(self):
        self.assertEqual(self.get_runs(self.get_test_groups(working_directory_filter="examples/b")), [("examples/b", "General", 0), ("examples/b", "General", 1), ("examples/b", "General", ITERATION_RUN)])
        self.assertEqual(self.get_runs(self.get_test_groups(config_filter="Ext")), [("examples/a", "Ext", 0)])
        self.assertEqual(self.get_runs(self.get_test_groups(exclude_filter="Ext")), [("examples/a", "General", 0), ("examples/b", "General", 0), ("examples/b", "General", 1), ("examples/b", "General", ITERATION_RUN)])
        self.assertEqual(self.get_runs(self.get_test_groups(run_number=1)), [("examples/b", "General", 1)])
        self.assertEqual(self.get_runs(self.get_test_groups(run_number=ITERATION_RUN)), [("examples/b", "General", ITERATION_RUN)])
        # a run number filter matches the whole run number, or the whole iteration-variable run filter
        self.assertEqual(self.get_runs(self.get_test_groups(run_number_filter="1")), [("examples/b", "General", 1)])
        self.assertEqual(self.get_runs(self.get_test_groups(run_number_filter=r"\$x==2.*")), [("examples/b", "General", ITERATION_RUN)])
        self.assertEqual(self.get_runs(self.get_test_groups(exclude_run_number_filter="0|1")), [("examples/b", "General", ITERATION_RUN)])
        # the explicit configs of a caller select their stored runs
        self.assertEqual(self.get_runs(self.get_test_groups(simulation_configs=[SimulationConfig(self.project, "examples/a", "omnetpp.ini", "Ext")])), [("examples/a", "Ext", 0)])
        with self.assertRaisesRegex(Exception, "Number of found and expected simulation tasks mismatch"):
            self.get_test_groups(expected_num_tasks=4)

    def test_a_run_that_cannot_start_reports_error(self):
        tasks = fingerprint_task.get_fingerprint_test_tasks(simulation_project=self.project, stored_only=True, ingredients_list=["tplx", "~tNl"], build=False, concurrent=False)
        for group in tasks.tasks:
            group.tasks[0].simulation_task.run_protected = lambda **kwargs: (_ for _ in ()).throw(FileNotFoundError(2, "No such file or directory"))
        results = list(fingerprint_task.get_fingerprint_test_results(tasks.run(output_stream=io.StringIO())))
        self.assertEqual([(result.task.ingredients, result.result) for result in results], [("tplx", "ERROR"), ("tplx", "ERROR"), ("tplx", "ERROR"), ("~tNl", "ERROR"), ("tplx", "ERROR"), ("tplx", "ERROR")])

    def test_a_missing_store_file_stops_the_test(self):
        # a stored-only test runs the runs of the store: with a file of it missing, it would test nothing of the file
        project = SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, test_parameters={"fingerprint": {"store": ["store.json", "missing.yaml"]}})
        project.get_simulation_configs = self.project.get_simulation_configs
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"^Fingerprint store file not found: .*/missing\.yaml$"):
            fingerprint_task.get_fingerprint_test_tasks(simulation_project=project, stored_only=True, build=False, concurrent=False)

    def make_project_with_disabled_feature(self):
        """The project of the store, in which the feature FeatureB, which owns examples/b, is disabled."""
        os.makedirs(self.get_path("examples"))
        self.write_file("examples/package.ned", "package test.examples;\n")
        self.write_file(".oppfeatures", '<?xml version="1.0" ?>\n<features cppSourceRoots="src">\n'
                                        '    <feature id="FeatureB" name="Feature B" initiallyEnabled="false" nedPackages="test.examples.b"/>\n</features>\n')
        project = SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, ned_folders=["examples"], test_parameters={"fingerprint": {"store": ["store.json"]}})
        project.get_simulation_configs = self.project.get_simulation_configs
        return project

    def test_a_run_of_a_disabled_feature_is_skipped_as_expected(self):
        project = self.make_project_with_disabled_feature()
        self.assertEqual(features.get_disabled_feature_by_config_folder(project), {"examples/b": "FeatureB"})
        self.assertEqual(features.get_disabled_feature_config_folders(project), ["examples/b"])
        tasks = fingerprint_task.get_fingerprint_test_tasks(simulation_project=project, stored_only=True, ingredients_list=["tplx", "~tNl"], build=False, concurrent=False)
        self.assertEqual([group.tasks[0].simulation_task.simulation_config.disabled_feature for group in tasks.tasks], [None, None, "FeatureB", "FeatureB", "FeatureB"])
        # the runs of examples/a are not SKIPped: they would run, which the stub stops
        for group in tasks.tasks[:2]:
            group.tasks[0].simulation_task.run_protected = lambda **kwargs: (_ for _ in ()).throw(FileNotFoundError(2, "No such file or directory"))
        results = list(fingerprint_task.get_fingerprint_test_results(tasks.run(output_stream=io.StringIO())))
        self.assertEqual([(result.task.ingredients, result.result, result.expected, result.reason) for result in results],
                         [("tplx", "ERROR", False, "Exception during task execution")] * 2 +
                         [(ingredients, "SKIP", True, "Disabled feature FeatureB") for ingredients in ["tplx", "~tNl", "tplx", "tplx"]])

    def test_an_update_skips_a_run_of_a_disabled_feature_as_expected(self):
        project = self.make_project_with_disabled_feature()
        entries = formats.read_fingerprint_store(self.get_path("store.json"))
        update_tasks = fingerprint_task.get_update_correct_fingerprint_tasks(simulation_project=project, stored_only=True, ingredients_list=["tplx", "~tNl"], build=False, concurrent=False,
                                                                             working_directory_filter="examples/b")
        results = update_tasks.run(output_stream=io.StringIO())
        self.assertEqual([(result.result, result.expected, result.reason) for result in results.results], [("SKIP", True, "Disabled feature FeatureB")] * 3)
        self.assertEqual(formats.read_fingerprint_store(self.get_path("store.json")), entries)

class ConverterTestCase(StoreFileTestCase):
    """The converter of store files, opp_convert_fingerprint_store, and read_fingerprint_store()."""
    def convert(self, inputs, output, **kwargs):
        return formats.convert_fingerprint_store([self.get_path(name) for name in inputs], self.get_path(output), **kwargs)

    def test_inet_s_store_converts_into_every_syntax_and_layout_and_back(self):
        self.write_file("store.json", INET_STORE_SLICE)
        entries = formats.read_fingerprint_store(self.get_path("store.json"))
        for name, layout in [("grouped.yaml", "grouped"), ("grouped.json", "grouped"), ("unrolled.yaml", "unrolled")]:
            with self.subTest(name=name):
                self.convert(["store.json"], name, layout=layout)
                self.assertEqual(formats.read_fingerprint_store(self.get_path(name)), entries)
                self.convert([name], "back.json", layout="unrolled")
                self.assertEqual(self.read_file("back.json"), INET_STORE_SLICE)
        # the output has the layout of the input, unless the layout is given
        output_file, _ = self.convert(["store.json"], "default.yaml")
        self.assertEqual(output_file.layout, "unrolled")
        self.assertIn("ingredients", formats._load_yaml(self.read_file("default.yaml"), "default.yaml")[0])

    def test_simu5g_s_files_merged_into_one(self):
        for name, text in [("with-veins.csv.off", WITH_VEINS_CSV_OFF), ("simulations.csv", SIMU5G_SIMULATIONS_CSV_SLICE), ("simulations_d2d.csv", SIMU5G_SIMULATIONS_D2D_CSV_SLICE)]:
            self.write_file(name, text)
        inputs = ["with-veins.csv.off", "simulations.csv", "simulations_d2d.csv"]
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"3 input files go into one output file only when merged"):
            self.convert(inputs, "store.yaml")
        self.assertFalse(os.path.exists(self.get_path("store.yaml")))
        output_file, entries = self.convert(inputs, "store.yaml", merge=True)
        # the entries follow each other in the order of the files, and the rows keep their order
        self.assertEqual(entries, [entry for name in inputs for entry in formats.read_fingerprint_store(self.get_path(name))])
        self.assertEqual(formats.read_fingerprint_store(self.get_path("store.yaml")), entries)
        self.assertEqual((output_file.layout, output_file.sorted, output_file.notes), ("grouped", False, ["These simulations are currently excluded from fingerprint tests, because they require Veins."]))

    def test_the_same_entry_in_two_merged_files(self):
        self.write_file("a.json", json.dumps([make_entry()]))
        self.write_file("b.yaml", formats.format_fingerprint_store(formats.FingerprintStoreFile("b.yaml"), [make_entry(fingerprint="2222-2222")]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"a\.json: entry 1 and .*b\.yaml: record 1 are both the entry of examples/x -f omnetpp\.ini -c General -r 0 10s tplx"):
            self.convert(["a.json", "b.yaml"], "store.yaml", merge=True)

    def test_the_layout_of_the_output(self):
        self.write_file("a.json", json.dumps([make_entry()]))
        self.write_file("b.yaml", formats.format_fingerprint_store(formats.FingerprintStoreFile("b.yaml"), [make_entry(config="B")]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"the input files have different layouts, unrolled and grouped: give the layout of the output"):
            self.convert(["a.json", "b.yaml"], "store.yaml", merge=True)
        self.assertEqual(self.convert(["a.json", "b.yaml"], "store.yaml", merge=True, layout="grouped")[0].layout, "grouped")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.csv: a CSV file has the grouped layout"):
            self.convert(["a.json"], "store.csv", layout="unrolled", drop=["timestamp"])
        self.assertEqual(self.convert(["a.json"], "store.csv", drop=["timestamp"])[0].layout, "grouped")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.txt: unknown kind of fingerprint store file"):
            self.convert(["a.json"], "store.txt")

    def test_a_field_that_the_output_cannot_hold_is_dropped_only_when_asked(self):
        self.write_file("store.json", INET_STORE_SLICE)
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"simulations\.csv: the CSV file cannot hold the timestamp of 23 entries .*: a CSV file has no timestamps; drop the field timestamp to convert without it"):
            self.convert(["store.json"], "simulations.csv")
        self.assertFalse(os.path.exists(self.get_path("simulations.csv")))
        _, entries = self.convert(["store.json"], "simulations.csv", drop=["timestamp"])
        self.assertEqual(formats.read_fingerprint_store(self.get_path("simulations.csv")), entries)
        self.assertFalse(any("timestamp" in entry for entry in entries))
        for drop, pattern in [(["itervars"], r"itervars cannot be dropped: every entry has it"),
                              (["timestmap"], r"no entry of .*store\.json has the field timestmap to drop")]:
            with self.subTest(drop=drop):
                with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
                    self.convert(["store.json"], "store.yaml", drop=drop)
        # the itervars of a CSV file are always the default, so the hint does not name them
        self.write_file("itervars.json", json.dumps([make_entry(itervars="$repetition==1")]))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"reading it gives \$repetition==0; drop the field timestamp to convert without it$"):
            self.convert(["itervars.json"], "simulations.csv")

    def test_the_notes_of_a_file_need_the_grouped_layout(self):
        self.write_file("with-veins.csv.off", WITH_VEINS_CSV_OFF)
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: the unrolled layout has no place for the notes of the file: .*; drop the field notes to convert without it"):
            self.convert(["with-veins.csv.off"], "store.json", layout="unrolled")
        output_file, entries = self.convert(["with-veins.csv.off"], "store.json", layout="unrolled", drop=["notes"])
        self.assertEqual((output_file.notes, formats.read_fingerprint_store(self.get_path("store.json"))), ([], entries))

    def test_a_value_that_reads_back_as_another_value_stops_the_conversion(self):
        # a YAML file can hold a date, and a mapping with a number as its key: a JSON file cannot
        self.write_file("store.yaml", MULTIHOP_D2D_YAML.replace("  fingerprints:", "  since: 2026-12-10\n  fingerprints:"))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: a JSON file cannot hold the since of 4 entries \(simulations/lte/d2d_multihop -f omnetpp\.ini -c MultihopD2D -r 0 1\.5s tplx, .*: "
                                                                   r"Object of type date is not JSON serializable; drop the field since to convert without it"):
            self.convert(["store.yaml"], "store.json")
        self.write_file("store.yaml", MULTIHOP_D2D_YAML.replace("  fingerprints:", "  limits: {1: 2s}\n  fingerprints:"))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: a JSON file of the grouped layout would not hold the limits of 4 entries .*: they read back with other values; drop the field limits to convert without it"):
            self.convert(["store.yaml"], "store.json")
        self.assertFalse(os.path.exists(self.get_path("store.json")))
        _, entries = self.convert(["store.yaml"], "store.json", drop=["limits"])
        self.assertEqual(formats.read_fingerprint_store(self.get_path("store.json")), entries)

    def test_the_command(self):
        main = importlib.import_module("opp_repl.main")
        self.write_file("simulations.csv", SIMU5G_SIMULATIONS_CSV_SLICE)
        def run(*args):
            stdout = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", ["opp_convert_fingerprint_store", *args]), unittest.mock.patch.object(main, "initialize_logging"), \
                 unittest.mock.patch.object(sys, "stdout", stdout):
                main.convert_fingerprint_store_main()
            return stdout.getvalue()
        self.assertEqual(run(self.get_path("simulations.csv"), "-o", self.get_path("store.yaml")),
                         f"Wrote {self.get_path('store.yaml')}: 40 entries, 10 records, YAML, grouped layout\n")
        self.assertEqual(run(self.get_path("store.yaml"), "-o", self.get_path("store.json"), "--layout", "unrolled"),
                         f"Wrote {self.get_path('store.json')}: 40 entries, JSON, unrolled layout\n")
        with self.assertLogs("opp_repl.main", level="ERROR") as logs, self.assertRaises(SystemExit) as exit:
            run(self.get_path("store.json"), "-o", self.get_path("store.csv"), "--drop", "itervars")
        self.assertEqual((exit.exception.code, logs.output), (1, ["ERROR:opp_repl.main:itervars cannot be dropped: every entry has it"]))

OLD_ENVIRONMENT = "omnetpp-6.4.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39"
NEW_ENVIRONMENT = "omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39"

def make_recorded_entries(*environments):
    """The entries of make_labeled_entries(), the first four with the given environments, the fifth with none."""
    entries = make_labeled_entries()
    for entry, environment in zip(entries, environments):
        if environment is not None:
            entry["recorded_with"] = environment
    return entries

class RecordedWithTestCase(StoreFileTestCase):
    """The environment in which each fingerprint was recorded, in the field recorded_with."""
    def test_the_unrolled_layout(self):
        # after the ten fields, before the list fields
        entries = make_recorded_entries(OLD_ENVIRONMENT)
        text = format_entries(entries, "store.json", sorted=False)
        self.assertEqual(list(json.loads(text)[0]), formats.ENTRY_FIELDS[:8] + ["itervars", "recorded_with", "append_args", "tags", "notes"])
        self.assertNotIn("recorded_with", json.loads(text)[1])
        self.assertEqual(parse(text, "store.json"), entries)

    def test_one_string_for_a_record(self):
        entries = make_recorded_entries(*[OLD_ENVIRONMENT] * 4)
        text = format_entries(entries, "store.yaml", sorted=False)
        self.assertIn("    sz: b0ab-80ed\n  recorded_with: omnetpp-6.4.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39\n", text)
        self.assertEqual(parse(text, "store.yaml"), entries)

    def test_a_mapping_when_the_ingredients_differ(self):
        # a tilx-only re-record in another environment; an ingredient without one is not in the mapping
        entries = make_recorded_entries(OLD_ENVIRONMENT, NEW_ENVIRONMENT, OLD_ENVIRONMENT, None)
        text = format_entries(entries, "store.yaml", sorted=False)
        self.assertEqual(text.count("- working_directory"), 2)
        self.assertIn("    sz: b0ab-80ed\n  recorded_with:\n    tplx: omnetpp-6.4.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39\n"
                      "    tilx: omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39\n"
                      "    ~tNl: omnetpp-6.4.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39\n- working_directory", text)
        self.assertEqual(parse(text, "store.yaml"), entries)
        text = format_entries(entries, "store.json", layout="grouped", sorted=False)
        self.assertEqual(json.loads(text)["records"][0]["recorded_with"], {"tplx": OLD_ENVIRONMENT, "tilx": NEW_ENVIRONMENT, "~tNl": OLD_ENVIRONMENT})
        self.assertEqual(parse(text, "store.json"), entries)

    def test_all_four_formats_convert_into_each_other(self):
        entries = sorted(make_recorded_entries(OLD_ENVIRONMENT, NEW_ENVIRONMENT, OLD_ENVIRONMENT, None, NEW_ENVIRONMENT), key=formats.get_unrolled_sort_key)
        formats_ = [("store.json", "unrolled"), ("store.json", "grouped"), ("store.yaml", "unrolled"), ("store.yaml", "grouped")]
        for name, layout in formats_:
            text = format_entries(entries, name, layout=layout)
            for other_name, other_layout in formats_:
                with self.subTest(source=(name, layout), target=(other_name, other_layout)):
                    self.assertEqual(parse(format_entries(parse(text, name), other_name, layout=other_layout), other_name), entries)

    def test_a_file_keeps_the_environments_if_it_had_any(self):
        self.assertFalse(formats.parse_fingerprint_store(INET_STORE_SLICE, "store.json")[0].recorded_with)
        self.assertFalse(formats.parse_fingerprint_store(MULTIHOP_D2D_YAML, "store.yaml")[0].recorded_with)
        text = format_entries(make_recorded_entries(None, OLD_ENVIRONMENT), "store.yaml")
        self.assertTrue(formats.parse_fingerprint_store(text, "store.yaml")[0].recorded_with)
        self.assertFalse(formats.FingerprintStoreFile("store.yaml").recorded_with)

    def test_wrong_values(self):
        record = "- {working_directory: x, config: General, sim_time_limit: 1s, fingerprints: {tplx: 1111-1111, sz: 2222-2222}, "
        for text, pattern in [(record + "recorded_with: 1.5}\n", r"store\.yaml: record 1: recorded_with must be a string, or a mapping from some of the ingredients of the fingerprints to strings, "
                                                                 r"not 1\.5 \(quote it in a YAML file\)"),
                              (record + "recorded_with: [a]}\n", r"store\.yaml: record 1: recorded_with must be a string, or a mapping"),
                              (record + "recorded_with: {tilx: a}}\n", r"store\.yaml: record 1: the ingredients tilx of recorded_with have no fingerprint"),
                              (record + "recorded_with: {sz: 2}}\n", r"store\.yaml: record 1 \(x -f omnetpp\.ini -c General -r 0 1s sz\): recorded_with must be a string such as "
                                                                     r"'omnetpp-6\.5\.0; debug; clang-18\.1\.3; linux-x86_64-glibc2\.39', not 2 \(quote it in a YAML file\)")]:
            with self.subTest(text=text):
                with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
                    parse(text, "store.yaml")
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.json: entry 1 \(.*\): recorded_with must be a string such as .*, not None$"):
            parse(json.dumps([make_entry(recorded_with=None)]), "store.json")

    def test_a_csv_file_has_no_column_for_it(self):
        self.write_file("store.yaml", format_entries(make_recorded_entries(OLD_ENVIRONMENT), "store.yaml", sorted=False))
        with self.assertRaisesRegex(formats.FingerprintStoreError, r"store\.csv: the CSV file cannot hold the recorded_with of 1 entries \(simulations/lte/d2d_multihop .* tplx\): "
                                                                   r"a CSV file has no column for it; drop the field recorded_with to convert without it"):
            formats.convert_fingerprint_store(self.get_path("store.yaml"), self.get_path("store.csv"))
        self.assertFalse(os.path.exists(self.get_path("store.csv")))
        formats.convert_fingerprint_store(self.get_path("store.yaml"), self.get_path("store.csv"), drop=["recorded_with"])
        self.assertEqual(formats.read_fingerprint_store(self.get_path("store.csv")), make_labeled_entries())
        # a field that the store knows can be dropped from a file without it
        formats.convert_fingerprint_store(self.get_path("store.csv"), self.get_path("again.csv"), drop=["recorded_with"])

    def test_a_new_ingredient_does_not_get_the_environment_of_the_others(self):
        self.write_file("store.yaml", format_entries(make_recorded_entries(*[OLD_ENVIRONMENT] * 4), "store.yaml", sorted=False))
        store = self.make_store("store.yaml")
        key = dict(working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini", config="MultihopD2D", run_number=0, sim_time_limit="1.5s")
        store.insert_fingerprint("3333-3333", ingredients="~tND", **key)
        entry = store.find_entry(ingredients="~tND", **key)
        self.assertNotIn("recorded_with", entry)
        self.assertEqual((entry["append_args"], entry["tags"]), (["--warmup-period=0s"], ["radio", "nofading"]))
        store.write()
        self.assertIn("    ~tND: 3333-3333\n  recorded_with:\n    tplx: omnetpp-6.4.0", self.read_file("store.yaml"))

    def test_the_converter_stamps_the_entries_without_one(self):
        self.write_file("store.yaml", format_entries(make_recorded_entries(OLD_ENVIRONMENT), "store.yaml", sorted=False))
        output_file, entries = formats.convert_fingerprint_store(self.get_path("store.yaml"), self.get_path("stamped.json"), layout="unrolled", recorded_with=NEW_ENVIRONMENT)
        self.assertEqual([entry["recorded_with"] for entry in formats.read_fingerprint_store(self.get_path("stamped.json"))], [OLD_ENVIRONMENT] + [NEW_ENVIRONMENT] * 4)
        self.assertTrue(output_file.recorded_with)
        # a CSV file converted with the stamp: one string for each record
        self.write_file("simulations.csv", SIMU5G_SIMULATIONS_D2D_CSV_SLICE)
        formats.convert_fingerprint_store(self.get_path("simulations.csv"), self.get_path("simulations.yaml"), recorded_with=NEW_ENVIRONMENT)
        text = self.read_file("simulations.yaml")
        self.assertEqual((text.count(f"  recorded_with: {NEW_ENVIRONMENT}\n"), text.count("- working_directory")), (8, 8))

    def test_the_converter_refuses_a_wrong_stamp(self):
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        for output, kwargs, pattern in [("stamped.yaml", dict(recorded_with="current"), r"the environment to stamp: 'current' is not an environment string"),
                                        ("stamped.yaml", dict(recorded_with="omnetpp-6.5.0; debug"), r"the environment to stamp: 'omnetpp-6\.5\.0; debug' is not an environment string"),
                                        ("stamped.yaml", dict(recorded_with=NEW_ENVIRONMENT, drop=["recorded_with"]), r"recorded_with cannot be both dropped and stamped"),
                                        ("stamped.csv", dict(recorded_with=NEW_ENVIRONMENT), r"stamped\.csv: a CSV file has no column for recorded_with: convert into a JSON or YAML file to stamp the environment")]:
            with self.subTest(output=output, kwargs=kwargs):
                with self.assertRaisesRegex(formats.FingerprintStoreError, pattern):
                    formats.convert_fingerprint_store(self.get_path("store.yaml"), self.get_path(output), **kwargs)
                self.assertFalse(os.path.exists(self.get_path(output)))

    def test_the_stamp_of_the_command(self):
        main = importlib.import_module("opp_repl.main")
        environment = importlib.import_module("opp_repl.test.fingerprint.environment")
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        project = object()
        calls = []
        def get_fingerprint_environment(simulation_project, mode):
            calls.append((simulation_project, mode))
            return NEW_ENVIRONMENT
        def run(*args):
            stdout = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", ["opp_convert_fingerprint_store", self.get_path("store.yaml"), "-o", self.get_path("stamped.yaml"), *args]), \
                 unittest.mock.patch.object(main, "initialize_logging"), unittest.mock.patch.object(sys, "stdout", stdout), \
                 unittest.mock.patch.object(main, "find_opp_files", return_value=[]), unittest.mock.patch.object(main, "determine_default_simulation_project", return_value=project), \
                 unittest.mock.patch.object(environment, "get_fingerprint_environment", get_fingerprint_environment):
                main.convert_fingerprint_store_main()
            return stdout.getvalue()
        self.assertEqual(run("--recorded-with", "current", "-m", "debug"),
                         f"Wrote {self.get_path('stamped.yaml')}: 4 entries, 1 records, YAML, grouped layout; the entries without an environment were recorded with {NEW_ENVIRONMENT}\n")
        self.assertEqual(calls, [(project, "debug")])
        self.assertIn(f"  recorded_with: {NEW_ENVIRONMENT}\n", self.read_file("stamped.yaml"))
        run("--recorded-with", OLD_ENVIRONMENT)
        self.assertIn(f"  recorded_with: {OLD_ENVIRONMENT}\n", self.read_file("stamped.yaml"))
        for args, message in [(["--recorded-with", "current"], "--recorded-with current needs the build mode of the values, for example -m debug"),
                              (["--recorded-with", OLD_ENVIRONMENT, "-m", "debug"], "-m gives the build mode of --recorded-with current, and a string names its own mode")]:
            with self.subTest(args=args):
                with self.assertLogs("opp_repl.main", level="ERROR") as logs, self.assertRaises(SystemExit) as exit:
                    run(*args)
                self.assertEqual((exit.exception.code, logs.output), (1, ["ERROR:opp_repl.main:" + message]))
        self.assertEqual(len(calls), 1)

    def test_the_test_map_ignores_it(self):
        # a new environment does not change the expected value, so it selects no test
        select = importlib.import_module("opp_repl.test.test_map.select")
        old, new = make_recorded_entries(OLD_ENVIRONMENT), make_recorded_entries(NEW_ENVIRONMENT)
        self.assertEqual(select.get_fingerprint_store_test_keys(old), select.get_fingerprint_store_test_keys(new))
        self.assertEqual(select.get_fingerprint_store_test_keys(old), select.get_fingerprint_store_test_keys(make_labeled_entries()))

MULTIHOP_D2D_KEY = dict(working_directory="simulations/lte/d2d_multihop", ini_file="omnetpp.ini", config="MultihopD2D", run_number=0, sim_time_limit="1.5s")

class RecordingTheEnvironmentTestCase(StoreFileTestCase):
    """An update writes the environment of a new value into the files that keep them (decisions D2 and D6)."""
    def make_project(self, recorded_with=None, store="store.yaml"):
        fingerprint_parameters = {"store": store}
        if recorded_with is not None:
            fingerprint_parameters["recorded_with"] = recorded_with
        return SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, test_parameters={"fingerprint": fingerprint_parameters})

    def make_store(self, *names, recorded_with=None):
        return store_module.FingerprintStore(self.make_project(recorded_with), [self.get_path(name) for name in names])

    def write_recorded_file(self, name, *environments):
        return self.write_file(name, format_entries(make_recorded_entries(*environments), name, sorted=False))

    def test_a_kept_value_keeps_its_environment(self):
        # the value was recorded in the old environment, and checked in the new one
        self.write_recorded_file("store.yaml", *[OLD_ENVIRONMENT] * 4)
        text = self.read_file("store.yaml")
        store = self.make_store("store.yaml", recorded_with=True)
        for ingredients, fingerprint in [("tplx", "9f17-605d"), ("tilx", "38a7-1d23"), ("~tNl", "79d7-72ec"), ("sz", "b0ab-80ed")]:
            store.update_fingerprint(fingerprint, ingredients=ingredients, recorded_with=NEW_ENVIRONMENT, **MULTIHOP_D2D_KEY)
        store.write()
        self.assertEqual(self.read_file("store.yaml"), text)

    def test_a_new_value_of_one_ingredient(self):
        self.write_recorded_file("store.yaml", *[OLD_ENVIRONMENT] * 4)
        store = self.make_store("store.yaml")
        store.update_fingerprint("1234-5678", ingredients="tilx", recorded_with=NEW_ENVIRONMENT, **MULTIHOP_D2D_KEY)
        store.write()
        self.assertIn("    tilx: 1234-5678\n    ~tNl: 79d7-72ec\n    sz: b0ab-80ed\n  recorded_with:\n"
                      f"    tplx: {OLD_ENVIRONMENT}\n    tilx: {NEW_ENVIRONMENT}\n    ~tNl: {OLD_ENVIRONMENT}\n    sz: {OLD_ENVIRONMENT}\n", self.read_file("store.yaml"))

    def test_a_new_entry(self):
        self.write_file("store.yaml", MULTIHOP_D2D_YAML)
        store = self.make_store("store.yaml", recorded_with=True)
        store.update_fingerprint("3333-3333", ingredients="~tND", test_result="PASS", recorded_with=NEW_ENVIRONMENT, **MULTIHOP_D2D_KEY)
        store.insert_fingerprint("4444-4444", ingredients="tplx", recorded_with=NEW_ENVIRONMENT, **dict(MULTIHOP_D2D_KEY, sim_time_limit="3s"))
        store.write()
        self.assertEqual(self.read_file("store.yaml"),
                         MULTIHOP_D2D_YAML.replace("    sz: b0ab-80ed\n", f"    sz: b0ab-80ed\n    ~tND: 3333-3333\n  recorded_with:\n    ~tND: {NEW_ENVIRONMENT}\n") +
                         "- working_directory: simulations/lte/d2d_multihop\n  config: MultihopD2D\n  sim_time_limit: 3s\n  append_args: [--warmup-period=0s]\n  tags: [radio]\n"
                         f"  fingerprints:\n    tplx: 4444-4444\n  recorded_with: {NEW_ENVIRONMENT}\n")

    def test_the_switch_off_writes_nothing(self):
        # INET's store stays as it is
        self.write_file("store.json", INET_STORE_SLICE)
        for recorded_with in [None, False]:
            with self.subTest(recorded_with=recorded_with):
                store = self.make_store("store.json", recorded_with=recorded_with)
                self.assertFalse(store.records_environment())
                key = dict(working_directory="examples/adhoc/hostautoconf", ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit="100s")
                store.update_fingerprint("2222-2222", ingredients="tplx", recorded_with=NEW_ENVIRONMENT, **key)
                store.insert_fingerprint("3333-3333", ingredients="sz", recorded_with=NEW_ENVIRONMENT, **key)
                self.assertFalse(any("recorded_with" in entry for entry in store.get_entries()))

    def test_a_file_that_has_one_keeps_recording(self):
        # with the switch off, a file of the store with an environment gets them, another file does not
        self.write_recorded_file("recorded.yaml", None, OLD_ENVIRONMENT)
        self.write_file("other.yaml", MULTIHOP_D2D_YAML.replace("MultihopD2D", "Other"))
        store = self.make_store("recorded.yaml", "other.yaml")
        self.assertTrue(store.records_environment())
        self.assertEqual([store.records_environment(store_file) for store_file in store.store_files], [True, False])
        store.update_fingerprint("1234-5678", ingredients="tplx", recorded_with=NEW_ENVIRONMENT, **MULTIHOP_D2D_KEY)
        store.update_fingerprint("1234-5678", ingredients="tplx", recorded_with=NEW_ENVIRONMENT, **dict(MULTIHOP_D2D_KEY, config="Other"))
        self.assertEqual(store.find_entry(ingredients="tplx", **MULTIHOP_D2D_KEY)["recorded_with"], NEW_ENVIRONMENT)
        self.assertNotIn("recorded_with", store.find_entry(ingredients="tplx", **dict(MULTIHOP_D2D_KEY, config="Other")))

    def test_the_switch_is_true_or_false(self):
        with self.assertRaisesRegex(ValueError, r"test_parameters\['fingerprint'\]\['recorded_with'\] for project 'fingerprint_store_test' must be True or False, got 'yes'"):
            self.make_project("yes")

class UpdateTheEnvironmentTestCase(StoreFileTestCase):
    """The fingerprint update writes the environment of the values it records, without simulations."""
    def make_project(self, recorded_with):
        store_file, entries = parse_csv(SIMU5G_SIMULATIONS_D2D_CSV_SLICE)
        # the multicast run expected an error, and now finishes with the same values
        for entry in entries:
            if entry["config"] == "D2DMulticast-1to2":
                entry["test_result"] = "ERROR"
        self.write_file("simulations_d2d.yaml", convert(store_file, entries, "simulations_d2d.yaml"))
        return SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name,
                                 test_parameters={"fingerprint": {"store": ["simulations_d2d.yaml"], "recorded_with": recorded_with}})

    def update(self, recorded_with):
        """Runs the update of the three runs, in which the tilx of MultihopD2D changes; returns the calls of get_fingerprint_environment()."""
        project = self.make_project(recorded_with)
        update_tasks = fingerprint_task.get_update_correct_fingerprint_tasks(simulation_project=project, stored_only=True, ingredients_list=["tplx", "tilx", "~tNl", "sz"], build=False, concurrent=False, **THREE_D2D_RUNS)
        for task in update_tasks.tasks:
            values = [("1234-5678" if (task.simulation_task.simulation_config.config, ingredients) == ("MultihopD2D", "tilx") else task.get_stored_fingerprint_entry(ingredients)["fingerprint"]) + "/" + ingredients
                      for ingredients in task.ingredients_list]
            stdout = "Fingerprint mismatch! calculated: " + ", ".join(values) + " expected\n"
            task.simulation_task.run_protected = lambda stdout=stdout, **kwargs: SimulationTaskResult(subprocess_result=types.SimpleNamespace(returncode=0, stderr="", stdout=stdout))
        calls = []
        def get_fingerprint_environment(simulation_project, mode):
            calls.append((simulation_project, mode))
            return NEW_ENVIRONMENT
        with unittest.mock.patch.object(fingerprint_task, "get_fingerprint_environment", get_fingerprint_environment):
            results = update_tasks.run(output_stream=io.StringIO())
        self.assertEqual([result.result for result in results.results], ["UPDATE", "UPDATE", "KEEP"])
        return project, calls

    def test_an_update_writes_the_environment_of_the_new_values(self):
        project, calls = self.update(True)
        # computed once, for the mode of the update
        self.assertEqual(calls, [(project, "debug")])
        records = formats._load_yaml(self.read_file("simulations_d2d.yaml"), "simulations_d2d.yaml")["records"]
        records = {record["config"]: record for record in records if record["config"] in ["MultihopD2D", "D2DMulticast-1to2", "MultiCell-CBR-DL"]}
        # the changed value
        self.assertEqual(records["MultihopD2D"]["recorded_with"], {"tilx": NEW_ENVIRONMENT})
        # the entries that expected ERROR now expect PASS in this environment, with the same values
        self.assertNotIn("test_result", records["D2DMulticast-1to2"])
        self.assertEqual(records["D2DMulticast-1to2"]["recorded_with"], NEW_ENVIRONMENT)
        # the kept values
        self.assertNotIn("recorded_with", records["MultiCell-CBR-DL"])

    def test_the_switch_off(self):
        project, calls = self.update(False)
        self.assertEqual(calls, [])
        self.assertNotIn("recorded_with", self.read_file("simulations_d2d.yaml"))
        self.assertIn("1234-5678", self.read_file("simulations_d2d.yaml"))

class TestTheEnvironmentTestCase(StoreFileTestCase):
    """A fingerprint test names the parts of the environment that differ from those of a FAIL's value (decision D8)."""
    def make_project(self, recorded_with):
        store_file, entries = parse_csv(SIMU5G_SIMULATIONS_D2D_CSV_SLICE)
        for entry in entries:
            if entry["config"] == "MultihopD2D" and recorded_with is not None:
                entry["recorded_with"] = recorded_with
        self.write_file("simulations_d2d.yaml", convert(store_file, entries, "simulations_d2d.yaml"))
        return SimulationProject(name="fingerprint_store_test", root_folder=self.folder.name, test_parameters={"fingerprint": {"store": ["simulations_d2d.yaml"]}})

    def run_tests(self, recorded_with):
        """Runs the tests of MultihopD2D, whose tplx and sz values changed; returns the results, the summary line and the calls of get_fingerprint_environment()."""
        project = self.make_project(recorded_with)
        calls = []
        def get_fingerprint_environment(simulation_project, mode):
            calls.append((simulation_project, mode))
            return NEW_ENVIRONMENT
        with unittest.mock.patch.object(fingerprint_task, "get_fingerprint_environment", get_fingerprint_environment):
            tasks = fingerprint_task.get_fingerprint_test_tasks(simulation_project=project, stored_only=True, ingredients_list=["tplx", "tilx", "~tNl", "sz"], build=False, concurrent=False,
                                                                config_filter="MultihopD2D", full_match=True)
        stdout = "Fingerprint mismatch! calculated: 1111-1111/tplx, 38a7-1d23/tilx, 79d7-72ec/~tNl, 2222-2222/sz expected\n"
        tasks.tasks[0].tasks[0].simulation_task.run = lambda **kwargs: SimulationTaskResult(subprocess_result=types.SimpleNamespace(returncode=0, stderr="", stdout=stdout))
        output = io.StringIO()
        with unittest.mock.patch.object(fingerprint_task, "get_fingerprint_test_tasks", lambda **kwargs: tasks):
            results = fingerprint_task.run_fingerprint_tests(simulation_project=project, build=False, output_stream=output)
        results = list(fingerprint_task.get_fingerprint_test_results(results))
        return results, output.getvalue().strip().splitlines()[-1], calls

    def test_a_fail_names_the_parts_that_differ(self):
        results, summary, calls = self.run_tests(OLD_ENVIRONMENT)
        self.assertEqual(len(calls), 1)
        self.assertEqual([(result.task.ingredients, result.result) for result in results], [("tplx", "FAIL"), ("tilx", "PASS"), ("~tNl", "PASS"), ("sz", "FAIL")])
        self.assertEqual(results[0].reason, "Fingerprint mismatch (recorded with omnetpp-6.4.0 and gcc-13.3.0, running with omnetpp-6.5.0 and clang-18.1.3)")
        self.assertIsNone(results[1].reason)
        self.assertEqual(summary, "2 of 2 FAILs were recorded in another environment: 2 with another omnetpp (omnetpp-6.4.0), 2 with another compiler (gcc-13.3.0)")

    def test_a_fail_in_the_recorded_environment(self):
        results, summary, calls = self.run_tests(NEW_ENVIRONMENT)
        self.assertEqual(results[0].reason, "Fingerprint mismatch")
        self.assertEqual(summary, "0 of 2 FAILs were recorded in another environment")

    def test_a_store_without_environments(self):
        # INET's store: the environment is not computed, and the output is as before
        results, summary, calls = self.run_tests(None)
        self.assertEqual(calls, [])
        self.assertEqual(results[0].reason, "Fingerprint mismatch")
        self.assertNotIn("environment", summary)

if __name__ == "__main__":
    unittest.main()
