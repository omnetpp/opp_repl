#!/usr/bin/env python3
"""
Tests the make target of the OMNeT++ build: the build of a simulation project builds the target ``base``
of OMNeT++ (its libraries and ``opp_run``, without the samples), and the makefile engine gives a target
to ``make`` and to the up-to-date check only when the caller gives one.
"""

import types
import unittest
from unittest import mock

import opp_repl.simulation.build
import opp_repl.simulation.build_omnetpp as build_omnetpp
from opp_repl.simulation.project import SimulationProject

class FakeOmnetppProject:
    opp_env_workspace = None

    def __init__(self):
        self.build_calls = []
        self.up_to_date_calls = []

    def build(self, **kwargs):
        self.build_calls.append(kwargs)

    def ensure_mounted(self):
        pass

    def ensure_configured(self):
        pass

    def get_root_path(self):
        return "/omnetpp"

    def get_env(self):
        return {}

    def is_build_up_to_date(self, mode="release", target=None):
        self.up_to_date_calls.append((mode, target))
        return False

class SimulationProjectBuildTest(unittest.TestCase):
    def test_builds_the_base_of_omnetpp(self):
        omnetpp_project = FakeOmnetppProject()
        simulation_project = types.SimpleNamespace(used_projects=[], ensure_mounted=lambda: None,
                                                   get_omnetpp_project=lambda: omnetpp_project)
        with mock.patch.object(opp_repl.simulation.build, "build_project") as build_project:
            SimulationProject.build(simulation_project, mode="debug")
        self.assertEqual(omnetpp_project.build_calls, [{"mode": "debug", "build_engine": None, "target": "base"}])
        build_project.assert_called_once()

class MakefileEngineTest(unittest.TestCase):
    def build(self, **kwargs):
        omnetpp_project = FakeOmnetppProject()
        with mock.patch.object(build_omnetpp, "run_command_with_logging") as run:
            build_omnetpp.build_omnetpp_using_makefile(omnetpp_project=omnetpp_project, mode="release", **kwargs)
        return omnetpp_project.up_to_date_calls, run.call_args.args[0]

    def test_target(self):
        up_to_date_calls, args = self.build(target="base")
        self.assertEqual(up_to_date_calls, [("release", "base")])
        self.assertEqual(args[:2], ["make", "MODE=release"])
        self.assertEqual(args[-1], "base")

    def test_default_target(self):
        up_to_date_calls, args = self.build()
        self.assertEqual(up_to_date_calls, [("release", None)])
        self.assertNotIn("base", args)

if __name__ == "__main__":
    unittest.main()
