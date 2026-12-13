#!/usr/bin/env python3
"""
Tests which simulation configs are emulation configs: those whose section in the ini file says
``# emulation = true``, and those whose working directory the ``emulation_working_directory_filter`` of their
project matches. Also tests how the ini file reader reads ``abstract`` and ``bounded``, and that it stops at a value
of these directives other than true or false.

The tests build and run no simulation.
"""

import os
import tempfile
import unittest

from opp_repl.simulation.config import SimulationConfig
from opp_repl.simulation.project import SimulationProject

# the filter of INET's .opp file
EMULATION_FOLDERS = r"(^|/)emulation(/|$)"

class EmulationConfigTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def collect(self, working_directory, text, project_name="project", attribute="emulation", **project_parameters):
        """Returns the emulation flag (or another attribute) of each config of an ini file in the working directory, as the project reads it."""
        project = SimulationProject(name=project_name, root_folder=self.folder.name, **project_parameters)
        ini_path = os.path.join(self.folder.name, working_directory, "omnetpp.ini")
        os.makedirs(os.path.dirname(ini_path), exist_ok=True)
        with open(ini_path, "w") as file:
            file.write(text)
        return {config.config: getattr(config, attribute) for config in project.collect_ini_file_simulation_configs(ini_path)}

    def test_the_filter_of_the_project_marks_the_configs_of_its_folders(self):
        text = "[General]\nnetwork = N\n\n[Config A]\n"
        self.assertEqual(self.collect("examples/emulation/extclient", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": True, "A": True})
        self.assertEqual(self.collect("showcases/emulation", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": True, "A": True})
        self.assertEqual(self.collect("examples/ethernet/lans", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": False, "A": False})
        # the filter is searched in the working directory relative to the project root: without anchors, it also
        # matches a part of a folder name
        self.assertEqual(self.collect("examples/myemulation", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": False, "A": False})
        self.assertEqual(self.collect("examples/myemulation", text, emulation_working_directory_filter="emulation"), {"General": True, "A": True})

    def test_without_the_filter_no_folder_makes_an_emulation_config(self):
        text = "[General]\nnetwork = N\n\n[Config A]\n"
        self.assertEqual(self.collect("examples/emulation/extclient", text), {"General": False, "A": False})
        # the name of a project does not decide it either: INET gets the filter from its .opp file
        self.assertEqual(self.collect("examples/emulation/extclient", text, project_name="inet"), {"General": False, "A": False})
        # Simu5G's MultiCellBackground needs no external interface, and its folder does not make it an emulation config
        self.assertEqual(self.collect("emulation/extclientserver_bgTraffic", "[General]\n\n[Config MultiCellBackground]\nnetwork = N\n", project_name="simu5g"),
                         {"General": False, "MultiCellBackground": False})

    def test_the_directive_of_the_ini_file_marks_an_emulation_config_of_any_project(self):
        text = "[General]\nnetwork = N\n\n[Config Ext]\n# emulation = true\n\n[Config Background]\n"
        self.assertEqual(self.collect("emulation/ext", text), {"General": False, "Ext": True, "Background": False})
        self.assertEqual(self.collect("examples/ext", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": False, "Ext": True, "Background": False})

    def test_the_directive_reads_true_and_false(self):
        text = "[General]\nnetwork = N\n\n[Config On]\n# emulation = true\n\n[Config Off]\n# emulation = false\n"
        self.assertEqual(self.collect("examples/ext", text), {"General": False, "On": True, "Off": False})

    def test_the_directive_is_inherited_through_extends_and_general(self):
        text = ("[General]\nnetwork = N\n\n[Config Base]\n# emulation = true\n\n[Config Derived]\nextends = Base\n\n"
                "[Config NotDerived]\nextends = Base\n# emulation = false\n\n[Config Other]\n")
        self.assertEqual(self.collect("examples/ext", text), {"General": False, "Base": True, "Derived": True, "NotDerived": False, "Other": False})
        text = "[General]\nnetwork = N\n# emulation = true\n\n[Config A]\n\n[Config B]\n# emulation = false\n"
        self.assertEqual(self.collect("examples/general", text), {"General": True, "A": True, "B": False})
        # Simu5G's emulation/extclientserver_bgTraffic: the config that adds the external interface says so, its base does not
        text = "[General]\n\n[Config MultiCellBackground]\nnetwork = N\n\n[Config ExtClientServer-bgTraffic]\nextends = MultiCellBackground\n# emulation = true\n"
        self.assertEqual(self.collect("emulation/extclientserver_bgTraffic", text), {"General": False, "MultiCellBackground": False, "ExtClientServer-bgTraffic": True})

    def test_the_directive_decides_over_the_folder_filter(self):
        text = "[General]\nnetwork = N\n\n[Config Ext]\n\n[Config Background]\n# emulation = false\n"
        self.assertEqual(self.collect("examples/emulation/x", text, emulation_working_directory_filter=EMULATION_FOLDERS), {"General": True, "Ext": True, "Background": False})

    def test_abstract_reads_true_and_false(self):
        text = "[General]\nnetwork = N\n\n[Config On]\nabstract = true\n\n[Config Commented]\n# abstract = true\n\n[Config Off]\nabstract = false\n\n[Config Plain]\n"
        self.assertEqual(self.collect("examples/x", text, attribute="abstract"), {"General": False, "On": True, "Commented": True, "Off": False, "Plain": False})

    def test_bounded_reads_true_and_false(self):
        # without the directive, a time limit makes a config bounded
        text = ("[General]\nnetwork = N\n\n[Config Limited]\nsim-time-limit = 1s\n\n[Config Unlimited]\n\n"
                "[Config On]\n# bounded = true\n\n[Config Off]\nsim-time-limit = 1s\n# bounded = false\n")
        self.assertEqual(self.collect("examples/x", text, attribute="bounded"), {"General": False, "Limited": True, "Unlimited": False, "On": True, "Off": False})

    def test_a_value_other_than_true_or_false_is_an_error(self):
        # as in OMNeT++, the case of the letters matters: TRUE is no value
        for directive, value in [("abstract", "1"), ("abstract", "yes"), ("abstract", '"true"'), ("abstract", ""), ("abstract", "TRUE"),
                                 ("# abstract", "ture"), ("# emulation", "yes"), ("#emulation", "on"), ("# emulation", ""),
                                 ("# emulation", "True"), ("# emulation", "FALSE"), ("# bounded", "TRUE"), ("# bounded", "yes"), ("bounded", "1")]:
            with self.subTest(directive=directive, value=value):
                text = f"[General]\nnetwork = N\n\n[Config A]\n{directive} = {value}\n"
                with self.assertRaisesRegex(ValueError, r"omnetpp\.ini:5: .* must be true or false"):
                    self.collect("examples/x", text)
        # a comment after the value is no part of it
        text = "[General]\nnetwork = N\n\n[Config A]\nabstract = true  # meant to be extended\n"
        self.assertEqual(self.collect("examples/x", text, attribute="abstract"), {"General": False, "A": True})

    def test_a_config_keeps_the_flag_it_is_given(self):
        project = SimulationProject(name="inet", root_folder=self.folder.name, emulation_working_directory_filter=EMULATION_FOLDERS)
        self.assertFalse(SimulationConfig(project, "examples/emulation/extclient").emulation)
        self.assertTrue(SimulationConfig(None, "examples/x", emulation=True).emulation)

if __name__ == "__main__":
    unittest.main()
