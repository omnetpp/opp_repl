import json
import logging
import os
import shlex
import subprocess
import time

from opp_repl.common import *
from opp_repl.simulation.project import *

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

_correct_fingerprint_stores = dict()

_entry_keys = ["working_directory", "ini_file", "config", "run_number", "sim_time_limit", "test_result", "ingredients", "fingerprint", "timestamp", "itervars"]

def _get_entry_sort_key(entry):
    # run_number is an int or an iteration-variable filter string, and sim_time_limit
    # can be None, so neither may meet a value of another type in the comparison
    run_number = entry["run_number"]
    sim_time_limit = entry["sim_time_limit"]
    return (entry["working_directory"], entry["ini_file"], entry["config"],
            (0, run_number, "") if isinstance(run_number, int) else (1, 0, str(run_number)),
            entry["ingredients"], (sim_time_limit is not None, sim_time_limit or ""))

def get_entry_key(entry):
    """Returns the key of a store entry: the entries of a store are unique by it."""
    return (entry["working_directory"], entry["ini_file"], entry["config"], entry["run_number"], entry["sim_time_limit"], entry["ingredients"])

def get_entry_description(entry):
    """Returns the key of a store entry as text, for example ``examples/x -f omnetpp.ini -c General -r 0 10s tplx``."""
    return f"{entry['working_directory']} -f {entry['ini_file']} -c {entry['config']} -r {shlex.quote(str(entry['run_number']))} {entry['sim_time_limit']} {entry['ingredients']}"

def check_unique_entries(entries, file_name):
    """Raises an exception if two entries have the same key: the store could then update neither of them."""
    indices = dict()
    for index, entry in enumerate(entries):
        key = get_entry_key(entry)
        if key in indices:
            raise Exception(f"{file_name}: entries {indices[key] + 1} and {index + 1} are both the entry of {get_entry_description(entry)}: remove one of them")
        indices[key] = index

class FingerprintStore:
    def __init__(self, simulation_project, file_name):
        self.simulation_project = simulation_project
        self.file_name = file_name
        self.entries = None

    def read(self):
        _logger.info(f"Reading fingerprints from {self.file_name}")
        file = open(self.file_name, "r")
        entries = json.load(file)
        file.close()
        # find_entry() finds no entry of a key that two entries have, so an update would insert a third one
        check_unique_entries(entries, self.file_name)
        self.entries = entries

    def write(self):
        # a total sort order and a fixed key order: the same entries always give the same file
        self.get_entries().sort(key=_get_entry_sort_key)
        _logger.info(f"Writing fingerprints to {self.file_name}")
        file = open(self.file_name, "w")
        json.dump([{**{key: entry[key] for key in _entry_keys if key in entry}, **entry} for entry in self.entries], file, indent=True)
        file.close()

    def ensure(self):
        if os.path.exists(self.file_name):
            self.read()
        else:
            self.entries = []
            self.write()

    def clear(self):
        self.entries = []

    def reset(self):
        self.entries = None

    def get_entries(self):
        if self.entries is None:
            self.ensure()
        return self.entries
    
    def set_entries(self, entries):
        self.entries = entries

    def get_latest_entries(self):
        latest_entries = []
        for entry in self.entries:
            found = False
            new_latest_entries = []
            for latest_entry in latest_entries:
                if entry["working_directory"] == latest_entry["working_directory"] and \
                   entry["ini_file"] == latest_entry["ini_file"] and \
                   entry["config"] == latest_entry["config"] and \
                   entry["run_number"] == latest_entry["run_number"] and \
                   entry["sim_time_limit"] == latest_entry["sim_time_limit"] and \
                   entry["ingredients"] == latest_entry["ingredients"]:
                    if entry["timestamp"] < latest_entry["timestamp"]:
                        found = True
                        new_latest_entries.append(latest_entry)
                else:
                    new_latest_entries.append(latest_entry)
            latest_entries = new_latest_entries
            if not found:
                new_latest_entries.append(entry)
        latest_entries.sort(key=_get_entry_sort_key)
        return latest_entries
    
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
        self.get_entries().append({"working_directory": working_directory,
                                   "ini_file": ini_file,
                                   "config": config,
                                   "run_number": run_number,
                                   "sim_time_limit": sim_time_limit,
                                   "test_result": test_result,
                                   "ingredients": ingredients,
                                   "fingerprint": fingerprint,
                                   "timestamp": time.time() if timestamp is None else timestamp,
                                   "itervars": itervars})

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
