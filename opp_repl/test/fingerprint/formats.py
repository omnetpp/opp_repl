"""
This module reads and writes the files of fingerprint stores.

A fingerprint store is a list of entries in memory, one for each (run, sim-time limit, ingredients). Its files
can hold them in two layouts, each in JSON or YAML:

- unrolled: one item for each entry, with all its fields (INET's ``tests/fingerprint/store.json``)
- grouped: one record for each run and limit, which holds the fingerprints of all its ingredients, and leaves out
  the fields that have their default value

It also reads and writes the CSV files of the fingerprint tests of former runners (Simu5G's, and INET's before),
one row for each run and limit, for the conversion of such files; a store file is never a CSV file.

The module checks every file it reads: the types of the fields, and that no two entries have the same key. A writer
that cannot hold some information of the entries stops with an error that names the entries and the fields.
"""

import copy
import csv
import io
import json
import os
import re
import shlex

from opp_repl.test.fingerprint.environment import check_environment_string

__sphinx_mock__ = True # ignore this module in documentation

class FingerprintStoreError(Exception):
    """
    A fingerprint store file that cannot be read, or entries that a file cannot hold. For the latter, ``fields``
    names the fields that the file cannot hold, so that a converter can tell which fields to drop.
    """
    def __init__(self, message, fields=None):
        super().__init__(message)
        self.fields = list(fields or [])

# the fields of an entry, in the order of the unrolled layout (INET's store.json, INET plan D2)
ENTRY_FIELDS = ["working_directory", "ini_file", "config", "run_number", "sim_time_limit", "test_result", "ingredients", "fingerprint", "timestamp", "itervars"]
# the fields that every entry has; a store that keeps no timestamps has none
REQUIRED_FIELDS = [field for field in ENTRY_FIELDS if field != "timestamp"]
# the optional fields that hold a list of strings, in their order after ENTRY_FIELDS: the extra opp_run arguments
# of the run, the labels of the run, and the comments of the entry; an absent field is the same as an empty list
LIST_FIELDS = ["append_args", "tags", "notes"]
# the optional field that names the environment in which the fingerprint was recorded, such as
# omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39 (opp_repl.test.fingerprint.environment)
RECORDED_WITH_FIELD = "recorded_with"
# the fields that the store knows, in the order of the unrolled layout: the ten fields, the environment, the lists
UNROLLED_FIELDS = ENTRY_FIELDS + [RECORDED_WITH_FIELD] + LIST_FIELDS
TEST_RESULTS = ["PASS", "FAIL", "ERROR"]
STRING_FIELDS = ["working_directory", "ini_file", "config", "ingredients", "fingerprint", "itervars"]

