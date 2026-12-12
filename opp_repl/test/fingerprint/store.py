import copy
import logging
import os
import time

from opp_repl.common import *
from opp_repl.simulation.project import *
from opp_repl.test.fingerprint.formats import *

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

_correct_fingerprint_stores = dict()

def get_recorded_with_switch(simulation_project):
    """
    Returns the switch ``test_parameters["fingerprint"]["recorded_with"]`` of a project: True if an update writes
    the environment of each new value into the store files of the project, also into those that have none yet.
    """
    return simulation_project is not None and simulation_project.test_parameters.get("fingerprint", {}).get("recorded_with", False)

class FingerprintStore:
    """
    The correct fingerprints of a simulation project: a list of entries, one for each (run, sim-time limit,
    ingredients), read from one or more store files and written back into them (see
    :py:mod:`opp_repl.test.fingerprint.formats`).

    Each entry remembers its file. Writing writes each file back in the syntax, the layout and the order it was read
    in: a file that was sorted is sorted again, another file keeps its order. A new entry goes into the file of its
    run, else into the first file.

    An update writes the environment of a new value (the field ``recorded_with``) into the files that keep them: all
    files if the project turns it on (:py:func:`get_recorded_with_switch`), else the files that already hold one.
    """
    def __init__(self, simulation_project, file_names):
        self.simulation_project = simulation_project
        # one path, or a list of paths: Simu5G's simulations.csv and simulations_d2d.csv, whose rows need the optional
        # D2D feature, are two files of one store
        self.file_names = [file_names] if isinstance(file_names, str) else list(file_names)
        if not self.file_names:
            raise FingerprintStoreError("a fingerprint store needs at least one file")
        for file_name in self.file_names:
            if get_store_file_syntax(file_name) == "csv":
                # CSV is an exchange format: the store keeps no timestamps and no other field in it
                raise FingerprintStoreError(f"{file_name}: a CSV file is not a fingerprint store; convert it into a JSON or YAML store with opp_convert_fingerprint_store")
        self.store_files = None
        self.entries = None

    def read(self):
        store_files = []
        entries = []
        for file_name in self.file_names:
            if os.path.exists(file_name):
                _logger.info(f"Reading fingerprints from {file_name}")
                store_file, file_entries = read_fingerprint_store_file(file_name)
                store_files.append(store_file)
                entries += file_entries
            else:
                store_files.append(FingerprintStoreFile(file_name))
        # the files of one store hold no two entries of one key, and give one run and limit the same arguments
        check_store_entries(entries)
        self.store_files = store_files
        self.entries = entries

    def get_entry_file(self, entry):
        """Returns the file of an entry: its own, or the first file for an entry that is not in a file of the store."""
        file = getattr(entry, "file", None)
        return file if any(file is store_file for store_file in self.store_files) else self.store_files[0]

    def write(self):
        entries = self.get_entries()
        # the checks of the reader: a file that they would refuse is not written
        for entry in entries:
            check_entry_fields(entry, self.get_entry_file(entry).syntax)
        # find_entry() finds no entry of a key that two entries have, so such a file would break the next update
        check_store_entries(entries)
        for store_file in self.store_files:
            self.write_file(store_file)

    def write_file(self, store_file):
        file_entries = [entry for entry in self.get_entries() if self.get_entry_file(entry) is store_file]
        _logger.info(f"Writing fingerprints to {store_file.path}")
        write_fingerprint_store_file(store_file, file_entries)

    def ensure(self):
        self.read()
        for store_file in self.store_files:
            if not os.path.exists(store_file.path):
                self.write_file(store_file)

    def clear(self):
        self.entries = []

    def reset(self):
        self.store_files = None
        self.entries = None

    def get_entries(self):
        if self.entries is None:
            self.ensure()
        return self.entries
    
    def set_entries(self, entries):
        self.entries = entries

    def find_entry(self, **kwargs):
        result = self.filter_entries(**kwargs)
        return result[0] if len(result) == 1 else None

    def get_entry(self, **kwargs):
        result = self.find_entry(**kwargs)
        if result is not None:
            return result
        else:
            raise Exception("Entry not found")

    def remove_entry(self, entry):
        self.get_entries().remove(entry)

    def filter_entries(self, ingredients="tplx", test_result=None, working_directory=os.getcwd(), ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit=None, itervars=None):
        def f(fingerprint):
            return (working_directory is None or fingerprint["working_directory"] == working_directory) and \
                   (ini_file is None or fingerprint["ini_file"] == ini_file) and \
                   (config is None or fingerprint["config"] == config) and \
                   (run_number is None or fingerprint["run_number"] == run_number) and \
                   (sim_time_limit is None or fingerprint["sim_time_limit"] == sim_time_limit) and \
                   (itervars is None or fingerprint["itervars"] == itervars) and \
                   (test_result is None or fingerprint["test_result"] == test_result) and \
                   (ingredients is None or fingerprint["ingredients"] == ingredients)
        return list(filter(f, self.get_entries()))
    
    def get_fingerprint(self, **kwargs):
        return self.get_entry(**kwargs)["fingerprint"]
    
    def set_fingerprint(self, fingerprint, **kwargs):
        self.get_entry(**kwargs)["fingerprint"] = fingerprint

    def records_environment(self, store_file=None):
        """Returns True if an update writes the environment of a new value into a file of the store, or into any of them."""
        self.get_entries()
        store_files = self.store_files if store_file is None else [store_file]
        return get_recorded_with_switch(self.simulation_project) or any(file.recorded_with for file in store_files)

    def record_environment(self, entry, recorded_with):
        """
        Sets the environment in which the value of an entry was recorded, if the file of the entry keeps them. None
        changes nothing.
        """
        if recorded_with is not None and self.records_environment(self.get_entry_file(entry)):
            entry[RECORDED_WITH_FIELD] = recorded_with

    def insert_fingerprint(self, fingerprint, ingredients="tplx", test_result="PASS", working_directory=os.getcwd(), ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit=None, itervars="$repetition==0", timestamp=None, recorded_with=None):
        # the test result of a new fingerprint is PASS unless the caller tells otherwise: update_fingerprint() passes
        # its test_result, None if the caller gives none, which also finds an entry of any test result
        if test_result is None:
            test_result = "PASS"
        entries = self.get_entries()
        run_key = (working_directory, ini_file, config, run_number)
        run_indices = [index for index, entry in enumerate(entries) if get_entry_key(entry)[:4] == run_key]
        record_indices = [index for index in run_indices if entries[index]["sim_time_limit"] == sim_time_limit]
        if record_indices:
            # another ingredient of a stored run and limit: it is in the same file and has the same tags, arguments and
            # notes, so that it joins the record of the others; the environment of the other's value is not its own
            sibling = entries[record_indices[-1]]
            copied_fields = [field for field in sibling if field not in ENTRY_FIELDS + INGREDIENT_FIELDS]
        elif run_indices:
            # another limit of a stored run: it runs with the same arguments, and has the same tags
            sibling = entries[run_indices[-1]]
            copied_fields = [field for field in ["append_args", "tags"] if field in sibling]
        else:
            sibling = None
            copied_fields = []
        file = self.get_entry_file(sibling) if sibling is not None else self.store_files[0]
        entry = FingerprintStoreEntry({"working_directory": working_directory,
                                       "ini_file": ini_file,
                                       "config": config,
                                       "run_number": run_number,
                                       "sim_time_limit": sim_time_limit,
                                       "test_result": test_result,
                                       "ingredients": ingredients,
                                       "fingerprint": fingerprint}, file)
        if timestamp is not None or file.timestamps:
            entry["timestamp"] = time.time() if timestamp is None else timestamp
        entry["itervars"] = itervars
        self.record_environment(entry, recorded_with)
        for field in copied_fields:
            entry[field] = copy.deepcopy(sibling[field])
        # the place of the entry in a file that is not sorted: after the other ingredients of its run and limit, else
        # after the last entry of its working directory in the file, else at the end
        if record_indices:
            index = record_indices[-1] + 1
        else:
            directory_indices = [index for index, other_entry in enumerate(entries)
                                 if other_entry["working_directory"] == working_directory and self.get_entry_file(other_entry) is file]
            index = directory_indices[-1] + 1 if directory_indices else len(entries)
        entries.insert(index, entry)

    def update_fingerprint(self, fingerprint, timestamp=None, recorded_with=None, **kwargs):
        entry = self.find_entry(**kwargs)
        if entry:
            # the timestamp and the environment tell when and where the value was recorded, so an unchanged value
            # leaves the entry as it is, also in another environment; a store whose file keeps no timestamps gets none
            if entry["fingerprint"] != fingerprint:
                entry["fingerprint"] = fingerprint
                if timestamp is not None:
                    entry["timestamp"] = timestamp
                elif self.get_entry_file(entry).timestamps:
                    entry["timestamp"] = time.time()
                self.record_environment(entry, recorded_with)
        else:
            self.insert_fingerprint(fingerprint, timestamp=timestamp, recorded_with=recorded_with, **kwargs)

    def remove_fingerprints(self, **kwargs):
        list(map(lambda element: self.entries.remove(element), self.filter_entries(**kwargs)))

def get_correct_fingerprint_store(simulation_project):
    """
    Returns the fingerprint store of a project: the files of its attribute ``fingerprint_store``. The store is read
    once and kept; if the attribute names other files, for example after the ``--store`` option of a command or an
    assignment in the REPL, this returns a new store of those files.
    """
    file_names = simulation_project.fingerprint_store
    file_names = [file_names] if isinstance(file_names, str) else file_names
    file_names = [simulation_project.get_full_path(file_name) for file_name in file_names]
    store = _correct_fingerprint_stores.get(simulation_project)
    if store is None or store.file_names != file_names:
        store = _correct_fingerprint_stores[simulation_project] = FingerprintStore(simulation_project, file_names)
    return store
