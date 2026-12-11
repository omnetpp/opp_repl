#!/usr/bin/env python3
"""
Tests the environment string of a fingerprint (:py:mod:`opp_repl.test.fingerprint.environment`): the version of a
project from its git checkout or its ``Version`` file, the compiler, the C library, and the comparison of two strings.

The tests build and run no simulation. They make git repositories in a temporary folder.
"""

import importlib
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock

environment = importlib.import_module("opp_repl.test.fingerprint.environment")

SIMU5G_ENVIRONMENT = "omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39"

def git(folder, *args):
    # a fixed identity and no signing, whatever the user's git configuration
    subprocess.run(["git", "-C", folder, "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                    "-c", "tag.gpgsign=false", *args], check=True, capture_output=True)

def write(folder, path, text="x\n"):
    path = os.path.join(folder, path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        file.write(text)

@unittest.skipIf(shutil.which("git") is None, "git is not installed")
class ProjectVersionTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = os.path.join(folder.name, "inet")
        os.makedirs(self.root)
        git(self.root, "init", "-q")
        write(self.root, "src/inet/Module.cc")
        write(self.root, "doc/index.rst")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "first")

    def get_version(self, name="inet", build_folders=["src"]):
        return environment.get_project_version(name, self.root, build_folders)

    def commit(self):
        write(self.root, "src/inet/Module.cc", "y\n")
        git(self.root, "commit", "-q", "-a", "-m", "second")

    def get_head(self):
        return subprocess.run(["git", "-C", self.root, "rev-parse", "--short=10", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    def test_a_release_tag(self):
        git(self.root, "tag", "v4.7.0")
        self.assertEqual(self.get_version(), "inet-4.7.0")

    def test_a_release_tag_with_the_name_of_the_project(self):
        git(self.root, "tag", "omnetpp-6.5.0")
        self.assertEqual(self.get_version(name="omnetpp"), "omnetpp-6.5.0")

    def test_commits_after_a_tag(self):
        git(self.root, "tag", "v4.7.0")
        self.commit()
        version = self.get_version()
        self.assertRegex(version, r"^inet-4\.7\.0-1-g[0-9a-f]{7,}$")
        self.assertTrue(self.get_head().startswith(version.split("-g")[1]))

    def test_no_tag(self):
        # the g tells a commit from a version
        version = self.get_version()
        self.assertRegex(version, r"^inet-g[0-9a-f]{7,}$")
        self.assertTrue(self.get_head().startswith(version[len("inet-g"):]))

    def test_a_change_in_a_build_folder(self):
        git(self.root, "tag", "v4.7.0")
        write(self.root, "src/inet/Module.cc", "changed\n")
        self.assertEqual(self.get_version(), "inet-4.7.0-dirty")

    def test_a_change_outside_the_build_folders(self):
        git(self.root, "tag", "v4.7.0")
        write(self.root, "doc/index.rst", "changed\n")
        write(self.root, "src/inet/results/General-#0.sca")
        self.assertEqual(self.get_version(), "inet-4.7.0")

    def test_an_untracked_file_in_a_build_folder(self):
        # opp_makemake --deep compiles an untracked C++ file; a log or a result file changes nothing
        git(self.root, "tag", "v4.7.0")
        write(self.root, "src/inet/fp_stdout.log")
        write(self.root, "src/inet/Module.ned.xml")
        self.assertEqual(self.get_version(), "inet-4.7.0")
        for path in ["src/inet/New.cc", "src/inet/New.h", "src/inet/New.msg", "src/inet/New.ned"]:
            with self.subTest(path=path):
                write(self.root, path)
                self.assertEqual(self.get_version(), "inet-4.7.0-dirty")
                os.remove(os.path.join(self.root, path))

    def test_no_build_folders(self):
        # then a change anywhere counts
        git(self.root, "tag", "v4.7.0")
        write(self.root, "doc/index.rst", "changed\n")
        self.assertEqual(self.get_version(build_folders=[]), "inet-4.7.0-dirty")

    def test_a_project_in_a_folder_of_another_checkout(self):
        # a sample of OMNeT++ has no tags of its own: its version is that of its Version file, if any
        git(self.root, "tag", "v4.7.0")
        sample = os.path.join(self.root, "samples/aloha")
        os.makedirs(sample)
        self.assertEqual(environment.get_project_version("aloha", sample, ["."]), "aloha-unknown")
        write(sample, "Version", "aloha-1.0\n")
        self.assertEqual(environment.get_project_version("aloha", sample, ["."]), "aloha-1.0")

class VersionFileTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def get_version(self, name, text):
        if text is not None:
            write(self.root, "Version", text)
        with unittest.mock.patch.object(environment, "_git", return_value=None):
            return environment.get_project_version(name, self.root, ["src"])

    def test_the_forms_of_the_file(self):
        for name, text, expected in [("inet", "inet-4.7.0-dfe270b21f\n", "inet-4.7.0"), # a release names its commit
                                     ("inet", "inet-4.7.0\n", "inet-4.7.0"),
                                     ("omnetpp", "6.5.0\n", "omnetpp-6.5.0"),
                                     ("simu5g", "v1.9.0\n", "simu5g-1.9.0"),
                                     ("inet", "inet-4.7.0-10-gdfe270b21f\n", "inet-4.7.0-10-gdfe270b21f"),
                                     ("inet", "\n", "inet-unknown"),
                                     ("inet", None, "inet-unknown")]:
            with self.subTest(text=text):
                if os.path.exists(os.path.join(self.root, "Version")):
                    os.remove(os.path.join(self.root, "Version"))
                self.assertEqual(self.get_version(name, text), expected)

class CompilerTestCase(unittest.TestCase):
    def test_the_first_line_of_the_version(self):
        for program, first_line, expected in [("clang++", "Ubuntu clang version 18.1.3 (1ubuntu1)", "clang-18.1.3"),
                                              ("/usr/bin/clang++-19", "clang version 19.1.7", "clang-19.1.7"),
                                              ("clang++", "Apple clang version 15.0.0 (clang-1500.3.9.4)", "appleclang-15.0.0"),
                                              ("c++", "Ubuntu clang version 18.1.3 (1ubuntu1)", "clang-18.1.3"),
                                              ("g++", "g++ (Ubuntu 13.3.0-6ubuntu2~24.04) 13.3.0", "gcc-13.3.0"),
                                              ("g++-14", "g++-14 (GCC) 14.2.1 20240910", "gcc-14.2.1"),
                                              ("c++", "c++ (GCC) 14.2.1 20240910", "gcc-14.2.1"),
                                              ("icpx", "Intel(R) oneAPI DPC++/C++ Compiler 2024.0.0 (2024.0.0.20231017)", "icpx-2024.0.0"),
                                              ("clang++", "", "clang-unknown")]:
            with self.subTest(first_line=first_line):
                self.assertEqual(environment.parse_compiler_version(program, first_line), expected)

    def test_ccache(self):
        with unittest.mock.patch.object(environment, "_run", return_value="Ubuntu clang version 18.1.3 (1ubuntu1)\nTarget: x86_64") as run:
            self.assertEqual(environment.get_compiler_version("ccache clang++"), "clang-18.1.3")
        run.assert_called_once_with(["clang++", "--version"])

    def test_no_compiler(self):
        self.assertEqual(environment.get_compiler_version(""), "compiler-unknown")
        with unittest.mock.patch.object(environment, "_run", return_value=None):
            self.assertEqual(environment.get_compiler_version("clang++"), "clang-unknown")

class PlatformTestCase(unittest.TestCase):
    def test_the_c_library_of_the_executable(self):
        # the executable loads the glibc of Nix, the Python interpreter another one
        def run(args):
            if args[0] == "ldd":
                return "\tlinux-vdso.so.1 (0x00007ffd)\n\tlibc.so.6 => /nix/store/57iz-glibc-2.42-61/lib/libc.so.6 (0x00007f)\n"
            self.assertEqual(args, ["/nix/store/57iz-glibc-2.42-61/lib/libc.so.6"])
            return "GNU C Library (GNU libc) stable release version 2.42.\nCopyright (C) 2025"
        with unittest.mock.patch.object(environment, "_run", side_effect=run), unittest.mock.patch.object(environment.platform, "system", return_value="Linux"), \
             unittest.mock.patch.object(environment.platform, "libc_ver", return_value=("glibc", "2.39")), unittest.mock.patch.object(environment.os.path, "isfile", return_value=True):
            self.assertEqual(environment.get_libc_version("/opt/omnetpp/bin/opp_run_dbg"), "glibc2.42")

    def test_the_c_library_of_python(self):
        # before the executable is built, or where ldd cannot tell
        with unittest.mock.patch.object(environment.platform, "libc_ver", return_value=("glibc", "2.39")):
            self.assertEqual(environment.get_libc_version(None), "glibc2.39")
            self.assertEqual(environment.get_libc_version("/no/such/opp_run_dbg"), "glibc2.39")
            with unittest.mock.patch.object(environment, "_run", return_value=None), unittest.mock.patch.object(environment.os.path, "isfile", return_value=True):
                self.assertEqual(environment.get_libc_version("/opt/omnetpp/bin/opp_run_dbg"), "glibc2.39")
        with unittest.mock.patch.object(environment.platform, "libc_ver", return_value=("", "")):
            self.assertIsNone(environment.get_libc_version(None))

    def test_the_platform(self):
        with unittest.mock.patch.object(environment.platform, "system", return_value="Linux"), unittest.mock.patch.object(environment.platform, "machine", return_value="x86_64"), \
             unittest.mock.patch.object(environment, "get_libc_version", return_value="glibc2.39"):
            self.assertEqual(environment.get_platform(), "linux-x86_64-glibc2.39")
        with unittest.mock.patch.object(environment.platform, "system", return_value="Darwin"), unittest.mock.patch.object(environment.platform, "machine", return_value="arm64"), \
             unittest.mock.patch.object(environment, "get_libc_version", return_value=None):
            self.assertEqual(environment.get_platform(), "darwin-arm64")

    @unittest.skipIf(shutil.which("ldd") is None or not os.path.isfile("/bin/sh"), "no ldd")
    def test_a_real_executable(self):
        libc_version = environment.get_libc_version("/bin/sh")
        if libc_version is not None:
            self.assertRegex(libc_version, r"^glibc\d+\.\d+")

class FakeProject:
    def __init__(self, name, used_projects=[], workspace=None):
        self.name = name
        self.used_projects = used_projects
        self.workspace = workspace

    def get_name(self):
        return self.name

    def get_workspace(self):
        return self.workspace

class FakeWorkspace:
    def __init__(self):
        self.projects = {}

    def get_simulation_project(self, name, version=None):
        return self.projects.get(name)

    def add(self, name, used_projects=[]):
        self.projects[name] = FakeProject(name, used_projects, self)
        return self.projects[name]

class UsedProjectsTestCase(unittest.TestCase):
    def test_recursively(self):
        workspace = FakeWorkspace()
        workspace.add("inet")
        workspace.add("veins")
        workspace.add("veins_inet", ["veins", "inet"])
        project = workspace.add("simu5g", ["inet", "veins_inet"])
        self.assertEqual([project.get_name() for project in environment.get_used_projects(project)], ["inet", "veins_inet", "veins"])

    def test_a_project_that_is_not_loaded(self):
        workspace = FakeWorkspace()
        project = workspace.add("simu5g", ["inet"])
        with self.assertRaisesRegex(Exception, "the project simu5g uses the project inet, which is not loaded"):
            environment.get_used_projects(project)

class EnvironmentStringTestCase(unittest.TestCase):
    def test_the_parts(self):
        self.assertEqual(environment.get_environment_parts(SIMU5G_ENVIRONMENT),
                         {"omnetpp": "omnetpp-6.5.0", "inet": "inet-4.7.0", "mode": "debug", "compiler": "clang-18.1.3", "platform": "linux-x86_64-glibc2.39"})
        # the compiler and the platform are known by their position, whatever their names
        self.assertEqual(environment.get_environment_parts("omnetpp-g58ffac80a2-dirty; inet-showcases-4.7.0-12-gabcdef1234; release; icpx-2024.0.0; freebsd-amd64"),
                         {"omnetpp": "omnetpp-g58ffac80a2-dirty", "inet-showcases": "inet-showcases-4.7.0-12-gabcdef1234", "mode": "release",
                          "compiler": "icpx-2024.0.0", "platform": "freebsd-amd64"})

    def test_good_strings(self):
        for text in [SIMU5G_ENVIRONMENT,
                     "omnetpp-6.5.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39",
                     "omnetpp-6.5.0-72-g58ffac80a2; inet-4.7.0-2570-gc3f0cce368-dirty; veins-unknown; sanitize; compiler-unknown; darwin-arm64"]:
            with self.subTest(text=text):
                environment.check_environment_string(text)

    def test_wrong_strings(self):
        for text in [None, 1, "", "current",
                     "omnetpp-6.5.0; inet-4.7.0; clang-18.1.3; linux", # no mode
                     "inet-4.7.0; debug; clang-18.1.3; linux", # no OMNeT++
                     "omnetpp-6.5.0; inet-4.7.0; omnetpp-6.4.0; debug; clang-18.1.3; linux",
                     "omnetpp-6.5.0; inet-4.7.0; inet-4.6.0; debug; clang-18.1.3; linux",
                     "omnetpp-6.5.0; inet; debug; clang-18.1.3; linux", # no version
                     "omnetpp-6.5.0;inet-4.7.0; debug; clang-18.1.3; linux",
                     "omnetpp-6.5.0; inet-4.7.0;  debug; clang-18.1.3; linux",
                     "omnetpp-6.5.0; inet-4.7.0; debug; clang 18; linux",
                     "omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux; "]:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "environment string"):
                    environment.check_environment_string(text)

    def test_differences(self):
        recorded_with = "omnetpp-6.4.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39"
        differences = environment.get_environment_differences(recorded_with, SIMU5G_ENVIRONMENT)
        self.assertEqual(differences, [("omnetpp", "omnetpp-6.4.0", "omnetpp-6.5.0"), ("compiler", "gcc-13.3.0", "clang-18.1.3")])
        self.assertEqual(environment.describe_environment_differences(differences),
                         "recorded with omnetpp-6.4.0 and gcc-13.3.0, running with omnetpp-6.5.0 and clang-18.1.3")
        self.assertEqual(environment.get_environment_differences(SIMU5G_ENVIRONMENT, SIMU5G_ENVIRONMENT), [])

    def test_a_project_on_one_side(self):
        recorded_with = "omnetpp-6.5.0; inet-4.7.0; veins-5.3; debug; clang-18.1.3; linux-x86_64-glibc2.39"
        differences = environment.get_environment_differences(recorded_with, SIMU5G_ENVIRONMENT)
        self.assertEqual(differences, [("veins", "veins-5.3", None)])
        self.assertEqual(environment.describe_environment_differences(differences), "recorded with veins-5.3, running with no veins")

class FailureSummaryTestCase(unittest.TestCase):
    def get_differences(self, recorded_with):
        return None if recorded_with is None else environment.get_environment_differences(recorded_with, SIMU5G_ENVIRONMENT)

    def test_the_summary_of_the_fails(self):
        old_inet = SIMU5G_ENVIRONMENT.replace("inet-4.7.0", "inet-4.6.0")
        old_compiler = "omnetpp-6.5.0; inet-4.7.0; debug; gcc-13.3.0; linux-x86_64-glibc2.39"
        old_both = "omnetpp-6.5.0; inet-4.5.4; debug; gcc-12.2.0; linux-x86_64-glibc2.39"
        failure_differences = [self.get_differences(recorded_with) for recorded_with in [old_inet, old_inet, old_compiler, old_both, SIMU5G_ENVIRONMENT, None]]
        self.assertEqual(environment.describe_failure_environments(failure_differences),
                         "4 of 6 FAILs were recorded in another environment: 3 with another inet (inet-4.6.0, inet-4.5.4), 2 with another compiler (gcc-13.3.0, gcc-12.2.0); "
                         "1 has no recorded environment")

    def test_fails_in_the_recorded_environment(self):
        # the model changed, not the environment
        self.assertEqual(environment.describe_failure_environments([[], []]), "0 of 2 FAILs were recorded in another environment")

    def test_fails_without_a_recorded_environment(self):
        self.assertIsNone(environment.describe_failure_environments([None, None]))
        self.assertIsNone(environment.describe_failure_environments([]))

if __name__ == "__main__":
    unittest.main()
