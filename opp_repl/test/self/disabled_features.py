#!/usr/bin/env python3
"""
Tests which folders of a project hold the simulations of a disabled feature: the folders of the feature's NED
packages, found through the NED folders of the project as OMNeT++ finds a package. A NED folder without a
``package.ned``, or with one that declares no package, holds the root package.

The tests build and run no simulation.
"""

import os
import tempfile
import unittest

from opp_repl.simulation.features import get_disabled_feature_by_config_folder
from opp_repl.simulation.project import SimulationProject

class DisabledFeatureFolderTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def write_file(self, path, text):
        path = os.path.join(self.folder.name, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as file:
            file.write(text)

    def get_folders(self, ned_folders, ned_packages, folders=[]):
        """Returns the folders of the disabled feature F, which owns the NED packages, in a project with the NED folders and folders."""
        for folder in folders:
            os.makedirs(os.path.join(self.folder.name, folder), exist_ok=True)
        self.write_file(".oppfeatures", '<?xml version="1.0" ?>\n<features cppSourceRoots="src">\n'
                                        f'    <feature id="F" name="F" initiallyEnabled="false" nedPackages="{ned_packages}"/>\n</features>\n')
        project = SimulationProject(name="project", root_folder=self.folder.name, ned_folders=ned_folders)
        return get_disabled_feature_by_config_folder(project)

    def test_a_package_under_the_package_of_a_ned_folder(self):
        self.write_file("examples/package.ned", "package test.examples;\n")
        self.assertEqual(self.get_folders(["examples"], "test.examples.b"), {"examples/b": "F"})

    def test_the_ned_folder_of_the_project_root(self):
        self.write_file("package.ned", "package test;\n")
        self.assertEqual(self.get_folders(["."], "test.examples.b"), {"examples/b": "F"})

    def test_a_ned_folder_without_package_ned_holds_the_root_package(self):
        self.assertEqual(self.get_folders(["simulations"], "wireless.b"), {"simulations/wireless/b": "F"})

    def test_a_ned_folder_whose_package_ned_declares_no_package_holds_the_root_package(self):
        self.write_file("simulations/package.ned", "@license(LGPL);\n")
        self.assertEqual(self.get_folders(["simulations"], "wireless.b"), {"simulations/wireless/b": "F"})

    def test_the_longest_package_wins_over_the_root_package(self):
        # INET's layout: src holds the root package, examples the package inet.examples
        self.write_file("examples/package.ned", "package inet.examples;\n")
        self.assertEqual(self.get_folders(["src", "examples"], "inet.examples.b"), {"examples/b": "F"})

    def test_a_package_of_two_ned_folders_of_the_root_package_is_in_the_folder_that_holds_it(self):
        self.assertEqual(self.get_folders(["src", "simulations"], "wireless.b", folders=["simulations/wireless/b"]), {"simulations/wireless/b": "F"})
        self.assertEqual(self.get_folders(["src", "simulations"], "wireless.b", folders=["src/wireless/b", "simulations/wireless/b"]),
                         {"src/wireless/b": "F", "simulations/wireless/b": "F"})

if __name__ == "__main__":
    unittest.main()