# the header of a file of the grouped layout, which tells the format of a file that holds no record
STORE_FORMAT = "opp-fingerprint-store"
STORE_FORMAT_VERSION = 1
HEADER_FIELDS = ["format", "version", "notes", "records", "trailing_notes"]
# the fields that a record of the grouped layout leaves out when they have this value, and that reading restores
RECORD_DEFAULTS = {"ini_file": "omnetpp.ini", "run_number": 0, "test_result": "PASS", "itervars": "$repetition==0"}
# the fields of a record, in their order, before the other fields, the fingerprints, the timestamps and the environments
RECORD_FIELDS = ["working_directory", "ini_file", "config", "run_number", "sim_time_limit", "test_result", "itervars"] + LIST_FIELDS
REQUIRED_RECORD_FIELDS = ["working_directory", "config", "sim_time_limit"]
# the fields of an entry that differ between the entries of one record: a re-record that changes the value of one
# ingredient, such as tilx only, gives it another timestamp and another environment
INGREDIENT_FIELDS = ["ingredients", "fingerprint", "timestamp", RECORDED_WITH_FIELD]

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

        syntax (string): ``json``, ``yaml`` or ``csv``; the default comes from the extension of the path.

        layout (string): ``unrolled`` or ``grouped``; the default of a new file is ``unrolled`` in JSON, as INET's
            store, and ``grouped`` in YAML. A CSV file is grouped: it has one row for each run and limit.

        sorted (bool): True if the file was in the sort order of its layout: the writer sorts the entries of such a
            file, and keeps the order of the entries of another file.

        notes (list of strings): the comments of the file, before its first record.

        trailing_notes (list of strings): the comments after the last record of the file.

        timestamps (bool): True if the file keeps timestamps: an update sets the timestamp of an entry only in such a
            file. A file that is read keeps them if any of its entries has one; the default of an empty file is True
            in the unrolled layout, whose entries had them always, and False in the grouped layout.

        recorded_with (bool): True if the file keeps the environment in which each fingerprint was recorded: an
            update writes it into such a file, as into the files of a project that turns it on. A file that is read
            keeps it if any of its entries has one.
    """
    def __init__(self, path, syntax=None, layout=None, sorted=True, notes=None, trailing_notes=None, timestamps=None, recorded_with=False):
        self.path = path
        self.syntax = syntax or get_store_file_syntax(path)
        self.layout = "grouped" if self.syntax == "csv" else layout or ("unrolled" if self.syntax == "json" else "grouped")
        self.sorted = sorted
        self.notes = notes or []
        self.trailing_notes = trailing_notes or []
        self.timestamps = self.layout == "unrolled" if timestamps is None else timestamps
        self.recorded_with = recorded_with

    def __repr__(self):
        return f"FingerprintStoreFile({self.path!r}, syntax={self.syntax!r}, layout={self.layout!r}, sorted={self.sorted!r}, timestamps={self.timestamps!r}, recorded_with={self.recorded_with!r})"

def get_store_file_syntax(path, explicit=False):
    """
    Returns the syntax of a store file from the extension of its name: ``json``, ``yaml`` or ``csv``. With
    *explicit*, a file named by the user, a name such as ``with-veins.csv.off`` is also a CSV file.
    """
    name = os.path.basename(path)
    if name.endswith(".json"):
        return "json"
    if name.endswith(".yaml") or name.endswith(".yml"):
        return "yaml"
    if name.endswith(".csv") or (explicit and ".csv." in name):
        return "csv"
    raise FingerprintStoreError(f"{path}: unknown kind of fingerprint store file, the name must end with .json, .yaml, .yml or .csv")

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
    if RECORDED_WITH_FIELD in entry and not isinstance(entry[RECORDED_WITH_FIELD], str):
        fail(f"{RECORDED_WITH_FIELD} must be a string such as 'omnetpp-6.5.0; debug; clang-18.1.3; linux-x86_64-glibc2.39', not {_describe_value(entry[RECORDED_WITH_FIELD], syntax)}")
    for field in LIST_FIELDS:
        if field in entry:
            value = entry[field]
            if not isinstance(value, list) or not all(isinstance(element, str) for element in value):
                fail(f"{field} must be a list of strings, not {_describe_value(value, syntax)}")

def _get_locations(entry, other_entry):
    # the file is named once if both entries are in it
    if getattr(entry, "file", None) is not None and getattr(entry, "file", None) is getattr(other_entry, "file", None) and getattr(entry, "location", None) is not None:
        return f"{get_entry_location(other_entry)} and {entry.location}"
    return f"{get_entry_location(other_entry)} and {get_entry_location(entry)}"

def check_store_entries(entries):
    """
    Raises a :py:class:`FingerprintStoreError` that names the entries if two entries have the same key: the store
    could then update neither of them, and an update would insert a third one. Also if two entries of one run and
    limit have different ``append_args``: they run in one simulation.
    """
    entries_by_key = dict()
    entries_by_record_key = dict()
    for entry in entries:
        key = get_entry_key(entry)
        if key in entries_by_key:
            raise FingerprintStoreError(f"{_get_locations(entry, entries_by_key[key])} are both the entry of {get_entry_description(entry)}: remove one of them")
        entries_by_key[key] = entry
        other_entry = entries_by_record_key.setdefault(key[:5], entry)
        if entry.get("append_args", []) != other_entry.get("append_args", []):
            raise FingerprintStoreError(f"{_get_locations(entry, other_entry)} have different append_args, {other_entry.get('append_args', [])!r} and {entry.get('append_args', [])!r}, "
                                        f"for the run {get_entry_description(entry).rsplit(' ', 1)[0]}: the ingredients of a run and limit run in one simulation")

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
        # one string for all ingredients, or a mapping from some of them to their strings
        recorded_with = record.get(RECORDED_WITH_FIELD, {})
        if isinstance(recorded_with, dict):
            if not set(recorded_with) <= set(fingerprints):
                raise FingerprintStoreError(f"{path}: {location}: the ingredients {', '.join(map(str, set(recorded_with) - set(fingerprints)))} of {RECORDED_WITH_FIELD} have no fingerprint")
        elif not isinstance(recorded_with, str):
            raise FingerprintStoreError(f"{path}: {location}: {RECORDED_WITH_FIELD} must be a string, or a mapping from some of the ingredients of the fingerprints to strings, "
                                        f"not {_describe_value(recorded_with, store_file.syntax)}")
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
            if isinstance(recorded_with, str):
                entry[RECORDED_WITH_FIELD] = recorded_with
            elif ingredients in recorded_with:
                entry[RECORDED_WITH_FIELD] = recorded_with[ingredients]
            for field, value in record.items():
                if field not in ENTRY_FIELDS and field not in ["fingerprints", "timestamps", RECORDED_WITH_FIELD] and not (field in LIST_FIELDS and value == []):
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

# the columns of a CSV file, as the header line of Simu5G's CSV files names them
CSV_COLUMNS = ["workingdir", "args", "simtimelimit", "fingerprint", "expected result", "tags"]
# the comment line that names the columns: the CSV writer writes its own
_CSV_HEADER_PATTERN = re.compile(r"(workingdir|working directory)\s*,", re.IGNORECASE)
# the run of an args column that is a number; another run is an iteration-variable filter
_RUN_NUMBER_PATTERN = re.compile(r"-?[0-9]+")
_CSV_RUN_OPTIONS = {"-f": "ini_file", "-c": "config", "-r": "run_number"}
# the opp_run arguments that the store holds in a field of its own
_CSV_FIELD_OPTIONS = ["--sim-time-limit", "--fingerprint"]

def _parse_csv_args(args, fail):
    try:
        tokens = shlex.split(args)
    except ValueError as e:
        fail(f"the args column {args!r} does not parse: {e}")
    if tokens and not tokens[0].startswith("-"):
        fail(f"the args column starts with a program name, {tokens[0]!r}: the store runs the simulations of its project")
    fields = dict()
    append_args = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _CSV_RUN_OPTIONS:
            field = _CSV_RUN_OPTIONS[token]
            if field in fields:
                fail(f"the args column has a second {token}")
            if index + 1 == len(tokens):
                fail(f"the args column has {token} without a value")
            fields[field] = tokens[index + 1]
            index += 2
        else:
            if any(token == option or token.startswith(option + "=") for option in _CSV_FIELD_OPTIONS):
                fail(f"the args column has {token}, which the store holds in a field of its own")
            # the other arguments in their order, for example --warmup-period=0s
            append_args.append(token)
            index += 1
    run = fields.get("run_number", "0")
    # -r may also be an iteration-variable filter, such as "$distance=100  && $repetition=0", which stays as it is
    run_number = int(run) if _RUN_NUMBER_PATTERN.fullmatch(run) else run
    return fields.get("ini_file", "omnetpp.ini"), fields.get("config", "General"), run_number, append_args

def _read_csv_entries(text, store_file, get_ini_sim_time_limit=None):
    path = store_file.path
    entries = []
    notes = []
    has_header = False
    has_row = False
    for line_number, line in enumerate(text.splitlines(), 1):
        location = f"line {line_number}"
        def fail(message):
            raise FingerprintStoreError(f"{path}: {location}: {message}")
        # a comment goes from the first # to the end of the line, as in the runners that read these files
        content, hash_sign, comment = line.partition("#")
        comment = comment.strip()
        if not content.strip():
            if not hash_sign:
                continue
            if _CSV_HEADER_PATTERN.match(comment):
                # the comments above the header line are the comments of the file, as the writer writes them
                if not has_header and not has_row:
                    store_file.notes = notes
                    notes = []
                has_header = True
            else:
                notes.append(comment)
            continue
        if not has_row and not has_header:
            # without a header line, the comments before the first row are the comments of the file
            store_file.notes = notes
            notes = []
        has_row = True
        # a comment at the end of the row is a comment of the row, after those of the lines above it
        row_notes = notes + ([comment] if hash_sign else [])
        notes = []
        columns = [column.strip() for column in next(csv.reader([content], delimiter=",", quotechar='"', skipinitialspace=True))]
        if len(columns) != len(CSV_COLUMNS):
            fail(f"a row has {len(CSV_COLUMNS)} columns ({', '.join(CSV_COLUMNS)}), not {len(columns)}")
        working_directory, args, sim_time_limit, fingerprints, test_result, tags = columns
        # the runners take /x/ as relative to the root of the project, and x/ as relative to their own folder, which
        # the file does not name
        if not working_directory.startswith("/"):
            fail(f"the working directory {working_directory!r} is relative to the folder of the runner, which the file does not name; write it as /x/, relative to the root of the project")
        working_directory = working_directory.strip("/") or "."
        ini_file, config, run_number, append_args = _parse_csv_args(args, fail)
        if test_result not in TEST_RESULTS:
            fail(f"the expected result must be one of {', '.join(TEST_RESULTS)}, not {test_result!r}")
        if not sim_time_limit:
            # an empty limit is the limit of the config in its ini file, which the store names: the runner cannot run
            # an entry without one (INET plan)
            if get_ini_sim_time_limit is None:
                fail("the row has no sim-time limit, and there is no simulation project to take it from the ini file")
            sim_time_limit = get_ini_sim_time_limit(working_directory, ini_file, config)
            if sim_time_limit is None:
                fail(f"neither the row nor the ini file has a sim-time limit for {working_directory} -f {ini_file} -c {config}")
        if not fingerprints:
            fail("the row has no fingerprint")
        for fingerprint_text in fingerprints.split(";"):
            fingerprint, slash, ingredients = fingerprint_text.strip().partition("/")
            if not slash or not fingerprint or not ingredients:
                fail(f"a fingerprint is a value and its ingredients, such as 9f17-605d/tplx, not {fingerprint_text.strip()!r}")
            entry = FingerprintStoreEntry({"working_directory": working_directory, "ini_file": ini_file, "config": config, "run_number": run_number,
                                           "sim_time_limit": sim_time_limit, "test_result": test_result, "ingredients": ingredients, "fingerprint": fingerprint,
                                           "itervars": RECORD_DEFAULTS["itervars"]}, store_file, location)
            for field, value in [("append_args", append_args), ("tags", tags.split()), ("notes", row_notes)]:
                if value:
                    entry[field] = list(value)
            check_entry_fields(entry, store_file.syntax)
            entries.append(entry)
    if has_row:
        store_file.trailing_notes = notes
    else:
        store_file.notes += notes
    return entries

def _get_csv_column(value):
    # the quoting of the csv module, with " as the quote character, as Simu5G's runner reads it
    return '"' + value.replace('"', '""') + '"' if "," in value or '"' in value else value

def _check_csv_entries(store_file, entries):
    problems = dict() # (field, problem) -> entries
    def check(condition, field, problem):
        if not condition:
            problems.setdefault((field, problem), []).append(entry)
    def is_plain(value):
        # the CSV reader strips the columns and the comments, and cuts a line at its first #
        return "#" not in value and "\n" not in value and "\r" not in value and value == value.strip()
    for entry in entries:
        check("timestamp" not in entry, "timestamp", "a CSV file has no timestamps")
        check(entry["itervars"] == RECORD_DEFAULTS["itervars"], "itervars", f"a CSV file has no itervars, and reading it gives {RECORD_DEFAULTS['itervars']}")
        check(entry["sim_time_limit"] is not None, "sim_time_limit", "an empty limit of a CSV file is the limit of the ini file")
        check(not isinstance(entry["run_number"], str) or not _RUN_NUMBER_PATTERN.fullmatch(entry["run_number"]), "run_number", "a CSV file gives an integer run number for it")
        for field in entry:
            check(field in ENTRY_FIELDS or field in LIST_FIELDS, field, "a CSV file has no column for it")
        working_directory = entry["working_directory"]
        check(is_plain(working_directory) and working_directory and working_directory == working_directory.strip("/"), "working_directory", "a CSV file spells it /x/, and the reader strips the slashes")
        for field in ["ini_file", "config", "sim_time_limit", "ingredients", "fingerprint"] + (["run_number"] if isinstance(entry["run_number"], str) else []):
            check(entry[field] is None or is_plain(entry[field]), field, "the reader of a CSV file strips the spaces at its ends, and cuts a line at its first #")
        check("/" not in entry["fingerprint"] and ";" not in entry["fingerprint"] and ";" not in entry["ingredients"], "fingerprint", "a CSV file separates the fingerprints with ; and a value from its ingredients with /")
        check(all(is_plain(arg) and arg for arg in entry.get("append_args", [])), "append_args", "the reader of a CSV file cuts a line at its first #")
        check(all(tag and is_plain(tag) and "," not in tag and len(tag.split()) == 1 for tag in entry.get("tags", [])), "tags", "the tags of a CSV row are separated by spaces, and have no comma")
        check(all("\n" not in note and "\r" not in note and note == note.strip() and not _CSV_HEADER_PATTERN.match(note) for note in entry.get("notes", [])), "notes",
              "a note of a CSV file is a comment line, without the spaces at its ends, which does not name the columns")
    for name, notes in [("notes", store_file.notes), ("trailing_notes", store_file.trailing_notes)]:
        for note in notes:
            if "\n" in note or "\r" in note or note != note.strip() or _CSV_HEADER_PATTERN.match(note):
                problems.setdefault((name, "a note of a CSV file is a comment line, without the spaces at its ends, which does not name the columns"), [])
    if problems:
        messages = []
        for (field, problem), problem_entries in problems.items():
            if problem_entries:
                described = ", ".join(get_entry_description(entry) for entry in problem_entries[:3]) + (f" and {len(problem_entries) - 3} more" if len(problem_entries) > 3 else "")
                messages.append(f"the {field} of {len(problem_entries)} entries ({described}): {problem}")
            else:
                messages.append(f"the {field} of the file: {problem}")
        raise FingerprintStoreError(f"{store_file.path}: the CSV file cannot hold " + "; ".join(messages), fields=[field for field, _ in problems])

def _format_csv(store_file, entries):
    _check_csv_entries(store_file, entries)
    rows = []
    for fields, record_entries in get_grouped_records(entries):
        args = shlex.join(["-f", fields["ini_file"], "-c", fields["config"], "-r", str(fields["run_number"])] + fields.get("append_args", []))
        fingerprints = ";".join(entry["fingerprint"] + "/" + entry["ingredients"] for entry in record_entries)
        # the working directory spelled as in Simu5G's files, where the runner takes /x/ as relative to the root
        columns = ["/" + fields["working_directory"] + "/", args, fields["sim_time_limit"], fingerprints, fields["test_result"], " ".join(fields.get("tags", []))]
        rows.append((fields.get("notes", []), [_get_csv_column(column) for column in columns]))
    header = ["# " + CSV_COLUMNS[0]] + CSV_COLUMNS[1:]
    widths = [max(len(columns[index]) for columns in [header] + [columns for _, columns in rows]) for index in range(len(CSV_COLUMNS))]
    def format_row(columns):
        # the columns aligned, as in Simu5G's files
        return ("".join((column + ",").ljust(width + 2) for column, width in zip(columns[:-1], widths)) + columns[-1]).rstrip()
    def format_note(note):
        return "# " + note if note else "#"
    lines = [format_note(note) for note in store_file.notes] + [format_row(header)]
    for notes, columns in rows:
        lines += [format_note(note) for note in notes]
        lines.append(format_row(columns))
    lines += [format_note(note) for note in store_file.trailing_notes]
    return "\n".join(lines) + "\n"

def parse_fingerprint_store(text, path, syntax=None, get_ini_sim_time_limit=None):
    """
    Returns the :py:class:`FingerprintStoreFile` and the entries of the text of a store file. *path* names the file
    in the errors, and its extension gives the syntax, unless *syntax* is given. The content of the file gives its
    layout: a mapping with ``format: opp-fingerprint-store``, or records with ``fingerprints``, are the grouped
    layout; entries with ``ingredients`` and ``fingerprint`` are the unrolled layout. A CSV file is grouped, and
    *get_ini_sim_time_limit(working_directory, ini_file, config)* gives the limit of a row without one.
    """
    store_file = FingerprintStoreFile(path, syntax=syntax)
    if store_file.syntax == "csv":
        store_file.layout = "grouped"
        entries = _read_csv_entries(text, store_file, get_ini_sim_time_limit)
    else:
        data = _load_json(text, path) if store_file.syntax == "json" else _load_yaml(text, path)
        entries = _read_store_data(data, store_file)
    check_store_entries(entries)
    # a file in the sort order of its layout is written sorted, as INET's store (INET plan D2); another file keeps
    # its order, for example the rows of Simu5G's CSV files, which are grouped by area (decision D4)
    store_file.sorted = is_sorted(entries, store_file.layout)
    # a file keeps timestamps if it had any (INET's store), and an update adds none to a file without them, such as
    # one converted from a CSV file (decision D5)
    if entries:
        store_file.timestamps = any("timestamp" in entry for entry in entries)
    # likewise, a file keeps the environments if it had any, whatever the switch of its project
    store_file.recorded_with = any(RECORDED_WITH_FIELD in entry for entry in entries)
    return store_file, entries

def _get_list_field_value(field, value):
    # the arguments and the tags are short, and written on one line; each note is on its own line
    return list(value) if field == "notes" else _FlowList(value)

def _get_unrolled_items(entries):
    items = []
    for entry in entries:
        # the ten fields and the environment in a fixed order, then the list fields, then the other fields in the order
        # of the entry: a file without environments, such as INET's store, keeps its bytes
        item = {field: entry[field] for field in ENTRY_FIELDS + [RECORDED_WITH_FIELD] if field in entry}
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
    recorded_with = [(entry["ingredients"], entry[RECORDED_WITH_FIELD]) for entry in entries if RECORDED_WITH_FIELD in entry]
    if recorded_with:
        if len(recorded_with) == len(entries) and all(value == recorded_with[0][1] for _, value in recorded_with):
            item[RECORDED_WITH_FIELD] = recorded_with[0][1]
        else:
            # one ingredient on each line, as the fingerprints: the strings are long
            item[RECORDED_WITH_FIELD] = dict(recorded_with)
    return item

def format_fingerprint_store(store_file, entries):
    """Returns the text of a store file that holds the entries, in the syntax and layout of *store_file*."""
    if store_file.sorted:
        # a total sort order and a fixed field order: the same entries always give the same file
        entries = sorted(entries, key=get_sort_key_function(store_file.layout))
    if store_file.syntax == "csv":
        return _format_csv(store_file, entries)
    if store_file.layout == "unrolled":
        if store_file.notes or store_file.trailing_notes:
            raise FingerprintStoreError(f"{store_file.path}: the unrolled layout has no place for the notes of the file: {(store_file.notes + store_file.trailing_notes)[0]!r}", fields=["notes"])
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

def read_fingerprint_store_file(path, syntax=None, get_ini_sim_time_limit=None):
    """Returns the :py:class:`FingerprintStoreFile` and the entries of a store file."""
    with open(path, "r", encoding="utf-8") as file:
        text = file.read()
    return parse_fingerprint_store(text, path, syntax=syntax, get_ini_sim_time_limit=get_ini_sim_time_limit)

def write_fingerprint_store_file(store_file, entries):
    """Writes the entries into the file of *store_file*, in its syntax and layout."""
    text = format_fingerprint_store(store_file, entries)
    with open(store_file.path, "w", encoding="utf-8") as file:
        file.write(text)

def read_fingerprint_store(path, syntax=None, get_ini_sim_time_limit=None):
    """
    Returns the entries of a fingerprint store file of any syntax and layout, or of a CSV file of a former runner, as
    a list of dicts with the fields of the unrolled layout (INET's ``store.json``): one entry for each run, limit and
    ingredients. The syntax comes from the extension of the path, where a name such as ``with-veins.csv.off`` is a CSV
    file, unless *syntax* is given. It is meant for scripts that read a store, which then work with every layout.
    """
    return read_fingerprint_store_file(path, syntax=syntax or get_store_file_syntax(path, explicit=True), get_ini_sim_time_limit=get_ini_sim_time_limit)[1]

def _describe_entries(entries):
    return ", ".join(get_entry_description(entry) for entry in entries[:3]) + (f" and {len(entries) - 3} more" if len(entries) > 3 else "")

def _get_drop_hint(fields):
    # the notes of the file and its trailing notes are dropped with the notes of the entries
    droppable = [field for field in dict.fromkeys("notes" if field == "trailing_notes" else field for field in fields) if field not in REQUIRED_FIELDS]
    return f"; drop the field{'s' if len(droppable) > 1 else ''} {' and '.join(droppable)} to convert without {'it' if len(droppable) == 1 else 'them'}" if droppable else ""

def _get_comparable_fields(entry):
    # an empty list field is the same as an absent one
    return {field: value for field, value in entry.items() if not (field in LIST_FIELDS and value == [])}

def _check_round_trip(store_file, entries, text):
    """
    Raises a :py:class:`FingerprintStoreError` that names the entries and the fields if the text of a store file
    reads back as other entries: the check that no writer loses information, for example a value of an unknown field
    that a JSON file cannot hold.
    """
    try:
        read_file, read_entries = parse_fingerprint_store(text, store_file.path, syntax=store_file.syntax)
    except FingerprintStoreError as e:
        raise FingerprintStoreError(f"{store_file.path}: the converted file cannot be read back: {e}") from e
    if store_file.sorted:
        entries = sorted(entries, key=get_sort_key_function(store_file.layout))
    if len(read_entries) != len(entries):
        raise FingerprintStoreError(f"{store_file.path}: the converted file reads back as {len(read_entries)} entries instead of {len(entries)}")
    differences = dict() # field -> entries
    for entry, read_entry in zip(entries, read_entries):
        fields, read_fields = _get_comparable_fields(entry), _get_comparable_fields(read_entry)
        for field in dict.fromkeys(list(fields) + list(read_fields)):
            if field not in fields or field not in read_fields or not _is_identical(fields[field], read_fields[field]):
                differences.setdefault(field, []).append(entry)
    for name in ["notes", "trailing_notes"]:
        if getattr(read_file, name) != getattr(store_file, name):
            differences.setdefault(name, [])
    if differences:
        messages = [f"the {field} of {len(field_entries)} entries ({_describe_entries(field_entries)})" if field_entries else f"the {field} of the file"
                    for field, field_entries in differences.items()]
        raise FingerprintStoreError(f"{store_file.path}: a {store_file.syntax.upper()} file of the {store_file.layout} layout would not hold " + "; ".join(messages) +
                                    ": they read back with other values" + _get_drop_hint(differences), fields=list(differences))

def convert_fingerprint_store(input_paths, output_path, layout=None, drop=[], merge=False, recorded_with=None, get_ini_sim_time_limit=None):
    """
    Converts fingerprint store files into a store file of another syntax or layout, and returns its
    :py:class:`FingerprintStoreFile` and its entries. No information is lost: if the output cannot hold a field of an
    entry, it raises a :py:class:`FingerprintStoreError` that names the entries and the fields, and writes nothing.
    The output is read back and compared before it is written.

    Parameters:
        input_paths (string or list of strings): the input files, JSON, YAML or CSV; a name such as
            ``with-veins.csv.off`` is a CSV file.

        output_path (string): the output file; its extension gives its syntax.

        layout (string): ``unrolled`` or ``grouped``; the default is the layout of the inputs. A CSV file is grouped.

        drop (list of strings): the fields to leave out of the output, such as ``timestamp``; ``notes`` also leaves
            out the notes of the files. A field that every entry has cannot be dropped.

        merge (bool): several inputs go into one output only with *merge*: their entries follow each other, and two
            entries with the same key stop the conversion.

        recorded_with (string): the environment string to stamp on every entry that has none (see
            :py:mod:`opp_repl.test.fingerprint.environment`), for example
            ``omnetpp-6.4.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39``. It states that the values pass
            in that environment: a run of the converted store there confirms it. An entry that has one keeps it.

        get_ini_sim_time_limit (function): gives the limit of a CSV row without one, from
            ``get_ini_sim_time_limit(working_directory, ini_file, config)``.
    """
    if isinstance(input_paths, str):
        input_paths = [input_paths]
    if not input_paths:
        raise FingerprintStoreError("no input file to convert")
    if len(input_paths) > 1 and not merge:
        raise FingerprintStoreError(f"{len(input_paths)} input files go into one output file only when merged: {', '.join(input_paths)}")
    required = [field for field in drop if field in REQUIRED_FIELDS]
    if required:
        raise FingerprintStoreError(f"{', '.join(required)} cannot be dropped: every entry has it")
    syntax = get_store_file_syntax(output_path, explicit=True)
    if syntax == "csv" and layout == "unrolled":
        raise FingerprintStoreError(f"{output_path}: a CSV file has the grouped layout, one row for each run and limit")
    if recorded_with is not None:
        if syntax == "csv":
            raise FingerprintStoreError(f"{output_path}: a CSV file has no column for {RECORDED_WITH_FIELD}: convert into a JSON or YAML file to stamp the environment")
        if RECORDED_WITH_FIELD in drop:
            raise FingerprintStoreError(f"{RECORDED_WITH_FIELD} cannot be both dropped and stamped")
        # a string such as "current", which the command resolves, is not an environment
        try:
            check_environment_string(recorded_with)
        except ValueError as e:
            raise FingerprintStoreError(f"the environment to stamp: {e}") from e
    input_files = []
    entries = []
    for input_path in input_paths:
        input_file, input_entries = read_fingerprint_store_file(input_path, syntax=get_store_file_syntax(input_path, explicit=True), get_ini_sim_time_limit=get_ini_sim_time_limit)
        input_files.append(input_file)
        entries += input_entries
    if merge:
        check_store_entries(entries)
    unknown = [field for field in drop if field not in UNROLLED_FIELDS and not any(field in entry for entry in entries)]
    if unknown:
        raise FingerprintStoreError(f"no entry of {', '.join(input_paths)} has the field {', '.join(unknown)} to drop")
    if layout is None:
        layouts = list(dict.fromkeys(input_file.layout for input_file in input_files))
        if syntax == "csv":
            layout = "grouped"
        elif len(layouts) == 1:
            layout = layouts[0]
        else:
            raise FingerprintStoreError(f"the input files have different layouts, {' and '.join(layouts)}: give the layout of the output")
    entries = [FingerprintStoreEntry({field: value for field, value in entry.items() if field not in drop}, entry.file, entry.location) for entry in entries]
    if recorded_with is not None:
        # every entry gets one now, and no partial mapping appears later, when only some ingredients of a run move
        for entry in entries:
            entry.setdefault(RECORDED_WITH_FIELD, recorded_with)
    notes = [] if "notes" in drop else [note for input_file in input_files for note in input_file.notes]
    trailing_notes = [] if "notes" in drop else [note for input_file in input_files for note in input_file.trailing_notes]
    # the output is in the sort order of its layout if every input was sorted, as INET's store, and keeps the order of
    # the entries otherwise, as the rows of Simu5G's CSV files (decision D4)
    output_file = FingerprintStoreFile(output_path, syntax=syntax, layout=layout, sorted=all(input_file.sorted for input_file in input_files),
                                       notes=notes, trailing_notes=trailing_notes, timestamps=any("timestamp" in entry for entry in entries) if entries else None,
                                       recorded_with=any(RECORDED_WITH_FIELD in entry for entry in entries))
    try:
        text = format_fingerprint_store(output_file, entries)
    except FingerprintStoreError as e:
        raise FingerprintStoreError(str(e) + _get_drop_hint(e.fields), fields=e.fields) from e
    except (TypeError, ValueError) as e:
        # a YAML file can hold values that a JSON file cannot, such as a date
        problems = dict()
        for entry in entries:
            for field, value in entry.items():
                try:
                    json.dumps(value)
                except (TypeError, ValueError):
                    problems.setdefault(field, []).append(entry)
        messages = [f"the {field} of {len(field_entries)} entries ({_describe_entries(field_entries)})" for field, field_entries in problems.items()]
        raise FingerprintStoreError(f"{output_path}: a JSON file cannot hold " + ("; ".join(messages) or "a value of the entries") + f": {e}" + _get_drop_hint(problems), fields=list(problems)) from e
    _check_round_trip(output_file, entries, text)
    with open(output_path, "w", encoding="utf-8") as file:
        file.write(text)
    return output_file, entries
