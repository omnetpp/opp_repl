"""
This module reads and writes the files of fingerprint stores.

A fingerprint store is a list of entries in memory, one for each (run, sim-time limit, ingredients). Its files
can hold them in two layouts:

- unrolled: one item for each entry, with all its fields (INET's ``tests/fingerprint/store.json``)

The module checks every file it reads: the types of the fields, and that no two entries have the same key.
"""

import json
import os
import shlex

__sphinx_mock__ = True # ignore this module in documentation

class FingerprintStoreError(Exception):
    """A fingerprint store file that cannot be read, or entries that a file cannot hold."""
    pass

# the fields of an entry, in the order of the unrolled layout (INET's store.json, INET plan D2)
ENTRY_FIELDS = ["working_directory", "ini_file", "config", "run_number", "sim_time_limit", "test_result", "ingredients", "fingerprint", "timestamp", "itervars"]
# the fields that every entry has; a store that keeps no timestamps has none
REQUIRED_FIELDS = [field for field in ENTRY_FIELDS if field != "timestamp"]
# the optional fields that hold a list of strings, in their order after ENTRY_FIELDS: the extra opp_run arguments
# of the run, the labels of the run, and the comments of the entry; an absent field is the same as an empty list
LIST_FIELDS = ["append_args", "tags", "notes"]
TEST_RESULTS = ["PASS", "FAIL", "ERROR"]
STRING_FIELDS = ["working_directory", "ini_file", "config", "ingredients", "fingerprint", "itervars"]

class FingerprintStoreEntry(dict):
    """
    An entry of a fingerprint store: a dict of its fields. Two attributes, which are not fields and which no file
    holds, tell where the entry comes from: ``file`` is its :py:class:`FingerprintStoreFile`, and ``location`` names
    its place in the file, for example ``entry 12``. Both are None for an entry that no file has held yet.
    """
    def __init__(self, fields=(), file=None, location=None):
        super().__init__(fields)
        self.file = file
        self.location = location

class FingerprintStoreFile:
    """
    A file of a fingerprint store, with the properties that writing it back keeps.

    Parameters:
        path (string): the path of the file.

        syntax (string): ``json``.

        layout (string): ``unrolled``.

        sorted (bool): True if the file was in the sort order of its layout, as the writer writes it.
    """
    def __init__(self, path, syntax=None, layout=None, sorted=True):
        self.path = path
        self.syntax = syntax or get_store_file_syntax(path)
        self.layout = layout or "unrolled"
        self.sorted = sorted

    def __repr__(self):
        return f"FingerprintStoreFile({self.path!r}, syntax={self.syntax!r}, layout={self.layout!r}, sorted={self.sorted!r})"

def get_store_file_syntax(path):
    """Returns the syntax of a store file from the extension of its name: ``json``."""
    name = os.path.basename(path)
    if name.endswith(".json"):
        return "json"
    raise FingerprintStoreError(f"{path}: unknown kind of fingerprint store file, the name must end with .json")

def get_entry_key(entry):
    """Returns the key of a store entry: no two entries of a store have the same key."""
    return (entry["working_directory"], entry["ini_file"], entry["config"], entry["run_number"], entry["sim_time_limit"], entry["ingredients"])

def get_entry_description(entry):
    """Returns the key of a store entry as text, for example ``examples/x -f omnetpp.ini -c General -r 0 10s tplx``."""
    return f"{entry['working_directory']} -f {entry['ini_file']} -c {entry['config']} -r {shlex.quote(str(entry['run_number']))} {entry['sim_time_limit']} {entry['ingredients']}"

def get_entry_location(entry):
    """Returns where an entry comes from, for example ``tests/fingerprint/store.json: entry 12``."""
    file = getattr(entry, "file", None)
    location = getattr(entry, "location", None)
    if file is None or location is None:
        return "a new entry"
    return f"{file.path}: {location}"

def get_run_number_sort_key(run_number):
    # run_number is an int or an iteration-variable filter string, which must not meet in a comparison
    return (0, run_number, "") if isinstance(run_number, int) else (1, 0, str(run_number))

def get_sim_time_limit_sort_key(sim_time_limit):
    # sim_time_limit can be None, which must not meet a string in a comparison
    return (sim_time_limit is not None, sim_time_limit or "")

def get_unrolled_sort_key(entry):
    """Returns the sort key of an entry in the unrolled layout: the key of the entry, with the ingredients before the limit."""
    return (entry["working_directory"], entry["ini_file"], entry["config"], get_run_number_sort_key(entry["run_number"]),
            entry["ingredients"], get_sim_time_limit_sort_key(entry["sim_time_limit"]))

def _describe_value(value, syntax):
    text = repr(value)
    if syntax == "yaml" and not isinstance(value, str):
        # YAML 1.1 reads an unquoted No, 1.5 or 2001-01-01 as another type than a string
        text += " (quote it in a YAML file)"
    return text

