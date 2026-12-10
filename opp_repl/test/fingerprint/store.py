import logging
import os
import time

from opp_repl.common import *
from opp_repl.simulation.project import *
from opp_repl.test.fingerprint.formats import *

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

_correct_fingerprint_stores = dict()

class FingerprintStore:
    """
    The correct fingerprints of a simulation project: a list of entries, one for each (run, sim-time limit,
    ingredients), read from a store file and written back into it (see :py:mod:`opp_repl.test.fingerprint.formats`).
    """
    def __init__(self, simulation_project, file_name):
        if get_store_file_syntax(file_name) == "csv":
            # CSV is an exchange format: the store keeps no timestamps and no other field in it
            raise FingerprintStoreError(f"{file_name}: a CSV file is not a fingerprint store; convert it into a JSON or YAML store with opp_convert_fingerprint_store")
        self.simulation_project = simulation_project
        self.file_name = file_name
        self.store_file = None
        self.entries = None

    def read(self):
        _logger.info(f"Reading fingerprints from {self.file_name}")
        self.store_file, self.entries = read_fingerprint_store_file(self.file_name)

    def write(self):
        if self.store_file is None:
            self.store_file = FingerprintStoreFile(self.file_name)
        entries = self.get_entries()
        # find_entry() finds no entry of a key that two entries have, so such a file would break the next update
        check_store_entries(entries)
        if self.store_file.sorted:
            entries.sort(key=get_sort_key_function(self.store_file.layout))
        _logger.info(f"Writing fingerprints to {self.file_name}")
        write_fingerprint_store_file(self.store_file, entries)

    def ensure(self):
        if os.path.exists(self.file_name):
            self.read()
        else:
            self.store_file = FingerprintStoreFile(self.file_name)
            self.entries = []
            self.write()

    def clear(self):
        self.entries = []

    def reset(self):
        self.store_file = None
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

    def insert_fingerprint(self, fingerprint, ingredients="tplx", test_result=None, working_directory=os.getcwd(), ini_file="omnetpp.ini", config="General", run_number=0, sim_time_limit=None, itervars="$repetition==0", timestamp=None):
        # assert test_result == "ERROR" or sim_time_limit is not None
        self.get_entries().append(FingerprintStoreEntry({"working_directory": working_directory,
                                   "ini_file": ini_file,
                                   "config": config,
                                   "run_number": run_number,
                                   "sim_time_limit": sim_time_limit,
                                   "test_result": test_result,
                                   "ingredients": ingredients,
                                   "fingerprint": fingerprint,
                                   "timestamp": time.time() if timestamp is None else timestamp,
                                   "itervars": itervars}, self.store_file))

    def update_fingerprint(self, fingerprint, timestamp=None, **kwargs):
        entry = self.find_entry(**kwargs)
        if entry:
            # the timestamp tells when the value last changed, so an unchanged value
            # leaves the entry as it is
            if entry["fingerprint"] != fingerprint:
                entry["fingerprint"] = fingerprint
                entry["timestamp"] = time.time() if timestamp is None else timestamp
        else:
            self.insert_fingerprint(fingerprint, timestamp=timestamp, **kwargs)

    def remove_fingerprints(self, **kwargs):
        list(map(lambda element: self.entries.remove(element), self.filter_entries(**kwargs)))

def get_correct_fingerprint_store(simulation_project):
    if not simulation_project in _correct_fingerprint_stores:
        _correct_fingerprint_stores[simulation_project] = FingerprintStore(simulation_project, simulation_project.get_full_path(simulation_project.fingerprint_store))
    return _correct_fingerprint_stores[simulation_project]
