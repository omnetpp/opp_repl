"""
This module reads and writes the files of fingerprint stores.

A fingerprint store is a list of entries in memory, one for each (run, sim-time limit, ingredients). Its files
can hold them in two layouts, each in JSON or YAML:

- unrolled: one item for each entry, with all its fields (INET's ``tests/fingerprint/store.json``)
- grouped: one record for each run and limit, which holds the fingerprints of all its ingredients, and leaves out
  the fields that have their default value

The module checks every file it reads: the types of the fields, and that no two entries have the same key.
"""

import copy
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

# the header of a file of the grouped layout, which tells the format of a file that holds no record
STORE_FORMAT = "opp-fingerprint-store"
STORE_FORMAT_VERSION = 1
HEADER_FIELDS = ["format", "version", "notes", "records", "trailing_notes"]
# the fields that a record of the grouped layout leaves out when they have this value, and that reading restores
RECORD_DEFAULTS = {"ini_file": "omnetpp.ini", "run_number": 0, "test_result": "PASS", "itervars": "$repetition==0"}
# the fields of a record, in their order, before the other fields, the fingerprints and the timestamps
RECORD_FIELDS = ["working_directory", "ini_file", "config", "run_number", "sim_time_limit", "test_result", "itervars"] + LIST_FIELDS
REQUIRED_RECORD_FIELDS = ["working_directory", "config", "sim_time_limit"]
# the fields of an entry that differ between the entries of one record
INGREDIENT_FIELDS = ["ingredients", "fingerprint", "timestamp"]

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

        syntax (string): ``json`` or ``yaml``; the default comes from the extension of the path.

        layout (string): ``unrolled`` or ``grouped``; the default of a new file is ``unrolled`` in JSON, as INET's
            store, and ``grouped`` in YAML.

        sorted (bool): True if the file was in the sort order of its layout: the writer sorts the entries of such a
            file, and keeps the order of the entries of another file.

        notes (list of strings): the comments of the file, before its first record.

        trailing_notes (list of strings): the comments after the last record of the file.
    """
    def __init__(self, path, syntax=None, layout=None, sorted=True, notes=None, trailing_notes=None):
        self.path = path
        self.syntax = syntax or get_store_file_syntax(path)
        self.layout = layout or ("unrolled" if self.syntax == "json" else "grouped")
        self.sorted = sorted
        self.notes = notes or []
        self.trailing_notes = trailing_notes or []

    def __repr__(self):
        return f"FingerprintStoreFile({self.path!r}, syntax={self.syntax!r}, layout={self.layout!r}, sorted={self.sorted!r})"

def get_store_file_syntax(path):
    """Returns the syntax of a store file from the extension of its name: ``json`` or ``yaml``."""
    name = os.path.basename(path)
    if name.endswith(".json"):
        return "json"
    if name.endswith(".yaml") or name.endswith(".yml"):
        return "yaml"
    raise FingerprintStoreError(f"{path}: unknown kind of fingerprint store file, the name must end with .json, .yaml or .yml")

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

def get_grouped_sort_key(entry):
    """
    Returns the sort key of an entry in the grouped layout: the key of the entry, with the limit before the
    ingredients, so that the entries of one run and limit are next to each other, and form one record.
    """
    return (entry["working_directory"], entry["ini_file"], entry["config"], get_run_number_sort_key(entry["run_number"]),
            get_sim_time_limit_sort_key(entry["sim_time_limit"]), entry["ingredients"])

def get_sort_key_function(layout):
    return get_unrolled_sort_key if layout == "unrolled" else get_grouped_sort_key

def is_sorted(entries, layout):
    """Returns True if the entries are in the sort order of the layout."""
    sort_key = get_sort_key_function(layout)
    keys = [sort_key(entry) for entry in entries]
    return all(key <= next_key for key, next_key in zip(keys, keys[1:]))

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

class _FlowList(list):
    """A list that the YAML writer writes in flow style, on one line: [--warmup-period=0s]."""
    pass

class _FlowDict(dict):
    """A mapping that the YAML writer writes in flow style, on one line: {tplx: 1792589940.0}."""
    pass

_yaml_classes = None

def _get_yaml_classes():
    """
    Returns the YAML module and the loader and dumper classes of the store files. PyYAML is a dependency of
    opp_repl, but it is imported at the first YAML file: an environment without it, such as a Nix shell that
    puts opp_repl on the PYTHONPATH, still reads and writes JSON stores.
    """
    global _yaml_classes
    if _yaml_classes is None:
        try:
            import yaml
        except ImportError as e:
            raise FingerprintStoreError("reading or writing a YAML fingerprint store needs the PyYAML package (pip install pyyaml)") from e
        class Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
            pass
        def construct_mapping(loader, node):
            # the safe loader keeps the last value of a duplicated key, which would hide the first one
            loader.flatten_mapping(node)
            mapping = dict()
            for key_node, value_node in node.value:
                key = loader.construct_object(key_node, deep=True)
                try:
                    duplicate = key in mapping
                except TypeError:
                    raise FingerprintStoreError(f"{loader.store_path}: line {key_node.start_mark.line + 1}: the key {key!r} of a mapping is not a string")
                if duplicate:
                    raise FingerprintStoreError(f"{loader.store_path}: line {key_node.start_mark.line + 1}: the key {key!r} is twice in one mapping")
                mapping[key] = loader.construct_object(value_node, deep=True)
            return mapping
        Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping)
        # the emitter of PyYAML, not of libyaml, which is not always there, and which can choose another quoting
        # style for a value: a file has the same bytes on every machine
        class Dumper(yaml.SafeDumper):
            pass
        Dumper.add_representer(_FlowList, lambda dumper, data: dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True))
        Dumper.add_representer(_FlowDict, lambda dumper, data: dumper.represent_mapping("tag:yaml.org,2002:map", data, flow_style=True))
        _yaml_classes = (yaml, Loader, Dumper)
    return _yaml_classes

def _load_yaml(text, path):
    yaml, Loader, _ = _get_yaml_classes()
    loader = Loader(text)
    loader.store_path = path
    try:
        return loader.get_single_data()
    except yaml.YAMLError as e:
        raise FingerprintStoreError(f"{path}: not a YAML file: {e}") from e
    finally:
        loader.dispose()

def _dump_yaml(data):
    yaml, _, Dumper = _get_yaml_classes()
    # no line is broken, so a long run filter or note stays on one line
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True, width=1 << 30)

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

def _check_notes(notes, path, name):
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        raise FingerprintStoreError(f"{path}: {name} must be a list of strings, not {notes!r}")
    return list(notes)

def _read_grouped_entries(records, store_file):
    path = store_file.path
    entries = []
    for index, record in enumerate(records):
        location = f"record {index + 1}"
        if not isinstance(record, dict):
            raise FingerprintStoreError(f"{path}: {location} is not a mapping")
        if "ingredients" in record or "fingerprint" in record:
            raise FingerprintStoreError(f"{path}: {location} mixes the two layouts: a record holds its fingerprints in fingerprints, not in ingredients and fingerprint")
        missing = [field for field in REQUIRED_RECORD_FIELDS + ["fingerprints"] if field not in record]
        if missing:
            raise FingerprintStoreError(f"{path}: {location} has no {', '.join(missing)}")
        fingerprints = record["fingerprints"]
        if not isinstance(fingerprints, dict) or not fingerprints:
            raise FingerprintStoreError(f"{path}: {location}: fingerprints must be a mapping from ingredients to fingerprints, not {fingerprints!r}")
        if "timestamp" in record and "timestamps" in record:
            raise FingerprintStoreError(f"{path}: {location} has both timestamp and timestamps")
        timestamps = record.get("timestamps", {})
        if not isinstance(timestamps, dict) or not set(timestamps) <= set(fingerprints):
            raise FingerprintStoreError(f"{path}: {location}: timestamps must be a mapping from some of the ingredients of the fingerprints to numbers, not {timestamps!r}")
        for ingredients, fingerprint in fingerprints.items():
            entry = FingerprintStoreEntry(file=store_file, location=location)
            for field in ENTRY_FIELDS:
                if field == "ingredients":
                    entry[field] = ingredients
                elif field == "fingerprint":
                    entry[field] = fingerprint
                elif field == "timestamp":
                    if "timestamp" in record:
                        entry[field] = record["timestamp"]
                    elif ingredients in timestamps:
                        entry[field] = timestamps[ingredients]
                elif field in record:
                    entry[field] = record[field]
                else:
                    entry[field] = RECORD_DEFAULTS[field]
            for field, value in record.items():
                if field not in ENTRY_FIELDS and field not in ["fingerprints", "timestamps"] and not (field in LIST_FIELDS and value == []):
                    # each entry has its own copy of a list, which an update may change
                    entry[field] = copy.deepcopy(value)
            check_entry_fields(entry, store_file.syntax)
            entries.append(entry)
    return entries

def _read_store_data(data, store_file):
    path = store_file.path
    if data is None:
        raise FingerprintStoreError(f"{path}: not a fingerprint store: the file is empty")
    if isinstance(data, dict):
        # the grouped layout with its header
        if data.get("format") != STORE_FORMAT:
            raise FingerprintStoreError(f"{path}: not a fingerprint store: a mapping without format: {STORE_FORMAT}")
        version = data.get("version")
        if type(version) is not int or version != STORE_FORMAT_VERSION:
            raise FingerprintStoreError(f"{path}: version {version!r} of the {STORE_FORMAT} format is unknown; this opp_repl reads version {STORE_FORMAT_VERSION}")
        unknown = [field for field in data if field not in HEADER_FIELDS]
        if unknown:
            raise FingerprintStoreError(f"{path}: unknown field {', '.join(map(str, unknown))} in the header; the header has {', '.join(HEADER_FIELDS)}")
        records = data.get("records")
        if not isinstance(records, list):
            raise FingerprintStoreError(f"{path}: records must be a list of records, not {records!r}")
        store_file.layout = "grouped"
        store_file.notes = _check_notes(data.get("notes", []), path, "notes")
        store_file.trailing_notes = _check_notes(data.get("trailing_notes", []), path, "trailing_notes")
        return _read_grouped_entries(records, store_file)
    if not isinstance(data, list):
        raise FingerprintStoreError(f"{path}: not a fingerprint store: the file holds no list of entries or records")
    # a list: records without the header, or entries; an empty list is an empty unrolled file, as INET's empty stores
    first_index_of_layout = dict()
    for index, item in enumerate(data):
        if isinstance(item, dict) and "fingerprints" in item:
            first_index_of_layout.setdefault("grouped", index)
        elif isinstance(item, dict) and "ingredients" in item and "fingerprint" in item:
            first_index_of_layout.setdefault("unrolled", index)
        else:
            raise FingerprintStoreError(f"{path}: item {index + 1} is not an entry of a fingerprint store: it has no fingerprints, and no ingredients and fingerprint")
    if len(first_index_of_layout) == 2:
        raise FingerprintStoreError(f"{path}: the file mixes the two layouts: item {first_index_of_layout['unrolled'] + 1} is an entry with ingredients and fingerprint, "
                                    f"item {first_index_of_layout['grouped'] + 1} is a record with fingerprints")
    if "grouped" in first_index_of_layout:
        store_file.layout = "grouped"
        return _read_grouped_entries(data, store_file)
    store_file.layout = "unrolled"
    return _read_unrolled_entries(data, store_file)

def parse_fingerprint_store(text, path, syntax=None):
    """
    Returns the :py:class:`FingerprintStoreFile` and the entries of the text of a store file. *path* names the file
    in the errors, and its extension gives the syntax, unless *syntax* is given. The content of the file gives its
    layout: a mapping with ``format: opp-fingerprint-store``, or records with ``fingerprints``, are the grouped
    layout; entries with ``ingredients`` and ``fingerprint`` are the unrolled layout.
    """
    store_file = FingerprintStoreFile(path, syntax=syntax)
    if store_file.syntax == "json":
        data = _load_json(text, path)
    else:
        data = _load_yaml(text, path)
    entries = _read_store_data(data, store_file)
    check_store_entries(entries)
    # a file in the sort order of its layout is written sorted, as INET's store (INET plan D2); another file keeps
    # its order, for example the rows of Simu5G's CSV files, which are grouped by area (decision D4)
    store_file.sorted = is_sorted(entries, store_file.layout)
    return store_file, entries

def _get_list_field_value(field, value):
    # the arguments and the tags are short, and written on one line; each note is on its own line
    return list(value) if field == "notes" else _FlowList(value)

def _get_unrolled_items(entries):
    items = []
    for entry in entries:
        # the ten fields in a fixed order, then the list fields, then the other fields in the order of the entry
        item = {field: entry[field] for field in ENTRY_FIELDS if field in entry}
        item.update((field, _get_list_field_value(field, entry[field])) for field in LIST_FIELDS if entry.get(field))
        item.update((field, value) for field, value in entry.items() if field not in item and field not in LIST_FIELDS)
        items.append(item)
    return items

def _is_identical(value, other_value):
    # 1, 1.0 and True are equal, but a record of entries with such values would give all of them the same value
    if type(value) is not type(other_value):
        return False
    if isinstance(value, dict):
        return value.keys() == other_value.keys() and all(_is_identical(value[key], other_value[key]) for key in value)
    if isinstance(value, list):
        return len(value) == len(other_value) and all(_is_identical(element, other_element) for element, other_element in zip(value, other_value))
    return value == other_value

def _get_record_fields(entry):
    # an empty list field is the same as an absent one
    return {field: value for field, value in entry.items() if field not in INGREDIENT_FIELDS and not (field in LIST_FIELDS and value == [])}

def get_grouped_records(entries):
    """
    Returns the records of the entries in the grouped layout: a list of (fields, entries) pairs. Consecutive entries
    that have the same fields, except their ingredients, fingerprint and timestamp, form one record. A record holds
    only consecutive entries, so that the records keep the order of the entries.
    """
    records = []
    for entry in entries:
        fields = _get_record_fields(entry)
        if records and _is_identical(records[-1][0], fields):
            records[-1][1].append(entry)
        else:
            records.append((fields, [entry]))
    return records

def _get_record_item(fields, entries):
    item = dict()
    for field in RECORD_FIELDS:
        if field in fields:
            value = fields[field]
            if field in RECORD_DEFAULTS and _is_identical(value, RECORD_DEFAULTS[field]):
                continue
            item[field] = _get_list_field_value(field, value) if field in LIST_FIELDS else value
    item.update((field, value) for field, value in fields.items() if field not in item and field not in RECORD_FIELDS)
    # one ingredient on each line, so that a changed fingerprint is a changed line
    item["fingerprints"] = {entry["ingredients"]: entry["fingerprint"] for entry in entries}
    timestamps = [(entry["ingredients"], entry["timestamp"]) for entry in entries if "timestamp" in entry]
    if timestamps:
        if len(timestamps) == len(entries) and all(_is_identical(timestamp, timestamps[0][1]) for _, timestamp in timestamps):
            item["timestamp"] = timestamps[0][1]
        else:
            item["timestamps"] = _FlowDict(timestamps)
    return item

def format_fingerprint_store(store_file, entries):
    """Returns the text of a store file that holds the entries, in the syntax and layout of *store_file*."""
    if store_file.sorted:
        # a total sort order and a fixed field order: the same entries always give the same file
        entries = sorted(entries, key=get_sort_key_function(store_file.layout))
    if store_file.layout == "unrolled":
        if store_file.notes or store_file.trailing_notes:
            raise FingerprintStoreError(f"{store_file.path}: the unrolled layout has no place for the notes of the file: {(store_file.notes + store_file.trailing_notes)[0]!r}")
        data = _get_unrolled_items(entries)
    else:
        data = {"format": STORE_FORMAT, "version": STORE_FORMAT_VERSION}
        if store_file.notes:
            data["notes"] = list(store_file.notes)
        data["records"] = [_get_record_item(fields, record_entries) for fields, record_entries in get_grouped_records(entries)]
        if store_file.trailing_notes:
            data["trailing_notes"] = list(store_file.trailing_notes)
    if store_file.syntax == "json":
        return json.dumps(data, indent=True)
    else:
        return _dump_yaml(data)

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
