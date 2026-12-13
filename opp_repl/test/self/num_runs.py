#!/usr/bin/env python3
"""
Tests how the runs of the configs of an ini file are counted when the configs of a project are collected: one
``opp_run -a`` for each ini file, instead of one ``opp_run -q numruns`` for each config.

The tests run no ``opp_run``: they stub the commands and give the output of OMNeT++ 6.5.0.
"""

import importlib
import os
import tempfile
import types
import unittest
import unittest.mock

from opp_repl.simulation.project import SimulationProject

# the package attribute opp_repl.simulation.project is not this module after the star imports
project_module = importlib.import_module("opp_repl.simulation.project")

ITERATION_INI = """\
[General]
network = N
**.x = ${a=1..3}

[Config A]
repeat = 2

[Config B]
extends = A
**.y = ${b=1,2}
"""

# the output of opp_run -s -f omnetpp.ini -a for ITERATION_INI
ITERATION_INI_COUNTS = "Config General: 3\nConfig A: 6\nConfig B: 12\n"

class NumRunsTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.project = SimulationProject(name="num_runs_test", root_folder=self.folder.name)
        self.opp_run = os.path.join(self.folder.name, "opp_run_dbg")
        self.project_executable = os.path.join(self.folder.name, "bin", "project_dbg")
        for path in [self.opp_run, self.project_executable]:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w"):
                pass
        omnetpp_project = types.SimpleNamespace(get_executable=lambda mode: self.opp_run)
        for name, value in [("get_omnetpp_project", lambda: omnetpp_project), ("get_executable", lambda mode: self.project_executable),
                            ("get_default_args", lambda: ["-l", "project"]), ("get_env", lambda mode: {})]:
            patcher = unittest.mock.patch.object(self.project, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.commands = []
        self.outputs = {}

    def run_command(self, args, cwd=None, env=None, command_line_logger=None):
        self.commands.append(args)
        returncode, stdout, stderr = self.outputs.get(tuple(args[args.index("-s"):]), (1, "", "<!> Error: unexpected command"))
        return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

    def write_ini(self, text, name="omnetpp.ini"):
        path = os.path.join(self.folder.name, "examples", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as file:
            file.write(text)
        return path

    def collect(self, ini_path, attribute="num_runs"):
        with unittest.mock.patch.object(project_module, "run_command_with_logging", self.run_command):
            return {config.config: getattr(config, attribute) for config in self.project.collect_ini_file_simulation_configs(ini_path, mode="debug")}

    def test_a_file_without_iterations_has_one_run_in_each_config_and_runs_no_command(self):
        ini_path = self.write_ini("[General]\nnetwork = N\n[Config A]\n[Config B]\nextends = A\n")
        self.assertEqual(self.collect(ini_path), {"General": 1, "A": 1, "B": 1})
        self.assertEqual(self.commands, [])

    def test_one_opp_run_counts_the_runs_of_all_configs_of_a_file_without_the_libraries(self):
        ini_path = self.write_ini(ITERATION_INI)
        self.outputs[("-s", "-f", "omnetpp.ini", "-a")] = (0, ITERATION_INI_COUNTS, "")
        self.assertEqual(self.collect(ini_path), {"General": 3, "A": 6, "B": 12})
        self.assertEqual(self.commands, [[self.opp_run, "-s", "-f", "omnetpp.ini", "-a"]])

    def test_a_file_with_a_configuration_class_is_counted_with_the_libraries_of_the_project(self):
        ini_path = self.write_ini("[General]\nconfiguration-class = MyConfiguration\nnetwork = N\nrepeat = 2\n[Config A]\n")
        self.outputs[("-s", "-f", "omnetpp.ini", "-a")] = (0, "Config General: 2\nConfig A: 2\n", "")
        self.assertEqual(self.collect(ini_path), {"General": 2, "A": 2})
        self.assertEqual(self.commands, [[self.project_executable, "-l", "project", "-s", "-f", "omnetpp.ini", "-a"]])

    def test_if_the_file_cannot_be_counted_each_config_is_counted_on_its_own(self):
        # opp_run -a gives no count if one config of the file is broken: here C extends a config that does not exist
        ini_path = self.write_ini(ITERATION_INI + "\n[Config C]\nextends = Missing\n")
        self.outputs[("-s", "-f", "omnetpp.ini", "-a")] = (1, "", "<!> Error: No such config: Missing\n")
        for config, num_runs in [("General", 3), ("A", 6), ("B", 12)]:
            self.outputs[("-s", "-f", "omnetpp.ini", "-c", config, "-q", "numruns")] = (0, f"{num_runs}\n", "")
        self.outputs[("-s", "-f", "omnetpp.ini", "-c", "C", "-q", "numruns")] = (1, "", "<!> Error: No such config: Missing\n")
        # the broken config stays, with one run and the error of opp_run, which its simulation gives
        self.assertEqual(self.collect(ini_path), {"General": 3, "A": 6, "B": 12, "C": 1})
        self.assertEqual(self.collect(ini_path, "num_runs_error"), {"General": None, "A": None, "B": None, "C": "<!> Error: No such config: Missing"})
        self.assertEqual(self.commands, ([[self.opp_run, "-s", "-f", "omnetpp.ini", "-a"]] +
                                         [[self.opp_run, "-l", "project", "-s", "-f", "omnetpp.ini", "-c", config, "-q", "numruns"] for config in ["General", "A", "B", "C"]]) * 2)

    def test_without_opp_run_every_config_of_the_file_stays_with_the_error(self):
        ini_path = self.write_ini(ITERATION_INI)
        os.remove(self.opp_run)
        self.assertEqual(self.collect(ini_path), {"General": 1, "A": 1, "B": 1})
        self.assertEqual(self.collect(ini_path, "num_runs_error"), {"General": "opp_run not found", "A": "opp_run not found", "B": "opp_run not found"})
        self.assertEqual(self.commands, [])

    def test_a_single_config(self):
        ini_path = self.write_ini(ITERATION_INI)
        self.outputs[("-s", "-f", "omnetpp.ini", "-a")] = (0, ITERATION_INI_COUNTS, "")
        with unittest.mock.patch.object(project_module, "run_command_with_logging", self.run_command):
            self.assertEqual(self.project.get_num_runs_in_config(ini_path, "B", mode="debug"), 12)

    def test_the_configuration_reader_of_omnetpp_counts_the_runs_if_a_binding_gives_it(self):
        # the fast path, which has no binding since 69d8693: InifileContents of a binding of OMNeT++ is used if it is there
        ini_path = self.write_ini(ITERATION_INI)
        class InifileContents:
            def __init__(self, path):
                assert path == ini_path
            def getNumRunsInConfig(self, config):
                return {"General": 3, "A": 6, "B": 12}[config]
        with unittest.mock.patch.object(project_module, "InifileContents", InifileContents, create=True):
            self.assertEqual(self.collect(ini_path), {"General": 3, "A": 6, "B": 12})
        self.assertEqual(self.commands, [])

if __name__ == "__main__":
    unittest.main()