def check_entry_fields(entry, syntax="json"):
    """Raises a :py:class:`FingerprintStoreError` that names the entry if a field of it has the wrong type."""
    def fail(message):
        try:
            description = " (" + get_entry_description(entry) + ")"
        except Exception:
            description = ""
        raise FingerprintStoreError(f"{get_entry_location(entry)}{description}: {message}")
    missing = [field for field in REQUIRED_FIELDS if field not in entry]
    if missing:
        fail("no " + ", ".join(missing))
    for field in STRING_FIELDS:
        if not isinstance(entry[field], str):
            fail(f"{field} must be a string, not {_describe_value(entry[field], syntax)}")
    run_number = entry["run_number"]
    if isinstance(run_number, bool) or not isinstance(run_number, (int, str)):
        fail(f"run_number must be an integer or an iteration-variable filter string, not {_describe_value(run_number, syntax)}")
    if entry["sim_time_limit"] is not None and not isinstance(entry["sim_time_limit"], str):
        fail(f"sim_time_limit must be a string such as 10s, not {_describe_value(entry['sim_time_limit'], syntax)}")
    if entry["test_result"] not in TEST_RESULTS:
        fail(f"test_result must be one of {', '.join(TEST_RESULTS)}, not {_describe_value(entry['test_result'], syntax)}")
    if "timestamp" in entry and (isinstance(entry["timestamp"], bool) or not isinstance(entry["timestamp"], (int, float))):
        fail(f"timestamp must be a number, not {_describe_value(entry['timestamp'], syntax)}")
    for field in LIST_FIELDS:
        if field in entry:
            value = entry[field]
            if not isinstance(value, list) or not all(isinstance(element, str) for element in value):
                fail(f"{field} must be a list of strings, not {_describe_value(value, syntax)}")

def check_store_entries(entries):
    """
    Raises a :py:class:`FingerprintStoreError` that names the entries if two entries have the same key: the store
    could then update neither of them, and an update would insert a third one.
    """
    entries_by_key = dict()
    for entry in entries:
        key = get_entry_key(entry)
        if key in entries_by_key:
            other_entry = entries_by_key[key]
            location, other_location = get_entry_location(entry), get_entry_location(other_entry)
            if getattr(entry, "file", None) is not None and getattr(entry, "file", None) is getattr(other_entry, "file", None):
                locations = f"{other_location} and {entry.location}"
            else:
                locations = f"{other_location} and {location}"
            raise FingerprintStoreError(f"{locations} are both the entry of {get_entry_description(entry)}: remove one of them")
        entries_by_key[key] = entry

def _make_mapping_without_duplicate_keys(pairs, path):
    mapping = dict()
    for key, value in pairs:
        if key in mapping:
            raise FingerprintStoreError(f"{path}: the key {key!r} is twice in one mapping")
        mapping[key] = value
    return mapping

def _load_json(text, path):
    try:
        # json.loads keeps the last value of a duplicated key, which would hide the first one
        return json.loads(text, object_pairs_hook=lambda pairs: _make_mapping_without_duplicate_keys(pairs, path))
    except json.JSONDecodeError as e:
        raise FingerprintStoreError(f"{path}: not a JSON file: {e}") from e

def _read_unrolled_entries(items, store_file):
    entries = []
    for index, item in enumerate(items):
        location = f"entry {index + 1}"
        if not isinstance(item, dict):
            raise FingerprintStoreError(f"{store_file.path}: {location} is not a mapping")
        # an empty list field is the same as an absent one, and the writer leaves it out
        entry = FingerprintStoreEntry({field: value for field, value in item.items() if not (field in LIST_FIELDS and value == [])}, store_file, location)
        check_entry_fields(entry, store_file.syntax)
        entries.append(entry)
    return entries

def _read_store_data(data, store_file):
    if not isinstance(data, list):
        raise FingerprintStoreError(f"{store_file.path}: not a fingerprint store: the file holds no list of entries")
    for index, item in enumerate(data):
        if isinstance(item, dict) and not ("ingredients" in item and "fingerprint" in item):
            raise FingerprintStoreError(f"{store_file.path}: entry {index + 1} is not an entry of a fingerprint store: it has no ingredients and fingerprint")
    store_file.layout = "unrolled"
    return _read_unrolled_entries(data, store_file)

def parse_fingerprint_store(text, path, syntax=None):
    """
    Returns the :py:class:`FingerprintStoreFile` and the entries of the text of a store file. *path* names the file
    in the errors, and its extension gives the syntax, unless *syntax* is given.
    """
    store_file = FingerprintStoreFile(path, syntax=syntax)
    data = _load_json(text, path)
    entries = _read_store_data(data, store_file)
    check_store_entries(entries)
    return store_file, entries

def _get_unrolled_items(entries):
    items = []
    for entry in entries:
        # the ten fields in a fixed order, then the list fields, then the other fields in the order of the entry
        item = {field: entry[field] for field in ENTRY_FIELDS if field in entry}
        item.update((field, entry[field]) for field in LIST_FIELDS if entry.get(field))
        item.update((field, value) for field, value in entry.items() if field not in item and field not in LIST_FIELDS)
        items.append(item)
    return items

def format_fingerprint_store(store_file, entries):
    """Returns the text of a store file that holds the entries, in the syntax and layout of *store_file*."""
    if store_file.sorted:
        # a total sort order and a fixed field order: the same entries always give the same file
        entries = sorted(entries, key=get_unrolled_sort_key)
    return json.dumps(_get_unrolled_items(entries), indent=True)

def read_fingerprint_store_file(path):
    """Returns the :py:class:`FingerprintStoreFile` and the entries of a store file."""
    with open(path, "r", encoding="utf-8") as file:
        text = file.read()
    return parse_fingerprint_store(text, path)

def write_fingerprint_store_file(store_file, entries):
    """Writes the entries into the file of *store_file*, in its syntax and layout."""
    text = format_fingerprint_store(store_file, entries)
    with open(store_file.path, "w", encoding="utf-8") as file:
        file.write(text)
