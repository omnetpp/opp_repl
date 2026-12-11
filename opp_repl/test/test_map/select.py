"""
The change-based test selection: reads the test map and the changes, and selects each test that the
map cannot prove to be unaffected (see the test selection plan of opp_repl,
``plan/pending/test-selection.md``, sections 4, 5 and 9).

The selection reads diff(A,B) and diff(A,C), where A is the map commit, B the base and C the target
of the change (:py:class:`opp_repl.test.test_map.changes.Changes`). A test that it does not select has
the same outcome at C as at B, if the assumptions of section 4.4 of the plan are true.

The main function is :py:func:`select_tests`.
"""

import ast
import collections
import json
import logging
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree

from opp_repl.test.fingerprint.formats import FingerprintStoreError, parse_fingerprint_store
from opp_repl.test.test_map.build import read_ned_type_table
from opp_repl.test.test_map.changes import WORKTREE, Changes, Side, get_file_changes, is_commit, _git
from opp_repl.test.test_map.ndebug import get_simple_function_name
from opp_repl.test.test_map.writer import TEST_MAP_VERSION, get_default_test_map_folder

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

SOURCE_EXTENSIONS = {".cc", ".cpp", ".cxx", ".c", ".C"}
HEADER_EXTENSIONS = {".h", ".hh", ".hpp", ".hxx", ".inl", ".tcc", ".ipp"}
# the build reads these files in the project root and in the C++ folders (rule R11)
BUILD_FILE_NAMES = {"Makefile", "makefrag", ".oppbuildspec", ".oppfeatures", ".oppfeaturestate", ".nedfolders", ".nedexclusions"}
# fields of a .opp file that do not change the outcome of a test: the fields of GitHub, and the fields that only the
# selection reads (the CI files of rule H6, and the repository of the maps)
HARMLESS_PROJECT_FIELDS = {"github_owner", "github_repository", "github_workflows", "ci_files", "test_map_repository"}
# the test parameters of a kind that do not change the outcome of a test: the parameters of the selection, and the
# switch that writes the environment of each new fingerprint value into the store
HARMLESS_TEST_PARAMETERS = {"test_selection", "recorded_with"}
# the test_parameters kinds that do not run tests
NON_TEST_KINDS = {"coverage"}
# files of a harness commit that do not change the outcome of a test (rules H1 and H5)
HARMLESS_HARNESS_FILES = re.compile(r"(^|/)(doc|plan|\.github)/|\.md$|^opp_repl/test/test_map/|^opp_repl/test/self/|^ui/")
# rule H6: the workflow files of a GitHub project. With the project-level ci_files, they are the CI files. A
# kind names the files that start its CI jobs (test_parameters[kind]["test_selection"]["ci_files"]), and a
# change of a CI file selects all tests of each kind that uses it (get_ci_file_kinds) and of each kind that
# names no files; without such a kind, all tests.
DEFAULT_CI_FILES = [r"^\.github/workflows/"]
# the number of reasons that a test keeps for the explanation
MAX_REASONS = 5
# The kinds without records, whose tests the selection selects all together or not at all. A feature
# test builds the project with a combination of features and runs the configs of the folders of the
# feature (v1 rule of section 6): a change of a C++, msg, NED, ini or build file, or of a file that a
# run used, selects all of them. The validation tests run with the runner of the project, so the
# same v1 rule applies to them, and rule H2 for the Python code of the project.
KIND_LEVEL_KINDS = {"feature", "validation"}
# The kinds whose tests share runs: the ingredients of a fingerprint run, and the chart tests of an .anf file, which read
# the same simulations. The weight of a split counts such runs once, and the chart tests of an .anf file go into one split.
SHARED_RUN_KINDS = {"fingerprint", "chart"}
# The rules that select all tests because of a file of the test harness, not of the runs: a file that the CI jobs run
# (H6). They do not select a run of the map for a simulation (TestSelection.get_run_reasons).
HARNESS_RULES = {"H6"}
FEATURE_INPUT_CLASSES = {"build", "cpp", "msg", "ned", "ini"}

class Reason(collections.namedtuple("Reason", ["rule", "path", "detail", "side"])):
    """Why a test is selected: the rule of the plan, the changed file, a detail, and the diff (``A..B`` or ``A..C``)."""
    def __str__(self):
        text = self.rule + (" " + self.path if self.path else "") + (": " + self.detail if self.detail else "")
        return text + (f" ({self.side})" if self.side else "")

#
# C++ tokens
#

def tokenize_cpp_lines(text):
    """
    Returns, for each line of the C++ text, the tokens that start on it, without comments and white
    space. White space between two punctuation characters, and each white space in a preprocessor
    directive, is a token ``" "``, and the end of a directive is a token ``"<eod>"``. So two texts
    have the same tokens only if they differ only in comments and in white space that the compiler
    ignores.
    """
    lines = text.split("\n")
    tokens = [[] for _ in lines]
    length = len(text)
    index = 0
    line = 0
    at_line_start = True
    in_directive = False
    space = False
    last_kind = None
    def emit(token, kind, start_line):
        nonlocal space, last_kind
        if space and (in_directive or (kind == "p" and last_kind == "p")):
            tokens[start_line].append(" ")
        tokens[start_line].append(token)
        space = False
        last_kind = kind
    def read_literal(start):
        # a string or character literal that starts at start; returns its end
        quote = text[start]
        position = start + 1
        while position < length and text[position] != quote:
            if text[position] == "\\":
                position += 2
            elif text[position] == "\n":
                break
            else:
                position += 1
        return min(position + 1, length)
    while index < length:
        char = text[index]
        if char == "\\" and text.startswith("\n", index + 1):
            # a line splice
            index += 2
            line += 1
            continue
        if char == "\n":
            if in_directive:
                tokens[line].append("<eod>")
                in_directive = False
            line += 1
            index += 1
            at_line_start = True
            space = True
            continue
        if char in " \t\r\f\v":
            space = True
            index += 1
            continue
        if text.startswith("//", index):
            while index < length and text[index] != "\n":
                if text[index] == "\\" and text.startswith("\n", index + 1):
                    index += 2
                    line += 1
                else:
                    index += 1
            space = True
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            end = length if end < 0 else end + 2
            line += text.count("\n", index, end)
            index = end
            space = True
            continue
        start_line = line
        if char == "#" and at_line_start:
            at_line_start = False
            emit("#", "p", start_line)
            in_directive = True
            index += 1
            continue
        at_line_start = False
        if char.isalpha() or char in "_$" or ord(char) > 127:
            end = index
            while end < length and (text[end].isalnum() or text[end] in "_$" or ord(text[end]) > 127):
                end += 1
            word = text[index:end]
            if end < length and text[end] == '"' and word in ("R", "u8R", "uR", "UR", "LR"):
                # a raw string literal: R"delimiter(...)delimiter"
                open_paren = text.find("(", end + 1)
                close = text.find(")" + text[end + 1:open_paren] + '"', open_paren + 1) if open_paren >= 0 else -1
                end = length if close < 0 else close + open_paren - end + 1
                end = min(end, length)
            elif end < length and text[end] in "\"'" and word in ("u8", "u", "U", "L"):
                end = read_literal(end)
            literal = text[index:end]
            line += literal.count("\n")
            emit(literal, "w", start_line)
            index = end
            continue
        if char.isdigit() or (char == "." and index + 1 < length and text[index + 1].isdigit()):
            end = index + 1
            while end < length:
                if text[end] in "eEpP" and end + 1 < length and text[end + 1] in "+-":
                    end += 2
                elif text[end].isalnum() or text[end] in "._'":
                    end += 1
                else:
                    break
            emit(text[index:end], "w", start_line)
            index = end
            continue
        if char in "\"'":
            end = read_literal(index)
            literal = text[index:end]
            line += literal.count("\n")
            emit(literal, "w", start_line)
            index = end
            continue
        emit(char, "p", start_line)
        index += 1
    return tokens

def get_trivial_hunks(old_tokens, new_tokens, hunks):
    """
    Returns, for each hunk, True if it changes only comments and white space (rule R1). If a
    line outside the hunks has other tokens at the two sides, an opened comment or literal changed
    the meaning of other lines, and no hunk is trivial.
    """
    def hunk_tokens(tokens, start, count):
        return [token for line in range(start - 1, start - 1 + count) for token in tokens[line]] if count else []
    trivial = [hunk_tokens(old_tokens, s, c) == hunk_tokens(new_tokens, t, d) for s, c, t, d in hunks]
    old_line = new_line = 0
    for s, c, t, d in list(hunks) + [(len(old_tokens) + 1, 0, len(new_tokens) + 1, 0)]:
        old_end = s - 1 if c else s
        new_end = t - 1 if d else t
        if old_end - old_line != new_end - new_line and (s, c) != (len(old_tokens) + 1, 0):
            return [False] * len(hunks)
        while old_line < min(old_end, len(old_tokens)) and new_line < min(new_end, len(new_tokens)):
            if old_tokens[old_line] != new_tokens[new_line]:
                return [False] * len(hunks)
            old_line += 1
            new_line += 1
        old_line = old_end + c
        new_line = new_end + d
    return trivial

def _is_inside(lines, start, count):
    # the hunk is inside the body, not on the line of its opening or closing brace
    first, last = lines
    return first < start and start + count - 1 < last if count else first <= start < last

def _is_lambda(name):
    # as llvm-cxxfilt and c++filt write a lambda: inet::f()::$_0, inet::f()::'lambda'(), inet::f()::{lambda()#1};
    # llvm-cxxfilt does not decode the operator() template of a clang lambda $_0 with auto parameters, so its name
    # stays mangled in the map, with the lambda as the source name 3$_0: _ZZN4inet1fEvENK3$_0clIiEEDaT_
    return "::$_" in name or "::'lambda" in name or "{lambda(" in name or bool(re.match(r"_Z.*\d\$_\d", name))

def _has_compile_time_body(tokens, function, functions):
    """
    True if the body of a function can change other code: a ``constexpr`` or ``consteval`` function
    (the compiler can evaluate it, rule R5), or a deduced return type. It examines the lines between
    the end of the function before it and the opening brace of the body, so it can find too much.
    """
    first = function["lines"][0]
    previous_last = max([other["lines"][1] for other in functions if other["lines"][1] < first] + [first - 20])
    window = []
    for line in range(max(previous_last, 0), min(first, len(tokens))):
        window.extend(tokens[line])
    if "constexpr" in window or "consteval" in window:
        return True
    arrow = any(a == "-" and b == ">" for a, b in zip(window, window[1:]))
    return "auto" in window and not arrow

#
# ini files
#

def _strip_ini_comment(line):
    in_string = False
    for index, char in enumerate(line):
        if char == '"' and (index == 0 or line[index - 1] != "\\"):
            in_string = not in_string
        elif char == "#" and not in_string:
            return line[:index]
    return line

# a key of opp_repl in a comment line of an ini file, as opp_repl reads it: "#expected-result = ..."
_INI_COMMENT_DIRECTIVE = re.compile(r"#\s*(abstract|emulation|expected-result|bounded)\s*=(.*)$")

def read_ini_sections(text):
    """
    Returns the entries of each section of an ini file, ``({section: [(key, value)]}, error)``. The
    section names are as in ``-q sectioninheritance``: ``General`` or ``Config <name>``. The entries
    before the first section belong to ``General``; an ``include`` line is an entry. *error* is the
    first line that is not a section, an entry, or an include, or None. A comment line with a key
    that opp_repl reads (``#expected-result``, ``#abstract``, ``#emulation``, ``#bounded``) is an
    entry with the key ``#<key>`` (rule I4).
    """
    sections = {}
    current = "General"
    error = None
    logical_line = ""
    for number, line in enumerate(text.split("\n"), 1):
        # rule I4: opp_repl reads these keys also from a comment (simulation/project.py), and they
        # decide if a config is a test and its expected result, so they are entries of the section
        directive = None if logical_line else _INI_COMMENT_DIRECTIVE.match(line)
        if directive:
            sections.setdefault(current, []).append(("#" + directive.group(1), directive.group(2).strip()))
            continue
        line = _strip_ini_comment(logical_line + line) if not logical_line else logical_line + _strip_ini_comment(line)
        if line.rstrip().endswith("\\"):
            logical_line = line.rstrip()[:-1]
            continue
        logical_line = ""
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("["):
            if not stripped.endswith("]"):
                error = error or f"line {number}: {stripped}"
                continue
            name = " ".join(stripped[1:-1].split())
            current = name if name == "General" or name.startswith("Config ") else "Config " + name
            sections.setdefault(current, [])
        elif re.match(r"include\s", stripped):
            sections.setdefault(current, []).append(("include", stripped[len("include"):].strip()))
        elif "=" in stripped:
            key, _, value = stripped.partition("=")
            sections.setdefault(current, []).append((key.strip(), value.strip()))
        else:
            error = error or f"line {number}: {stripped}"
            sections.setdefault(current, []).append(("", stripped))
    return sections, error

def _is_iteration_entry(entry):
    # the entries that change the runs of a config: iteration variables, repeat and constraint (rule I3)
    key, value = entry
    return "$" in key or "$" in value or key in ("repeat", "constraint")

#
# NED files
#

def read_ned_declared_types(texts, omnetpp_project, packages=None):
    """
    Returns the NED types that the NED texts declare, ``({path: set of qualified names}, {path:
    error})``. *texts* maps a path, relative to the project root, to its text. ``opp_nedtool`` parses
    the texts; a text that it cannot parse has an error. If *packages* is a dict, it gets the declared
    package of each path.
    """
    if not texts:
        return {}, {}
    nedtool = os.path.join(omnetpp_project.get_root_path(), "bin", "opp_nedtool")
    with tempfile.TemporaryDirectory() as folder:
        for path, text in texts.items():
            full_path = os.path.join(folder, path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", errors="surrogateescape") as f:
                f.write(text)
        output_file = os.path.join(folder, "ned.xml")
        result = subprocess.run([nedtool, "c", "-x", "-m", "-o", output_file, *texts], cwd=folder, env=omnetpp_project.get_env(), capture_output=True, text=True)
        output = result.stdout + result.stderr
        errors = {}
        for line in output.splitlines():
            for path in texts:
                if line.startswith(path + ":"):
                    errors.setdefault(path, line)
        types = {path: set() for path in texts}
        if os.path.exists(output_file):
            root = xml.etree.ElementTree.parse(output_file).getroot()
            table, _ = read_ned_type_table(root)
            for qname, (path, _) in table.items():
                types.setdefault(path, set()).add(qname)
            if packages is not None:
                for ned_file in root.iter("ned-file"):
                    package = ned_file.find("package")
                    packages[ned_file.get("filename")] = package.get("name") if package is not None else ""
        elif not errors:
            errors = {path: output.strip()[-500:] or "opp_nedtool failed" for path in texts}
    return types, errors

_NED_DECLARATION = r"^\s*(simple|module|network|channel|moduleinterface|channelinterface)\s+{}\b"

def _read_ned_package(text):
    # the declared package of a NED text, without the comments
    match = re.search(r"^\s*package\s+([\w.]+)\s*;", re.sub(r"//.*", "", text or ""), re.MULTILINE)
    return match.group(1) if match else ""

def get_expected_ned_package(path, ned_folders, side):
    """
    Returns the package that omnetpp expects for a NED file (``NedResourceCache::getNedPackageForFolder``):
    the package of ``package.ned`` in the root of its NED folder at *side*, and the folders below it.
    """
    folder = max((folder for folder in ned_folders if folder in (".", "") or path.startswith(folder + "/")), key=len, default=None)
    if folder is None:
        return None
    root = "" if folder in (".", "") else folder
    root_package = _read_ned_package(side.read(os.path.join(root, "package.ned")) if root else side.read("package.ned"))
    relative = os.path.relpath(os.path.dirname(path), root or ".")
    subpackage = "" if relative == "." else relative.replace("/", ".")
    return ".".join(part for part in (root_package, subpackage) if part)

#
# the map
#

class TestMap:
    """A test map of :py:func:`opp_repl.test.test_map.writer.write_test_map`, read on demand."""
    def __init__(self, folder):
        self.folder = folder
        header_file = os.path.join(folder, "header.json")
        if not os.path.exists(header_file):
            raise Exception(f"{folder} holds no test map (no header.json)")
        self.header = self._read_json("header.json")
        if self.header.get("version", 0) > TEST_MAP_VERSION:
            raise Exception(f"The test map in {folder} has version {self.header['version']}, this opp_repl reads up to version {TEST_MAP_VERSION}")
        self.runs = self._read_json("runs.json")
        self.run_ids = list(self.runs)
        self.run_index = {run_id: index for index, run_id in enumerate(self.run_ids)}
        # the index of each run by its key (get_test_map_run_key)
        self.run_key_index = {run["key"]: index for index, run in enumerate(self.runs.values()) if run.get("key")}
        self.all = (1 << len(self.run_ids)) - 1
        self.tests = self._read_json("tests.json")
        self.run_tests = collections.defaultdict(list)
        for kind, tests in self.tests.items():
            for key, run_ids in tests.items():
                for run_id in run_ids:
                    self.run_tests[self.run_index[run_id]].append((kind, key))
        self._files = {}
        self._emitter_sets = None
        self._release_only = None
        self._system_includes = None
        self._all_files = None
        self._ned_types = None

    def _read_json(self, path):
        with open(os.path.join(self.folder, path), errors="surrogateescape") as f:
            return json.load(f)

    def get(self, path):
        """Returns the map file of the project file *path*, or None."""
        if path not in self._files:
            map_file = os.path.join(self.folder, path + ".json")
            self._files[path] = self._read_json(path + ".json") if os.path.isfile(map_file) else None
        return self._files[path]

    def get_index(self, folder):
        """Returns the ``index.json`` of a project folder ("" for the root), or None."""
        index_file = os.path.join(self.folder, folder, "index.json")
        return self._read_json(os.path.join(folder, "index.json")) if os.path.isfile(index_file) else None

    def bits(self, run_set):
        """Returns a set of runs of the map as a bit set over the run indices."""
        if run_set is None:
            return 0
        if run_set == "all":
            return self.all
        if isinstance(run_set, dict):
            bits = self.all
            for run_id in run_set["except"]:
                bits &= ~(1 << self.run_index[run_id])
            return bits
        bits = 0
        for run_id in run_set:
            bits |= 1 << self.run_index[run_id]
        return bits

    def get_system_includes(self):
        """Returns the system include table of the map (``system-includes.json``), or None for a map without it."""
        if self._system_includes is None:
            self._system_includes = self._read_json("system-includes.json") if os.path.isfile(os.path.join(self.folder, "system-includes.json")) else False
        return self._system_includes or None

    def is_included_by(self, translation_unit, name):
        """
        Returns True if ``#include <name>`` in *translation_unit* resolves to a header that the translation unit
        includes already, by the system include table (rule R6 v4), and False if the map does not show it.
        """
        table = self.get_system_includes()
        if table is None:
            return False
        from opp_repl.test.test_map.build import get_folder_prefix
        names = next((names for folder, names in table["names"].items() if translation_unit.startswith(get_folder_prefix(folder))), {})
        header = names.get(name)
        if header is None:
            return False
        if isinstance(header, str):
            # a project header, through a search folder of the project (-I.)
            return translation_unit in (self.get(header) or {}).get("included_by", [])
        bits = table["units"].get(translation_unit)
        return bits is not None and bool(int(bits, 16) >> header & 1)

    def get_release_only_blocks(self):
        """
        Returns the release-only blocks of the map (rule R-NDEBUG) as ``(blocks by name, blocks by
        included file)``, or None for a map of version 2, which does not list them.
        """
        if self._release_only is None:
            if not os.path.exists(os.path.join(self.folder, "release-only.json")):
                self._release_only = False
            else:
                by_name = collections.defaultdict(list)
                by_include = collections.defaultdict(list)
                for block in self._read_json("release-only.json")["blocks"]:
                    for name in block["names"]:
                        by_name[name].append(block)
                    for include in block["includes"]:
                        by_include[include].append(block)
                self._release_only = (by_name, by_include)
        return self._release_only or None

    def get_emitter_set(self, set_id):
        if self._emitter_sets is None:
            self._emitter_sets = self._read_json("emitter-sets.json")["sets"] if os.path.exists(os.path.join(self.folder, "emitter-sets.json")) else {}
        return self._emitter_sets.get(set_id)

    def get_all_files(self):
        """Returns all map files as ``{path: content}``, without the folder index files and the tables."""
        if self._all_files is None:
            self._all_files = {}
            for folder, _, names in os.walk(self.folder):
                for name in names:
                    if name.endswith(".json") and name != "index.json":
                        path = os.path.relpath(os.path.join(folder, name), self.folder)[:-len(".json")]
                        if path not in ("header", "runs", "tests", "emitter-sets"):
                            self._all_files[path] = self.get(path)
        return self._all_files

    def get_ned_types(self):
        """Returns ``{qualified name: bits of the runs}`` of all NED types of the map."""
        if self._ned_types is None:
            self._ned_types = {}
            for path, content in self.get_all_files().items():
                for qname, run_set in (content or {}).get("types", {}).items():
                    self._ned_types[qname] = self._ned_types.get(qname, 0) | self.bits(run_set)
        return self._ned_types

    def get_ini_file_runs(self, path):
        """Returns the bits of the runs whose ini file is *path*."""
        bits = 0
        for index, run_id in enumerate(self.run_ids):
            run = self.runs[run_id]
            # the run of an opp test has no ini file of the project
            if run["ini_file"] and os.path.normpath(os.path.join(run["working_directory"], run["ini_file"])) == path:
                bits |= 1 << index
        return bits

    def get_abnormal_runs(self):
        return sum(1 << index for index, run_id in enumerate(self.run_ids) if not self.runs[run_id].get("normal_end", True))

    def get_own_program_runs(self):
        """Returns the runs of the opp tests with their own program (``%testprog``), which have no NED types (rule N6),
        without the unsupported runs: their program started no simulation, so they read no NED file."""
        return sum(1 << index for index, run_id in enumerate(self.run_ids) if self.runs[run_id].get("own_program", False) and self.runs[run_id].get("unsupported") is None)

    def get_shortest_run(self):
        """
        Returns the bit of the run with exit code 0 that ended normally and whose tests need the least time, or
        0 for a map without one (rule R4). The time of the tests of a run is the sum of ``elapsed`` of the runs of
        all tests that hold the run, each run once, because the kind then runs these tests; a run without a time
        counts as the median time of the runs. Of the runs with the same time, it is the run with the fewest
        events. A map without times takes the run with the fewest events. A chart test holds all simulations that
        its chart reads: in the chart map of INET 20bfe3ae26, the run with the fewest events belongs to 4 charts
        with 1555 runs and 26 min, and the cheapest run to 2 charts with 1 run and 2 s.

        A run with another exit code stops early, for example at an error in the initialization, and its end has
        no event number. The run of a test with its own program is not the shortest run: its end, if any, is the
        end of one of its processes.
        """
        events = lambda index: ((self.runs[self.run_ids[index]].get("end") or {}).get("event") or 0, index)
        normal = [index for index, run_id in enumerate(self.run_ids) if self.runs[run_id].get("normal_end", True) and self.runs[run_id].get("exit_code", 0) == 0
                  and not self.runs[run_id].get("own_program", False)]
        if not normal:
            return 0
        known = [run["elapsed"] for run in self.runs.values() if run.get("elapsed") is not None]
        if not known:
            return 1 << min(normal, key=events)
        median = statistics.median(known)
        holders = collections.defaultdict(set)
        for kind, tests in self.tests.items():
            for key, run_ids in tests.items():
                for run_id in run_ids:
                    holders[run_id].add((kind, key))
        costs = {}
        def get_cost(index):
            run_id = self.run_ids[index]
            test_keys = frozenset(holders.get(run_id, ())) or run_id
            if test_keys not in costs:
                run_ids = set().union(*(self.tests[kind][key] for kind, key in test_keys)) if isinstance(test_keys, frozenset) else {run_id}
                costs[test_keys] = sum(median if self.runs.get(other, {}).get("elapsed") is None else self.runs[other]["elapsed"] for other in run_ids | {run_id})
            return costs[test_keys]
        return 1 << min(normal, key=lambda index: (get_cost(index), events(index)))

#
# the rules
#

class ProjectInfo:
    """The facts of the simulation project that the rules need."""
    def __init__(self, simulation_project):
        self.simulation_project = simulation_project
        self.name = simulation_project.get_name()
        self.root_folder = simulation_project.get_full_path(".")
        self.cpp_folders = [os.path.normpath(folder) for folder in simulation_project.cpp_folders]
        self.msg_folders = [os.path.normpath(folder) for folder in simulation_project.msg_folders]
        self.ned_folders = [os.path.normpath(folder) for folder in simulation_project.ned_folders]
        self.test_parameters = simulation_project.test_parameters or {}
        self.python_folders = [os.path.normpath(folder) for folder in simulation_project.python_folders]
        # rule H6: the CI files of the project, the workflow files, and the files that each kind names as
        # the start of its CI jobs; a kind that names them uses these files and the CI files that their
        # text names (get_ci_file_kinds)
        self.ci_files = [re.compile(pattern) for pattern in getattr(simulation_project, "ci_files", None) or []]
        self.workflow_files = [re.compile(pattern) for pattern in DEFAULT_CI_FILES]
        self.kind_ci_files = {kind: [re.compile(pattern) for pattern in parameters["test_selection"]["ci_files"]]
                              for kind, parameters in self.test_parameters.items()
                              if isinstance(parameters, dict) and "ci_files" in (parameters.get("test_selection") or {})}
        # the kinds whose tests a full run of the project decides, so that a changed CI file needs only a probe of
        # their CI jobs (test_parameters[kind]["test_selection"]["ci_probe"])
        self.ci_probe_kinds = {kind for kind, parameters in self.test_parameters.items()
                               if isinstance(parameters, dict) and (parameters.get("test_selection") or {}).get("ci_probe")}
        # a fingerprint store can be a list of files
        self.stores = {os.path.normpath(path): kind for kind, parameters in self.test_parameters.items() if isinstance(parameters, dict) and parameters.get("store")
                       for path in get_store_paths(parameters["store"])}
        # the folders of the own compiled code of the tests of a kind (rule H4): the support library
        # of the opp tests (lib_folder, else <test_folder>/lib), and the folder of a binary test
        self.test_code_folders = {}
        for kind, parameters in self.test_parameters.items():
            defaults = parameters.get("defaults", {}) if isinstance(parameters, dict) else {}
            test_folder = defaults.get("test_folder")
            if test_folder:
                folder = defaults.get("lib_folder") or (test_folder if defaults.get("executable") else os.path.join(test_folder, "lib"))
                self.test_code_folders[os.path.normpath(folder)] = kind

    def get_test_code_kind(self, path):
        """Returns the kind whose tests compile the file *path* into their support library or program (rule H4), or None."""
        name = os.path.basename(path)
        extension = os.path.splitext(path)[1]
        if extension in SOURCE_EXTENSIONS or extension in HEADER_EXTENSIONS or extension in (".msg", ".ned") or name in BUILD_FILE_NAMES:
            for folder, kind in self.test_code_folders.items():
                if path.startswith(folder + "/"):
                    return kind
        return None

    def is_below(self, path, folders):
        return any(folder in (".", "") or path == folder or path.startswith(folder + "/") for folder in folders)

    def is_ci_file(self, path):
        """Returns True for a file of the CI jobs (rule H6): a workflow file, a file of the project field ``ci_files``, or a file that a kind names."""
        patterns = self.workflow_files + self.ci_files + [pattern for patterns in self.kind_ci_files.values() for pattern in patterns]
        return any(pattern.search(path) for pattern in patterns)

    def classify(self, path):
        """Returns the input class of a file (section 5 of the plan)."""
        name = os.path.basename(path)
        extension = os.path.splitext(path)[1]
        if name in BUILD_FILE_NAMES and (os.path.dirname(path) == "" or self.is_below(path, self.cpp_folders)):
            return "build"
        if extension == ".opp":
            return "opp"
        if path in self.stores:
            return "store"
        if (extension in SOURCE_EXTENSIONS or extension in HEADER_EXTENSIONS) and self.is_below(path, self.cpp_folders):
            return "cpp"
        if extension == ".msg" and self.is_below(path, self.msg_folders):
            return "msg"
        if extension == ".ned" and self.is_below(path, self.ned_folders):
            return "ned"
        if extension == ".ini":
            return "ini"
        if extension == ".test":
            return "test"
        if extension == ".anf":
            return "anf"
        return "data"

def get_store_paths(store):
    """Returns the paths of the ``store`` of a kind of test: one path, or a list of paths."""
    return [store] if isinstance(store, str) else list(store)

def read_fingerprint_store_text(text, path):
    """Returns the entries of the text of a fingerprint store file of any format; no text is a file that does not exist."""
    return parse_fingerprint_store(text, path)[1] if text else []

def get_fingerprint_store_test_keys(entries, ingredients_list=None):
    """
    Returns ``{test key: entry without timestamp and environment}`` of the entries of a fingerprint store; the keys are
    those of ``tests.json``. Neither changes the expected value: a new timestamp or environment selects no test.
    """
    result = {}
    for entry in entries:
        if ingredients_list is not None and entry["ingredients"] not in ingredients_list:
            continue
        ini_path = os.path.normpath(os.path.join(entry["working_directory"], entry["ini_file"]))
        key = f"fingerprint:{ini_path}:{entry['config']}:#{entry['run_number']}:{entry['sim_time_limit'] or ''}:{entry['ingredients']}"
        result[key] = {name: value for name, value in entry.items() if name not in ["timestamp", "recorded_with"]}
    return result

def _read_opp_fields(text):
    node = ast.parse(text, mode="eval").body
    if not isinstance(node, ast.Call):
        raise ValueError("a .opp file holds one constructor call")
    return {keyword.arg: ast.literal_eval(keyword.value) for keyword in node.keywords}

class SideSelection:
    """The runs and tests that the changes of one diff (A..B or A..C) select."""
    def __init__(self, test_map, side):
        self.test_map = test_map
        self.side = side
        self.entries = [] # (bits, reason)
        self.tests = [] # (kind, key, reason)
        self.kinds = {} # kind -> reason: all tests of the kind
        self.unnamed_kinds = [] # reasons: all tests of each kind that does not name the files of its CI jobs (H6)
        self.probe_kinds = {} # kind -> reason: a probe of the CI jobs of the kind (H6)
        self.everything = [] # reasons: all tests
        self.files = [] # (path, status, input class, {rule: effect})
        self.header_bits = 0 # the runs of rule R4 for all changed headers
        self._file_rules = None

    def _note(self, rule, runs=0, tests=0, everything=False, kind=None):
        if self._file_rules is not None:
            note = self._file_rules.setdefault(rule, {"runs": 0, "tests": 0, "all": False, "kinds": set()})
            note["runs"] |= runs
            note["tests"] += tests
            note["all"] = note["all"] or everything
            if kind:
                note["kinds"].add(kind)

    def add(self, bits, rule, path, detail=""):
        if bits:
            self.entries.append((bits, Reason(rule, path, detail, self.side)))
            self._note(rule, runs=bits)

    def add_all(self, rule, path, detail=""):
        self.everything.append(Reason(rule, path, detail, self.side))
        self._note(rule, everything=True)

    def add_kind(self, kind, rule, path, detail=""):
        self.kinds.setdefault(kind, Reason(rule, path, detail, self.side))
        self._note(rule, kind=kind)

    def add_unnamed_kinds(self, rule, path, detail=""):
        self.unnamed_kinds.append(Reason(rule, path, detail, self.side))
        self._note(rule, kind="each kind that names no CI files")

    def add_probe(self, kind, rule, path, detail=""):
        self.probe_kinds.setdefault(kind, Reason(rule, path, detail, self.side))
        if self._file_rules is not None:
            self._file_rules.setdefault(rule, {"runs": 0, "tests": 0, "all": False, "kinds": set()}).setdefault("probes", set()).add(kind)

    def add_test(self, kind, key, rule, path, detail=""):
        self.tests.append((kind, key, Reason(rule, path, detail, self.side)))
        self._note(rule, tests=1)

    def begin_file(self, change, input_class):
        self._file_rules = {}
        self.files.append((change.path, change.status, input_class, self._file_rules))

    def end_file(self):
        self._file_rules = None

def _describe_note(note):
    if note["all"]:
        return "all tests"
    parts = []
    if note["kinds"]:
        parts.append("all " + ", ".join(sorted(note["kinds"])) + " tests")
    if note["runs"]:
        parts.append(f"{note['runs'].bit_count()} runs")
    if note["tests"]:
        parts.append(f"{note['tests']} tests")
    if note.get("headers"):
        parts.append("the runs of the changed headers")
    if note.get("probes"):
        parts.append("a probe of the " + ", ".join(sorted(note["probes"])) + " tests")
    return ", ".join(parts) or "no tests"

# the tokens after the parameter list of a function definition before its body
_FUNCTION_QUALIFIERS = {"const", "volatile", "noexcept", "override", "final", "&", "&&", "throw", "mutable"}

def _skip_braces(tokens, index):
    # returns the index of the "}" that closes the "{" at index, or None
    depth = 0
    for position in range(index, len(tokens)):
        if tokens[position][1] == "{":
            depth += 1
        elif tokens[position][1] == "}":
            depth -= 1
            if depth == 0:
                return position
    return None

def _is_function_body_start(item):
    # True if a "{" after the tokens of item starts the body of a function definition
    if not item or item[0] in ("class", "struct", "union", "enum", "typedef", "using", "namespace"):
        return False
    depth = 0
    open_index = close_index = None
    # the tokens of an operator name (operator=, operator==, operator(), operator new) are no
    # initializer and no parameter list
    operator_end = None
    if "operator" in item:
        operator_index = item.index("operator")
        operator_end = operator_index + 3 if item[operator_index + 1:operator_index + 3] == ["(", ")"] else operator_index + 1
        while operator_end < len(item) and item[operator_end] != "(":
            operator_end += 1
    for position, token in enumerate(item):
        if operator_end is not None and item.index("operator") <= position < operator_end:
            continue
        if token in ("(", "["):
            if token == "(" and depth == 0 and open_index is None:
                open_index = position
            depth += 1
        elif token in (")", "]"):
            depth -= 1
            if depth == 0 and token == ")" and close_index is None and open_index is not None:
                close_index = position
        elif depth == 0 and open_index is None and token in ("=", "class", "struct", "union", "enum"):
            return False
    if open_index is None or close_index is None or depth != 0:
        return False
    tail = item[close_index + 1:]
    if all(token in _FUNCTION_QUALIFIERS or token in ("(", ")") for token in tail):
        return True
    if tail[:2] == ["-", ">"]:
        return "=" not in tail
    if tail and tail[0] == ":" and tail[1:2] != [":"]:
        # a constructor initializer list: the body follows a ")" or the "}" of a brace initializer
        return item[-1] in (")", "}")
    return False

_IDENTIFIER_TOKEN = re.compile(r"[A-Za-z_]\w*")

def _is_macro_call(item):
    # an identifier and one balanced argument list, for example Register_Class ( X )
    if not _IDENTIFIER_TOKEN.fullmatch(item[0]) or item[1] != "(":
        return False
    depth = 0
    for position, token in enumerate(item[1:], 1):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth == 0:
                return position == len(item) - 1
    return False

def get_top_level_items(lines_tokens):
    """
    Returns the top-level items of a C++ source file as ``(kind, first line, last line, tokens)``:
    ``function`` for a function definition with a body, ``directive`` for a preprocessor line, and
    ``other`` for another declaration. A namespace and an ``extern "C"`` block are no items, but
    their contents are. Returns None if the structure is not clear (unbalanced braces).
    """
    tokens = [(line, token) for line, line_tokens in enumerate(lines_tokens, 1) for token in line_tokens if token != " "]
    items = []
    item = []
    first_line = None
    scope_depth = 0
    paren_depth = 0
    index = 0
    while index < len(tokens):
        line, token = tokens[index]
        if token == "#" and not item:
            end = index
            while end < len(tokens) and tokens[end][1] != "<eod>":
                end += 1
            items.append(("directive", line, tokens[min(end, len(tokens) - 1)][0], [token for _, token in tokens[index:end]]))
            index = end + 1
            continue
        if token == "}" and item and paren_depth == 0:
            # the end of a namespace after an item without ";", for example a macro
            items.append(("other", first_line, tokens[index - 1][0], item))
            item = []
        if not item:
            if token == "}":
                if scope_depth == 0:
                    return None
                scope_depth -= 1
                index += 1
                continue
            first_line = line
        if paren_depth == 0 and len(item) >= 3 and item[-1] == ")" and _IDENTIFIER_TOKEN.fullmatch(token) and token not in _FUNCTION_QUALIFIERS and _is_macro_call(item):
            # a macro call without ";", such as Register_Class(X), before the next declaration
            items.append(("other", first_line, tokens[index - 1][0], item))
            item = []
            first_line = line
        if token == "{" and paren_depth == 0:
            if item[:1] == ["namespace"] or (item[:1] == ["extern"] and len(item) == 2 and item[1].startswith('"')):
                scope_depth += 1
                item = []
                index += 1
                continue
            end = _skip_braces(tokens, index)
            if end is None:
                return None
            if _is_function_body_start(item):
                items.append(("function", first_line, tokens[end][0], item + [token for _, token in tokens[index:end + 1]]))
                item = []
            else:
                item += [token for _, token in tokens[index:end + 1]]
            index = end + 1
            continue
        if token in ("(", "["):
            paren_depth += 1
        elif token in (")", "]"):
            paren_depth -= 1
        if token == ";" and paren_depth == 0:
            items.append(("other", first_line, line, item + [token]))
            item = []
        else:
            item.append(token)
        index += 1
    if item:
        items.append(("other", first_line, tokens[-1][0], item))
    return items if scope_depth == 0 else None

def _get_item_function_name(tokens):
    # the name before the parameter list of a function definition
    if "operator" in tokens:
        return "operator"
    index = tokens.index("(")
    while index > 0 and tokens[index - 1] == ">":
        # the template arguments of a specialization: back to their "<"
        depth = 0
        for position in range(index - 1, -1, -1):
            if tokens[position] == ">":
                depth += 1
            elif tokens[position] == "<":
                depth -= 1
                if depth == 0:
                    index = position
                    break
        else:
            break
    return tokens[index - 1] if index > 0 else None

def _runs_without_caller(tokens):
    # a function that runs although no changed caller calls it, so that its change can change each run
    return (tokens[:3] == ["template", "<", ">"] or "operator" in tokens and any(word in tokens for word in ("new", "delete"))
            or "__attribute__" in tokens and any(word in tokens for word in ("constructor", "destructor"))
            or _get_item_function_name(tokens) == "main")

# the types of a constant whose initializer of literals needs no dynamic initialization (rule R6 v3)
_FUNDAMENTAL_TYPES = {"bool", "char", "short", "int", "long", "signed", "unsigned", "float", "double", "size_t",
                      "int8_t", "int16_t", "int32_t", "int64_t", "uint8_t", "uint16_t", "uint32_t", "uint64_t"}

def _get_constant_name(tokens):
    # the name of a constant of a source file (rule R6 v3): a constexpr variable, or a const variable of a fundamental
    # type with literals as its initializer, with one unqualified name and without extern or inline, so that it has
    # internal linkage and no dynamic initialization; None for another declaration
    if tokens[-1:] != [";"] or tokens[0] in ("template", "using", "typedef") or any(word in tokens for word in ("extern", "inline", "thread_local")):
        return None
    depth = 0
    split = None
    for position, token in enumerate(tokens[:-1]):
        if token == "{" and depth == 0 and split is None:
            split = position
        if token in ("(", "[", "{"):
            depth += 1
        elif token in (")", "]", "}"):
            depth -= 1
        elif depth == 0 and token == "," or token == "=" and depth == 0 and split is None:
            if token == ",":
                return None
            split = position
    if split is None:
        return None
    declarator = tokens[:split]
    initializer = tokens[split + 1:-1] if tokens[split] == "=" else tokens[split:-1]
    # a function declaration, a qualified name (the tokens of :: are two :), a pointer or a reference
    if any(token in ("(", ":", "*", "&") for token in declarator):
        return None
    # the name before the brackets of an array
    end = len(declarator)
    if declarator[-1:] == ["]"]:
        end = declarator.index("[")
    if end < 2 or not _IDENTIFIER_TOKEN.fullmatch(declarator[end - 1]):
        return None
    name = declarator[end - 1]
    type_tokens = declarator[:end - 1]
    if "constexpr" in type_tokens:
        return name
    is_literal = lambda token: token[:1].isdigit() or token[:1] in ("'", ".") or token in ("true", "false") or not _IDENTIFIER_TOKEN.match(token) and not token.startswith('"')
    if "const" in type_tokens and all(token in _FUNDAMENTAL_TYPES or token in ("static", "const") for token in type_tokens) and all(is_literal(token) for token in initializer):
        return name
    return None

def _is_included_already(test_map, path, tokens):
    # an #include of a header that the map shows in the translation unit already. #include <name>: the header of
    # the name in the system include table (rule R6 v4). #include "name": the first map path that ends with the
    # name, from the folder of the file up to the root (rule R6 v3)
    if len(tokens) > 4 and tokens[2] == "<" and tokens[-1] == ">":
        return test_map.is_included_by(path, "".join(tokens[3:-1]))
    if len(tokens) != 3 or not tokens[2].startswith('"'):
        return False
    name = tokens[2][1:-1]
    folder = os.path.dirname(path)
    while True:
        entry = test_map.get(os.path.normpath(os.path.join(folder, name)))
        if entry is not None:
            return path in entry.get("included_by", [])
        if not folder:
            return False
        folder = os.path.dirname(folder)

def _select_items_outside_the_bodies(selection, change, path, start, count, new_start, new_count, functions, old_tokens, new_tokens):
    """
    Rules R6 v2 to v4: a hunk of a source file outside the function bodies whose items, at both sides,
    cannot change the static initialization and change only the code of the file. These items are complete
    function definitions (v2), and (v3) a #define or an #undef that no #include follows, a constant (see
    _get_constant_name), and an added #include of a header that the translation unit includes already,
    which its include guard makes empty; v4 adds #include <...>, with the system include table of the map. A function of side A in these items selects the tests that ran it
    (R2). A new function name, a macro or a constant can change the code of the file that uses its name,
    so it also selects the tests of the functions of side A that use the name. The assumption: a name
    reaches a function of the file only as a token of its body, not through a macro of a header. Returns
    False if the rule does not apply, and then R6 applies.
    """
    old_items = get_top_level_items(old_tokens)
    new_items = get_top_level_items(new_tokens)
    if old_items is None or new_items is None:
        return False
    def overlapping(items, first, last):
        return [item for item in items if item[1] <= last and first <= item[2]]
    # a pure insertion comes after the line start
    old_overlap = overlapping(old_items, start, start + count - 1) if count else [item for item in old_items if item[1] <= start < item[2]]
    new_overlap = overlapping(new_items, new_start, new_start + new_count - 1) if new_count else [item for item in new_items if item[1] <= new_start < item[2]]
    if not old_overlap and not new_overlap:
        return False
    test_map = selection.test_map
    includes = lambda overlap: {tuple(tokens) for kind, _, _, tokens in overlap if kind == "directive" and tokens[1:2] == ["include"]}
    old_includes = includes(old_overlap)
    new_includes = includes(new_overlap)
    names = set() # the macros and the constants of the hunk
    for is_old, (kind, first, _, tokens) in [(True, item) for item in old_overlap] + [(False, item) for item in new_overlap]:
        side_items = old_items if is_old else new_items
        if kind == "function":
            if _runs_without_caller(tokens):
                return False
        elif kind == "directive" and tokens[1:2] in (["define"], ["undef"]) and len(tokens) > 2 and _IDENTIFIER_TOKEN.fullmatch(tokens[2]):
            # a macro changes the text after it, so also the text of a header that an #include after it reads
            if any(k == "directive" and t[1:2] == ["include"] and f > first for k, f, _, t in side_items):
                return False
            names.add(tokens[2])
        elif kind == "directive" and tokens[1:2] == ["include"]:
            # a removed #include, or one of a header that is new to the translation unit
            if is_old and tuple(tokens) not in new_includes:
                return False
            if not is_old and tuple(tokens) not in old_includes and not _is_included_already(test_map, path, tokens):
                return False
        elif kind == "other" and _get_constant_name(tokens):
            names.add(_get_constant_name(tokens))
        else:
            return False
    overlap = old_overlap + new_overlap
    for item in old_items + new_items:
        kind, _, _, tokens = item
        # an item outside the functions that uses a name of the hunk, for example another macro, an initializer or an #if;
        # the ## of a macro makes names that are no tokens
        if kind != "function" and item not in overlap and names.intersection(tokens):
            return False
        if names and kind == "directive" and any(tokens[i] == tokens[i + 1] == "#" for i in range(len(tokens) - 1)):
            return False
    if any(kind == "function" for kind, _, _, _ in overlap):
        bits = 0
        function_names = []
        for function in functions:
            if "runs" in function and any(first <= function["lines"][0] and function["lines"][1] <= last for _, first, last, _ in old_overlap):
                bits |= test_map.bits(function["runs"])
                function_names.append(function["name"])
        selection.add(bits, "R2", path, f"line {start}: function definitions outside the bodies: {', '.join(function_names) or 'no function that ran'}")
    old_names = {_get_item_function_name(tokens) for kind, _, _, tokens in old_overlap if kind == "function"}
    new_function_names = {_get_item_function_name(tokens) for kind, _, _, tokens in new_overlap if kind == "function"} - old_names
    for name in sorted(new_function_names | names):
        # a declaration outside the functions that uses the new function name, for example in an initializer
        if name in new_function_names and any(kind != "function" and name in tokens for kind, _, _, tokens in new_items):
            return False
        users = 0
        for function in functions:
            first, last = function["lines"]
            if "runs" in function and any(name in line_tokens for line_tokens in old_tokens[first - 1:last]):
                users |= test_map.bits(function["runs"])
        what = f"the new function {name} can change the calls" if name in new_function_names else f"the macro or constant {name} can change the code"
        selection.add(users, "R2", path, f"line {new_start}: {what} of the functions that use its name")
    return True

def _select_cpp(selection, change, project, changed_headers):
    test_map = selection.test_map
    path = change.path
    extension = os.path.splitext(path)[1]
    is_source = extension in SOURCE_EXTENSIONS
    entry = test_map.get(path) or {}
    if change.status != "modified":
        if is_source:
            selection.add_all("R7", path, f"a translation unit is {change.status}; the static initialization of each process changes")
        elif change.status == "removed":
            changed_headers[path] = "R9"
        return
    if change.hunks is None:
        if is_source:
            selection.add_all("R6", path, "a binary change")
        else:
            changed_headers[path] = "R4"
        return
    old_text = change.get_old_text() or ""
    new_text = change.get_new_text() or ""
    old_tokens = tokenize_cpp_lines(old_text)
    new_tokens = tokenize_cpp_lines(new_text)
    functions = entry.get("functions", [])
    trivial = get_trivial_hunks(old_tokens, new_tokens, change.hunks)
    for (start, count, new_start, new_count), is_trivial in zip(change.hunks, trivial):
        # rule R1, also for a hunk that moves the lines below it: their __LINE__ goes only into a failed
        # assertion and into some debug log lines, and no test checks a source line number (the INET rule
        # TR-EXPECT-NO-LINE)
        if is_trivial:
            continue
        containing = [function for function in functions if _is_inside(function["lines"], start, count)]
        compile_time = False
        for function in containing:
            if not _is_lambda(function["name"]) and _has_compile_time_body(old_tokens, function, functions):
                compile_time = True
            elif "runs" in function:
                selection.add(test_map.bits(function["runs"]), "R2", path, f"line {start}: {function['name']}")
                _select_release_only_names(selection, path, start, function)
        if not containing or compile_time:
            if is_source and not containing and _select_items_outside_the_bodies(selection, change, path, start, count, new_start, new_count, functions, old_tokens, new_tokens):
                continue
            if is_source:
                detail = "a constexpr function or a deduced return type" if containing else "outside the function bodies"
                selection.add_all("R5" if containing else "R6", path, f"line {start}: {detail}; the static initialization of each process can change")
            else:
                changed_headers.setdefault(path, "R5" if containing else "R4")

def _select_test_code(selection, change, project, input_class):
    test_map = selection.test_map
    # rule H4: the support library of the tests of a kind, or the program of a binary test
    kind = project.get_test_code_kind(change.path)
    if kind:
        selection.add_kind(kind, "H4", change.path, f"the {kind} tests compile the file")
    # rule E6: a .test file holds the code and the expected output of its opp test
    if input_class == "test":
        for test_kind, tests in test_map.tests.items():
            key = f"{test_kind}:{change.path}"
            if key in tests:
                selection.add_test(test_kind, key, "E6", change.path, "the file of the test changed")
    # rule H3: an analysis file holds the charts of its chart tests and their scripts
    if input_class == "anf":
        prefix = f"chart:{change.path}:"
        for key in test_map.tests.get("chart", {}):
            if key.startswith(prefix):
                selection.add_test("chart", key, "H3", change.path, "the analysis file of the chart changed")
    # rule H2: the Python code of the project draws the charts and runs the validation tests
    if project.is_below(change.path, project.python_folders):
        for kind in ("chart", "validation"):
            selection.add_kind(kind, "H2", change.path, "the Python code of the project")
    # the own code of a test includes the file; a C++ file of the project gets this from rule R4
    if input_class != "cpp":
        test_runs = (test_map.get(change.path) or {}).get("test_runs")
        if test_runs:
            selection.add(test_map.bits(test_runs), "R4", change.path, "the own code of a test includes the file")

def _describe_block(block):
    return f"the release-only block {block['path']}:{block['lines'][0]}"

def _select_release_only_names(selection, path, start, function):
    # rule R-NDEBUG: a release-only block names the changed function, so a release build can run it
    # also where the map does not record it
    release_only = selection.test_map.get_release_only_blocks()
    if release_only:
        for block in release_only[0].get(get_simple_function_name(function["name"]), []):
            selection.add(selection.test_map.bits(block["runs"]), "R-NDEBUG", path, f"line {start}: {function['name']} is named in {_describe_block(block)}")

def _select_release_only_includes(selection, change):
    # rule R-NDEBUG: a release-only block includes the changed file, which the coverage build does not compile
    release_only = selection.test_map.get_release_only_blocks()
    if release_only:
        for block in release_only[1].get(change.path, []):
            selection.add(selection.test_map.bits(block["runs"]), "R-NDEBUG", change.path, f"{_describe_block(block)} includes the file")

CONSTRUCTOR_OR_DESTRUCTOR = ("C1", "C2", "C3", "D0", "D1", "D2")

def is_constructor_or_destructor(name):
    """
    True if *name*, the Itanium-mangled name of a function, perhaps after the prefix ``<file>:`` of an
    internal name, is a constructor or a destructor: a component C1, C2, C3, D0, D1 or D2 of its nested
    name. The writer of a map marks such a function with ``constructor_or_destructor``; a map from a
    machine without a demangler, before opp_repl had the fallback to ``c++filt``, has the mangled names.
    """
    start = name.find("_ZN")
    if start < 0:
        return False
    i, depth = start + 3, 0
    while i < len(name) and name[i] in "rVKRO":
        i += 1
    while i < len(name):
        c = name[i]
        if c.isdigit():
            j = i
            while j < len(name) and name[j].isdigit():
                j += 1
            i = j + int(name[i:j])
        elif depth == 0 and name.startswith(CONSTRUCTOR_OR_DESTRUCTOR, i) and name[i + 2:i + 3] in ("E", "I", "B"):
            return True
        elif c == "S":
            # a substitution: St, Sa, Sb, Ss, Si, So, Sd, or S<seq-id>_
            if name[i + 1:i + 2] in ("t", "a", "b", "s", "i", "o", "d"):
                i += 2
            else:
                j = name.find("_", i + 1)
                i = j + 1 if j > 0 else len(name)
        elif c == "I" or (c == "N" and depth > 0):
            # template arguments, or a nested name inside them, end with E
            depth += 1
            i += 1
        elif c == "L" and depth > 0:
            # a literal of a template argument: its value is not a length
            j = name.find("E", i + 1)
            i = j + 1 if j > 0 else len(name)
        elif c == "E":
            if depth == 0:
                return False
            depth -= 1
            i += 1
        else:
            i += 1
    return False

def _select_changed_headers(selection, changed_headers):
    """
    Rule R4: a header changed outside the function bodies. Under the one-definition rule, a function
    can change only if each translation unit that emits it includes a changed header: a translation
    unit without one has the same text at both sides, so its copy of the function, and so all copies,
    stay the same.

    A constructor or a destructor that every run of the map uses belongs to a static object, which each
    simulation makes when the library loads, for example a class descriptor, a registered serializer or
    a singleton. Its change can change a run only through the state of that object, which the run reads
    with another function that this rule still sees, so the rule does not select all runs for it. A run
    that did not end normally can have no records, for example a packetdrill test or a crash, and rule
    4.3 selects it anyway, so "every run" means every run that ended normally. The shortest run (the run
    whose tests need the least time, see ``TestMap.get_shortest_run``) tests these functions, so a crash
    in them is still found. The assumption fails for such
    a constructor that writes a value of the changed header into a registry of another translation unit;
    the checks V4 and V5 measure the misses.
    """
    test_map = selection.test_map
    includers = set()
    for header in changed_headers:
        includers.update((test_map.get(header) or {}).get("included_by", []))
        # the own code of a test (an opp test or a binary test) that includes the header
        test_runs = (test_map.get(header) or {}).get("test_runs")
        if test_runs:
            bits = test_map.bits(test_runs)
            selection.add(bits, changed_headers[header], header, "the own code of a test includes the header")
            selection.header_bits |= bits
    description = ", ".join(sorted(changed_headers)[:3]) + (f" and {len(changed_headers) - 3} more" if len(changed_headers) > 3 else "")
    rule = "R4" if "R4" in changed_headers.values() else sorted(set(changed_headers.values()))[0]
    static_objects = 0 # the constructors and destructors that every run uses, which the shortest run tests
    abnormal = test_map.get_abnormal_runs()
    for path, content in test_map.get_all_files().items():
        if not content or not content.get("functions"):
            continue
        is_source = os.path.splitext(path)[1] in SOURCE_EXTENSIONS
        bits = 0
        count = 0
        for function in content["functions"]:
            if "runs" not in function:
                continue
            units = function.get("tus")
            if units is None:
                emitters = [path] if is_source else []
            elif isinstance(units, list):
                emitters = units
            elif units.get("set") is not None and test_map.get_emitter_set(units["set"]) is not None:
                emitters = test_map.get_emitter_set(units["set"])
            else:
                # a map of version 1 has only the number of emitters: more emitters than includers
                # means that one emitter does not include a changed header
                if units["count"] > len(includers):
                    continue
                emitters = []
            if all(emitter in includers for emitter in emitters):
                if (test_map.bits(function["runs"]) | abnormal) == test_map.all and (function.get("constructor_or_destructor") or is_constructor_or_destructor(function.get("name") or "")):
                    static_objects += 1
                    continue
                bits |= test_map.bits(function["runs"])
                count += 1
        selection.add(bits, rule, description, f"{count} function(s) of {path}")
        selection.header_bits |= bits
    if static_objects:
        bits = test_map.get_shortest_run()
        selection.add(bits, rule, description, f"{static_objects} constructor(s) or destructor(s) that every run uses: the shortest run tests them")
        selection.header_bits |= bits

def _select_ned(selection, changes, project):
    test_map = selection.test_map
    omnetpp_project = project.simulation_project.get_omnetpp_project()
    old_types, _ = read_ned_declared_types({change.path: change.get_old_text() or "" for change in changes if change.status != "added"}, omnetpp_project)
    new_packages = {}
    new_types, new_errors = read_ned_declared_types({change.path: change.get_new_text() or "" for change in changes if change.status != "removed"}, omnetpp_project, new_packages)
    for change in changes:
        selection.begin_file(change, "ned")
        path = change.path
        if path in new_errors:
            selection.add_all("N4", path, f"the NED file does not load: {new_errors[path]}")
        elif path in new_packages:
            expected = get_expected_ned_package(path, project.ned_folders, change.new_side)
            if expected is not None and new_packages[path] != expected:
                selection.add_all("N4", path, f"the declared package {new_packages[path]!r} is not the expected package {expected!r}")
        entry = test_map.get(path) or {}
        bits = 0
        for run_set in entry.get("types", {}).values():
            bits |= test_map.bits(run_set)
        selection.add(bits, "N1", path, "a type of the file changed")
        # the runs of the tests with their own program have no NED types, so each changed NED file selects them
        selection.add(test_map.get_own_program_runs(), "N6", path, "the run of a test with its own program (%testprog) has no NED types")
        before = old_types.get(path, set())
        after = new_types.get(path, set())
        added = after - before
        simple_names = {qname.rsplit(".", 1)[-1] for qname in added}
        if os.path.basename(path) == "package.ned":
            # the package of each file below the folder can change
            folder = os.path.dirname(path)
            if folder in project.ned_folders and _read_ned_package(change.get_old_text()) != _read_ned_package(change.get_new_text()):
                selection.add_all("N4", path, "the root package of a NED folder changed, so the other files do not declare the expected package")
            bits = 0
            for other_path, content in test_map.get_all_files().items():
                if other_path.endswith(".ned") and (folder == "" or other_path.startswith(folder + "/")):
                    for qname, run_set in (content or {}).get("types", {}).items():
                        bits |= test_map.bits(run_set)
                        simple_names.add(qname.rsplit(".", 1)[-1])
            selection.add(bits, "N3", path, "a type of the package changed")
        if simple_names:
            bits = 0
            for qname, type_bits in test_map.get_ned_types().items():
                if qname.rsplit(".", 1)[-1] in simple_names:
                    bits |= type_bits
            selection.add(bits, "N2", path, "a type with the same simple name as a new type: " + ", ".join(sorted(simple_names)[:5]))
        if added:
            _check_ned_duplicates(selection, change, added, project)
        _select_data(selection, change)
        selection.end_file()

def _check_ned_duplicates(selection, change, added, project):
    # rule N4: a new type that another NED file also declares stops the loading of all NED files
    side = change.new_side
    candidates = set()
    for simple_name in {qname.rsplit(".", 1)[-1] for qname in added}:
        candidates.update(file for file in side.grep(_NED_DECLARATION.format(re.escape(simple_name)), project.ned_folders) if file != change.path)
    if not candidates:
        return
    types, _ = read_ned_declared_types({file: side.read(file) or "" for file in sorted(candidates)}, project.simulation_project.get_omnetpp_project())
    for file, qnames in types.items():
        duplicates = qnames & added
        if duplicates:
            selection.add_all("N4", change.path, f"{', '.join(sorted(duplicates))} is also declared in {file}")

def _select_ini(selection, change, project):
    test_map = selection.test_map
    path = change.path
    entry = test_map.get(path) or {}
    main_bits = test_map.get_ini_file_runs(path)
    old_sections, _ = read_ini_sections(change.get_old_text() or "")
    new_sections, new_error = read_ini_sections(change.get_new_text() or "")
    if change.status == "removed" or new_error:
        selection.add(main_bits, "I3", path, "the file is removed" if change.status == "removed" else f"the file does not parse: {new_error}")
    else:
        changed = [name for name in sorted(set(old_sections) | set(new_sections)) if old_sections.get(name) != new_sections.get(name)]
        iteration = []
        for name in changed:
            before = collections.Counter(old_sections.get(name, []))
            after = collections.Counter(new_sections.get(name, []))
            if any(_is_iteration_entry(item) for item in (before - after) + (after - before)):
                iteration.append(name)
        if iteration:
            selection.add(main_bits, "I3", path, "the runs of a config can change: " + ", ".join(iteration[:3]))
        else:
            for name in changed:
                selection.add(test_map.bits(entry.get("sections", {}).get(name)), "I1", path, name)
    # rule I2 (v1): the runs that include the file read it as data
    data_bits = 0
    for run_set in entry.get("data", {}).values():
        data_bits |= test_map.bits(run_set)
    selection.add(data_bits & ~main_bits, "I2", path, "an ini file that the run includes")

def _select_data(selection, change, include_file=True):
    # rules F1 and F2
    test_map = selection.test_map
    path = change.path
    if include_file:
        bits = 0
        for run_set in (test_map.get(path) or {}).get("data", {}).values():
            bits |= test_map.bits(run_set)
        selection.add(bits, "F1", path, "the run used the file")
    if change.status != "modified":
        folder = os.path.dirname(path)
        while True:
            bits = 0
            for run_set in (test_map.get(folder) or {}).get("data", {}).values() if folder else []:
                bits |= test_map.bits(run_set)
            selection.add(bits, "F1", folder, f"the run looked up the folder of a {change.status} file")
            index = test_map.get_index(folder) or {}
            selection.add(test_map.bits(index.get("listed")), "F2", folder or ".", f"the run listed the folder of a {change.status} file")
            if not folder:
                break
            folder = os.path.dirname(folder)

def _select_store(selection, change, project, kind):
    # rule E1: the tests whose stored entry changed
    if kind != "fingerprint":
        selection.add_kind(kind, "E4", change.path, "the expected results changed")
        return
    try:
        old_entries = read_fingerprint_store_text(change.get_old_text(), change.path)
        new_entries = read_fingerprint_store_text(change.get_new_text(), change.path)
    except FingerprintStoreError as e:
        selection.add_kind(kind, "E1", change.path, f"the store does not parse: {e}")
        return
    old_keys = get_fingerprint_store_test_keys(old_entries)
    for key, entry in get_fingerprint_store_test_keys(new_entries).items():
        if old_keys.get(key) != entry:
            selection.add_test(kind, key, "E1", change.path, "a new entry" if key not in old_keys else "the entry changed")

def _select_opp(selection, change, project):
    # rules R11 and E5: a field of the project changed
    try:
        before = _read_opp_fields(change.get_old_text()) if change.get_old_text() else {}
        after = _read_opp_fields(change.get_new_text()) if change.get_new_text() else {}
    except (ValueError, SyntaxError) as e:
        selection.add_all("R11", change.path, f"the file does not parse: {e}")
        return
    if before.get("name", project.name) != project.name and after.get("name", project.name) != project.name:
        return
    changed = {name for name in set(before) | set(after) if before.get(name) != after.get(name)}
    others = changed - HARMLESS_PROJECT_FIELDS - {"test_parameters"}
    if others:
        selection.add_all("R11", change.path, "changed fields: " + ", ".join(sorted(others)))
    if "test_parameters" in changed:
        before_parameters = before.get("test_parameters") or {}
        after_parameters = after.get("test_parameters") or {}
        def without_harmless(parameters):
            parameters = parameters or {}
            return {name: value for name, value in parameters.items() if name not in HARMLESS_TEST_PARAMETERS} if isinstance(parameters, dict) else parameters
        for kind in sorted(set(before_parameters) | set(after_parameters)):
            old, new = without_harmless(before_parameters.get(kind)), without_harmless(after_parameters.get(kind))
            if kind not in NON_TEST_KINDS and old != new:
                if not _select_baseline_pin(selection, change, project, kind, old, new):
                    selection.add_kind(kind, "E5", change.path, f"the test parameters of {kind} changed")

# the baseline file of a statistical test: <working directory>/<ini file>-<config>-#<run>.sca
_STATISTICAL_BASELINE_FILE = re.compile(r"(.*\.ini)-(.*)-#(\d+)\.sca")

def _select_baseline_pin(selection, change, project, kind, before, after):
    # rules E2 and E3: only the pin of the statistical or chart baseline moved; returns False if the rule does not apply
    old_baseline, new_baseline = before.get("baseline") or {}, after.get("baseline") or {}
    if kind not in ("statistical", "chart") or not old_baseline.get("ref") or not new_baseline.get("ref"):
        return False
    rule = "E2" if kind == "statistical" else "E3"
    def without(parameters, name):
        return {key: value for key, value in parameters.items() if key != name}
    if without(before, "baseline") != without(after, "baseline") or without(old_baseline, "ref") != without(new_baseline, "ref"):
        return False
    folder = os.path.join(project.root_folder, new_baseline.get("folder", "."))
    _select_changed_baseline_files(selection, kind, rule, change.path, folder, new_baseline.get("folder"), old_baseline["ref"], new_baseline["ref"])
    return True

def _select_changed_baseline_files(selection, kind, rule, path, folder, folder_name, old_commit, new_commit):
    # rules E2 and E3: the tests whose baseline file differs between two commits of the checkout of the
    # baseline repository; all tests of the kind if the checkout does not have both commits
    if not os.path.isdir(folder) or not is_commit(folder, old_commit) or not is_commit(folder, new_commit):
        selection.add_kind(kind, rule, path, f"the baseline moved from {old_commit[:10]} to {new_commit[:10]}, and the checkout {folder_name} does not have both commits")
        return
    names = _git(folder, "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", old_commit, new_commit, "--").stdout.splitlines()
    # the rule shows for the file also when no test of the map has a changed baseline file
    selection._note(rule)
    if kind == "chart":
        # the chart images of <folder>/doc/media of the project are <folder>/doc/ of the media repository
        changed_folders = {}
        for name in names:
            if "/doc/" in name:
                changed_folders.setdefault(name[:name.index("/doc/")], name)
        for key in selection.test_map.tests.get(kind, {}):
            analysis_file = key[len("chart:"):].rsplit(":", 1)[0]
            name = changed_folders.get(os.path.dirname(analysis_file))
            if name:
                selection.add_test(kind, key, rule, path, f"the baseline file {name} of its folder changed")
        return
    # the key of a test without its sim time limit -> the changed baseline file
    changed = {}
    for name in names:
        match = _STATISTICAL_BASELINE_FILE.fullmatch(os.path.basename(name))
        if match:
            ini_path = os.path.normpath(os.path.join(os.path.dirname(name), match.group(1)))
            changed[f"{kind}:{ini_path}:{match.group(2)}:#{match.group(3)}:"] = name
    for key in selection.test_map.tests.get(kind, {}):
        name = changed.get(key[:key.rindex(":") + 1])
        if name:
            selection.add_test(kind, key, rule, path, f"the baseline file {name} changed")

def select_baseline_trailers(selection, project, start, end):
    """
    Rules E2 and E3 for a baseline entry of the trailer form. A commit names its baseline in a trailer
    of its message, so the baseline moves without a change of a file. The rule compares the baselines
    of the two ends of the diff of *selection*, the commits *start* and *end*, as
    :py:func:`opp_repl.test.baseline.resolve_test_baseline` finds them without a fetch, and selects the
    tests whose baseline file differs. If a baseline is not known, for example because the checkout does
    not have a pin, all tests of the kind are selected.
    """
    from opp_repl.test.baseline import resolve_test_baseline
    for kind, rule in (("statistical", "E2"), ("chart", "E3")):
        baseline = (project.test_parameters.get(kind) or {}).get("baseline") or {}
        if not baseline.get("trailer") or kind not in selection.test_map.tests:
            continue
        try:
            old = resolve_test_baseline(kind, simulation_project=project.simulation_project, project_commit=start, fetch=False)
            new = resolve_test_baseline(kind, simulation_project=project.simulation_project, project_commit=end, fetch=False)
        except Exception as e:
            selection.add_kind(kind, rule, None, f"the {kind} baseline of {start[:10]} or of {end[:10]} is not known: {e}")
            continue
        if old.commit != new.commit:
            # the place is the commit whose trailer gives the new baseline, else a mark moved it
            path = f"{baseline['trailer']} of {new.cause[:10]}" if new.cause else f"the mark of {new.marked[:10] if new.marked else end[:10]}"
            folder = project.simulation_project.get_full_path(baseline.get("folder") or ".")
            _select_changed_baseline_files(selection, kind, rule, path, folder, baseline.get("folder"), old.commit, new.commit)

def _name_pattern(name):
    # a name in the text of a CI file: the path or the name of a file, which no other character of a path continues
    return re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])")

def get_ci_file_kinds(project, side, paths=()):
    """
    Returns ``{path: set of kinds}`` for the CI files at *side* and the CI files of *paths*, for example the
    changed ones (rule H6 by use). A kind uses the files that it names in
    ``test_parameters[kind]["test_selection"]["ci_files"]``, the CI files that their text names, and again the
    CI files that the text of each such file names. A text names a file by its path from the root, an action
    (``action.yml`` or ``action.yaml``) also by its folder, and a file of the same folder also by its name. A line
    that starts with ``#`` is a comment of YAML, of the shell or of Python, and names no file. A CI file that no
    kind uses is not in the result.
    """
    files = sorted({path for path in side.list_files(".") if project.is_ci_file(path)} | {path for path in paths if project.is_ci_file(path)})
    path_patterns = {path: [_name_pattern(name) for name in [path] + ([os.path.dirname(path)] if os.path.basename(path) in ("action.yml", "action.yaml") else [])]
                     for path in files}
    name_patterns = {path: _name_pattern(os.path.basename(path)) for path in files}
    named = {}
    def get_named(path):
        if path not in named:
            text = "\n".join(line for line in (side.read(path) or "").splitlines() if not line.lstrip().startswith("#"))
            folder = os.path.dirname(path)
            named[path] = {other for other in files if other != path and (any(pattern.search(text) for pattern in path_patterns[other])
                                                                         or (os.path.dirname(other) == folder and name_patterns[other].search(text)))}
        return named[path]
    result = collections.defaultdict(set)
    for kind, patterns in project.kind_ci_files.items():
        used = {path for path in files if any(pattern.search(path) for pattern in patterns)}
        queue = sorted(used)
        while queue:
            for other in sorted(get_named(queue.pop()) - used):
                used.add(other)
                queue.append(other)
        for path in used:
            result[path].add(kind)
    return dict(result)

def _select_ci_file(selection, change, project, ci_file_kinds):
    # rule H6: the CI jobs build and run the tests with this file
    if not project.kind_ci_files:
        selection.add_all("H6", change.path, "a file that the CI jobs run")
        return
    # rule H6 by use: all tests of each kind whose CI jobs use the file, or a probe of them, and all tests of each kind
    # that does not name the files of its CI jobs
    for kind in sorted(ci_file_kinds.get(change.path, ())):
        if kind in project.ci_probe_kinds:
            selection.add_probe(kind, "H6", change.path, f"a file that the CI jobs of the {kind} tests use, so a probe of them")
        else:
            selection.add_kind(kind, "H6", change.path, f"a file that the CI jobs of the {kind} tests use")
    selection.add_unnamed_kinds("H6", change.path, "a CI file, and the kind names no CI files")

def select_side(test_map, project, file_changes, side, target_side=None):
    """
    Applies the rules of section 5 of the plan to the changes of one diff, and returns a :py:class:`SideSelection`.
    The CI files of *target_side* (default: the working tree) give the kinds that use a changed CI file (rule H6).
    """
    selection = SideSelection(test_map, side)
    changed_headers = {}
    ned_changes = []
    ci_paths = [change.path for change in file_changes if project.is_ci_file(change.path)]
    ci_file_kinds = get_ci_file_kinds(project, target_side or Side(project.root_folder, WORKTREE), ci_paths) if ci_paths and project.kind_ci_files else {}
    for change in file_changes:
        input_class = project.classify(change.path)
        if input_class == "ned":
            ned_changes.append(change)
            continue
        selection.begin_file(change, input_class)
        if project.is_ci_file(change.path):
            _select_ci_file(selection, change, project, ci_file_kinds)
        _select_release_only_includes(selection, change)
        _select_test_code(selection, change, project, input_class)
        if input_class == "build":
            selection.add_all("R11", change.path, "a build file")
        elif input_class == "opp":
            _select_opp(selection, change, project)
        elif input_class == "store":
            _select_store(selection, change, project, project.stores[change.path])
        elif input_class == "cpp":
            _select_cpp(selection, change, project, changed_headers)
        elif input_class == "msg":
            if change.status != "modified":
                selection.add_all("R7", change.path, f"a message file is {change.status}, so a translation unit is too")
            else:
                # rule R10 (v1): the generated files change
                changed_headers[os.path.splitext(change.path)[0] + "_m.h"] = "R10"
        elif input_class == "ini":
            _select_ini(selection, change, project)
        _select_data(selection, change, include_file=input_class != "ini")
        selection.end_file()
    if ned_changes:
        _select_ned(selection, ned_changes, project)
    if changed_headers:
        _select_changed_headers(selection, changed_headers)
        for path, status, input_class, rules in selection.files:
            rule = changed_headers.get(path) or changed_headers.get(os.path.splitext(path)[0] + "_m.h") if input_class == "msg" else changed_headers.get(path)
            if rule:
                rules.setdefault(rule, {"runs": 0, "tests": 0, "all": False, "kinds": set()})["headers"] = True
    # the v1 rule of the kinds without records: a file of these classes, or a file that a run used,
    # whose own rules select something
    for path, status, input_class, rules in selection.files:
        if (input_class in FEATURE_INPUT_CLASSES and rules) or (input_class == "data" and set(rules) & {"F1", "F2"}):
            for kind in KIND_LEVEL_KINDS:
                selection.add_kind(kind, "V1", path, f"a {input_class} file with the rules {', '.join(sorted(rules))}")
    return selection

#
# the environment
#

def _get_changed_harness_files(folder, commit):
    """Returns the files of a git checkout that differ from *commit* and can change the outcome of a test, or None if the commit is unknown."""
    if not commit or not is_commit(folder, commit):
        return None
    top_folder = _git(folder, "rev-parse", "--show-toplevel").stdout.strip()
    changed = set(_git(top_folder, "diff", "--name-only", commit, "--").stdout.split())
    changed.update(line[3:] for line in _git(top_folder, "status", "--porcelain", "--untracked-files=normal").stdout.splitlines() if line.startswith("?? "))
    return sorted(path for path in changed if not HARMLESS_HARNESS_FILES.search(path))

def get_environment_differences(test_map, simulation_project):
    """Returns the differences between the environment of the map and this one (section 4.3 of the plan): each one selects all tests."""
    from opp_repl.test.test_map.writer import get_test_map_header
    header = test_map.header
    current = get_test_map_header(simulation_project)
    differences = []
    if header.get("changed_files"):
        differences.append(Reason("4.3", None, "the map comes from a tree with changes", None))
    opp_repl_folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if header.get("opp_repl_changed_files"):
        differences.append(Reason("H1", None, "the map comes from an opp_repl with changes", None))
    elif header.get("opp_repl_version") != current.get("opp_repl_version"):
        changed = _get_changed_harness_files(opp_repl_folder, header.get("opp_repl_version"))
        if changed is None:
            differences.append(Reason("H1", None, f"the opp_repl commit of the map, {header.get('opp_repl_version')}, is not in this opp_repl repository", None))
        elif changed:
            differences.append(Reason("H1", None, f"opp_repl differs from the map: {', '.join(changed[:5])}" + (f" and {len(changed) - 5} more files" if len(changed) > 5 else ""), None))
    omnetpp_project = simulation_project.get_omnetpp_project()
    if header.get("omnetpp_commit") != current.get("omnetpp_commit") and omnetpp_project.has_root_path():
        changed = _get_changed_harness_files(omnetpp_project.get_root_path(), header.get("omnetpp_commit"))
        if changed is None:
            differences.append(Reason("H5", None, f"the omnetpp commit of the map, {header.get('omnetpp_commit')}, is not in this omnetpp repository", None))
        elif changed:
            differences.append(Reason("H5", None, f"omnetpp differs from the map: {', '.join(changed[:5])}" + (f" and {len(changed) - 5} more files" if len(changed) > 5 else ""), None))
    if header.get("compiler") != current.get("compiler"):
        differences.append(Reason("4.3", None, f"the compiler differs from the map: {current.get('compiler')} instead of {header.get('compiler')}", None))
    if header.get("enabled_features") != current.get("enabled_features"):
        before = set(header.get("enabled_features") or [])
        after = set(current.get("enabled_features") or [])
        differences.append(Reason("4.3", None, f"the features differ from the map: enabled {sorted(after - before)[:5]}, disabled {sorted(before - after)[:5]}", None))
    return differences

#
# the selection
#

class KindSelection:
    """The selection of one kind of test."""
    def __init__(self, kind, tests=None, everything=None):
        self.kind = kind
        self.tests = tests # the test keys at C, or None if they are not known
        self.everything = everything # the reason if all tests are selected
        self.selected = {} # test key -> reasons, for the tests of the map
        self.probe = None # the reason of a probe of the CI jobs (rule H6), if the selection has one

class TestSelection:
    """
    The result of :py:func:`select_tests`: for each kind of test, the selected tests and the reasons.
    A test is selected if the rules select it, if all tests of its kind are selected, or if the map
    does not know it.
    """
    def __init__(self, test_map, changes, map_folder, sides, environment, kinds):
        self.test_map = test_map
        self.changes = changes
        self.map_folder = map_folder
        self.sides = sides
        self.environment = environment
        self.kinds = kinds
        # the number of commits from the map commit to the base, or None if the map commit is not an ancestor
        self.age = None
        # the reasons of each run index of the map, and the reasons that select all runs (get_run_reasons)
        self.run_reasons = {}
        self.run_everything = []

    def get_run_reasons(self, run_key):
        """
        Returns the reasons why the run of the map with the key *run_key* (see
        :py:func:`opp_repl.test.test_map.record.get_test_map_run_key`) can give another result at C than at B:
        a reason that selects all runs, a reason for a key that the map does not hold, or the reasons of the
        rules that select the run. Returns an empty list if the run gives the same result. The rules of the
        test harness do not select a run: the expected results and the baselines (E1 to E6), the test code
        and the Python code of the project (H2 to H4), and the CI files (H6).
        """
        if self.run_everything:
            return [self.run_everything[0]]
        index = self.test_map.run_key_index.get(run_key)
        if index is None:
            return [Reason("4.3", None, "the run is not in the map", None)]
        return self.run_reasons.get(index, [])

    def get_kind(self, kind):
        return self.kinds.get(kind) or KindSelection(kind, everything=Reason("4.3", None, f"the map has no {kind} tests", None))

    def get_reasons(self, kind, key):
        """Returns the reasons why a test is selected; an empty list if it is not selected."""
        kind_selection = self.get_kind(kind)
        if kind_selection.everything:
            return [kind_selection.everything]
        if kind in KIND_LEVEL_KINDS:
            return []
        if key not in self.test_map.tests.get(kind, {}):
            return [Reason("4.3", None, "the test is not in the map", None)]
        return kind_selection.selected.get(key, [])

    def is_selected(self, kind, key):
        return bool(self.get_reasons(kind, key))

    def get_age_cost(self, kind):
        """
        Returns the number of selected tests that only the changes from the map commit to the base
        select (the side A..B): the cost of the age of the map (decision D5).
        """
        tests = self.get_selected_tests(kind)
        if tests is None:
            tests = list(self.get_kind(kind).selected)
        return sum(1 for key in tests if all(reason.side == "A..B" for reason in self.get_reasons(kind, key)))

    def get_selected_tests(self, kind):
        """Returns the selected test keys at C, or None if the tests at C are not known."""
        kind_selection = self.get_kind(kind)
        if kind_selection.tests is None:
            return None
        return [key for key in kind_selection.tests if self.is_selected(kind, key)]

    def to_dict(self, split_count=None):
        result = {"map": self.map_folder, "map_commit": self.test_map.header.get("commit"), "map_age": self.age, "changes": self.changes.describe(),
                  "environment": [str(reason) for reason in self.environment], "kinds": {}}
        for kind, kind_selection in self.kinds.items():
            selected = self.get_selected_tests(kind)
            result["kinds"][kind] = {"all": str(kind_selection.everything) if kind_selection.everything else None,
                                     "tests": len(kind_selection.tests) if kind_selection.tests is not None else None,
                                     "selected": {key: [str(reason) for reason in self.get_reasons(kind, key)] for key in (selected or [])},
                                     "probe": str(kind_selection.probe) if kind_selection.probe else None}
            if split_count and selected is not None:
                splits = get_split_summary(split_count, self.test_map, kind, selected)
                if splits:
                    result["kinds"][kind]["splits"] = splits
        return result

# the files that define the tests of a kind of simulations: the configs, the charts and the test parameters
TEST_DEFINITION_FILES = re.compile(r"\.(ini|anf|opp)$")

def _get_test_universe(kind, project, target_side, test_map=None, changed_paths=()):
    # the tests of a kind at C, also the new ones, without a build (rule T8 of INET): the fingerprint
    # tests from the store, the opp tests from their .test files, a binary test from its folder, and
    # the tests of the map for a kind of simulations while no file that defines its tests changed since
    # the map; None for a kind whose tests need the build to list the configs of the simulations
    if kind == "fingerprint":
        parameters = project.test_parameters.get("fingerprint", {})
        store = parameters.get("store")
        if not store:
            return None
        entries = []
        for path in get_store_paths(store):
            # a file that does not exist at C holds no test
            try:
                entries += read_fingerprint_store_text(target_side.read(os.path.normpath(path)), path)
            except FingerprintStoreError:
                return None
        return list(get_fingerprint_store_test_keys(entries, parameters.get("defaults", {}).get("ingredients_list")))
    defaults = project.test_parameters.get(kind, {}).get("defaults", {})
    test_folder = defaults.get("test_folder")
    if test_folder:
        test_folder = os.path.normpath(test_folder)
        if defaults.get("executable"):
            # a binary test is one test, if its folder exists at C
            return [f"{kind}:{test_folder}"] if target_side.list_files(test_folder) else []
        # the .test files below the test folder, not in a work folder below it (get_opp_test_tasks)
        return [f"{kind}:{path}" for path in target_side.list_files(test_folder)
                if path.endswith(".test") and "work" not in os.path.relpath(os.path.dirname(path), test_folder).split("/")]
    if test_map is not None and kind in test_map.tests and kind not in KIND_LEVEL_KINDS \
            and not any(TEST_DEFINITION_FILES.search(path) for path in changed_paths):
        # without a change of an ini, anf or opp file, a test of the map is a test at C, and no test is new
        return list(test_map.tests[kind])
    return None

# a map that is older gives a warning (decision D5): each push run makes a map (D11)
MAX_TEST_MAP_AGE_DAYS = 2

def _warn_about_an_old_map(test_map):
    date = test_map.header.get("date")
    if date:
        import datetime
        age = datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.strptime(date, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        if age > datetime.timedelta(days=MAX_TEST_MAP_AGE_DAYS):
            _logger.warning(f"The test map is {age.days} days old; each push run makes a map, so a newer map can exist, and an old map selects more tests")

def _add_sample(kind_selection, test_map, sample, seed):
    # check V5 of an update of the map: random tests that the selection does not give (at C, if the
    # tests at C are known), one test after the other, until the time of their runs (``elapsed``)
    # reaches the part *sample* of the time of the runs that no selected test has; then also each
    # other such test whose runs are all in the sample. A test whose new runs need more time than the
    # rest of the part does not go into the sample, also not as the first test: a chart test has up
    # to 2168 runs and 47 min, and a sample of 5% of the runs took 100 min of the 358 min of the chart
    # map (median of 300 seeds). A run without a time counts as the median time of the runs. A map
    # without times counts the runs, and there a test with more runs than the rest of the part goes
    # into the sample only as the first test, so the sample stays near the part.
    if not 0 < sample <= 1:
        raise Exception(f"The sample {sample} is not more than 0 and at most 1")
    kind = kind_selection.kind
    tests_at_target = set(kind_selection.tests) if kind_selection.tests is not None else None
    test_runs = {key: set(run_ids) for key, run_ids in test_map.tests.get(kind, {}).items() if tests_at_target is None or key in tests_at_target}
    selected_runs = set().union(*(runs for key, runs in test_runs.items() if key in kind_selection.selected))
    candidates = sorted(key for key, runs in test_runs.items() if key not in kind_selection.selected and runs - selected_runs)
    candidate_runs = set().union(*(test_runs[key] for key in candidates)) - selected_runs
    times = {run_id: test_map.runs.get(run_id, {}).get("elapsed") for run_id in candidate_runs}
    known = [time for time in times.values() if time is not None]
    if known:
        median = statistics.median(known)
        def get_cost(run_ids):
            return sum(median if times[run_id] is None else times[run_id] for run_id in run_ids)
        part = sample * get_cost(candidate_runs)
    else:
        get_cost = len
        part = min(len(candidate_runs), math.ceil(sample * len(candidate_runs)))
    sample_runs = set()
    cost = 0
    for key in random.Random(f"{seed}:{kind}").sample(candidates, len(candidates)):
        if cost >= part:
            break
        new_runs = test_runs[key] - selected_runs - sample_runs
        new_cost = cost + get_cost(new_runs)
        if new_cost <= part or (not known and not sample_runs):
            sample_runs |= new_runs
            cost = new_cost
    sampled = [key for key in candidates if test_runs[key] & sample_runs and test_runs[key] <= sample_runs | selected_runs]
    detail = f"the random sample of {len(sampled)} tests with {len(sample_runs)} of the {len(candidate_runs)} runs that the selection does not give"
    if known:
        detail += f", {cost:.0f} of {get_cost(candidate_runs):.0f} s"
    reason = Reason("V5", None, detail, None)
    for key in sampled:
        kind_selection.selected.setdefault(key, []).append(reason)

def _add_probe(kind_selection, test_map, reason):
    # rule H6 with a probe (test_parameters[kind]["test_selection"]["ci_probe"]): a full run of the project decides the
    # tests of the kind, so a changed CI file that its CI jobs use needs only a run of these jobs with a test, in which
    # each job does all its steps. A selected test of the other rules, or a test that the map does not know, gives that
    # run; else the probe is the test of the map with the shortest time (at C, if the tests at C are known), and without
    # such a test, all tests of the kind. A test whose runs all ended with the exit code 0 comes first: the run of a test
    # that expects an error stops early, so it is often the shortest, but it does not check a fingerprint or a result.
    kind_selection.probe = reason
    known = test_map.tests.get(kind_selection.kind, {})
    tests_at_target = set(kind_selection.tests) if kind_selection.tests is not None else None
    if tests_at_target is None:
        if kind_selection.selected:
            return
    elif any(key in kind_selection.selected or key not in known for key in tests_at_target):
        return
    weights ={key: weight for key, (_, weight) in get_test_run_weights(test_map, kind_selection.kind).items() if tests_at_target is None or key in tests_at_target}
    if not weights:
        kind_selection.everything = reason
        return
    runs = test_map.tests.get(kind_selection.kind, {})
    def exits_normally(key):
        return all(test_map.runs.get(run_id, {}).get("exit_code") == 0 for run_id in runs.get(key, [])) and bool(runs.get(key))
    key = min(weights, key=lambda key: (not exits_normally(key), weights[key] is None, weights[key] or 0.0, key))
    kind_selection.selected[key] = [Reason(reason.rule, reason.path, reason.detail + ": the test with the shortest time in the map", reason.side)]

def _get_kind_reasons(kind, project, sides, kind_environment):
    """The reasons that select all tests of *kind*: the rules of the kind, its environment, and rule H6 for a
    CI file when the kind does not name the files of its CI jobs."""
    reasons = [side.kinds[kind] for side in sides if kind in side.kinds] + ([kind_environment[kind]] if kind in kind_environment else [])
    if kind not in project.kind_ci_files:
        reasons += [reason for side in sides for reason in side.unnamed_kinds]
    return reasons

def select_tests(simulation_project=None, changes=WORKTREE, map_folder=None, kinds=None, ignore_environment=False, sample=None):
    """
    Selects the tests whose outcome a change can change.

    Parameters:
        simulation_project (:py:class:`SimulationProject <opp_repl.simulation.project.SimulationProject>` or None):
            The project. Default: the default project.

        changes (string):
            The change, see :py:class:`opp_repl.test.test_map.changes.Changes`. Default: ``worktree``,
            the working tree against ``HEAD``.

        map_folder (string or None):
            The folder of a test map, or the checkout of a map repository. Default: the best of the
            local map ``coverage/test-map/map`` and the maps of the map repository of the project
            (see :py:mod:`opp_repl.test.test_map.find`).

        kinds (list of strings or None):
            The kinds of test. Default: the kinds of the map.

        ignore_environment (bool):
            If true, a difference between the environment of the map and this one (the omnetpp and
            opp_repl commits, the compiler, the features) gives a warning instead of selecting all tests.

        sample (float or None):
            Also select this part (more than 0, at most 1) of the run time of the runs of each kind
            whose tests the selection does not give, with the rule V5: random tests, one after the
            other, until the time of their runs reaches this part, and then each other test whose runs
            are all in the sample. A test whose runs need more than the rest of the part does not go
            into the sample. A map without times counts the runs, and there a test with more runs than
            the rest of the part goes into the sample only as the first test.
            The seed is the target commit, so each split of a run and the update of the map get the
            same sample. Check V5 of an update of the map compares their new records with the old map
            (section 15.6 of the test selection plan).

    Returns (:py:class:`TestSelection`):
        the selected tests of each kind, with the reasons.
    """
    from opp_repl.simulation.project import get_default_simulation_project
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    project = ProjectInfo(simulation_project)
    root_folder = project.root_folder
    if not isinstance(changes, Changes):
        changes = Changes(root_folder, changes)
    # the map whose commit is nearest to the base: the given folder, the local map, or a version in a map repository
    from opp_repl.test.test_map.find import find_test_map
    map_folder = find_test_map(simulation_project, changes.base, map_folder)
    test_map = TestMap(map_folder)
    map_commit = test_map.header.get("commit")
    if not map_commit or not is_commit(root_folder, map_commit):
        raise Exception(f"The map commit {map_commit} is not in the repository of {root_folder}; fetch it first")
    is_ancestor = _git(root_folder, "merge-base", "--is-ancestor", map_commit, changes.base, check=False).returncode == 0
    if not is_ancestor:
        _logger.warning(f"The map commit {map_commit[:10]} is not an ancestor of the base {changes.base[:10]}, so the selection can be wide")
    _warn_about_an_old_map(test_map)
    sides = []
    # the CI jobs of the target run the tests, so its CI files give the kinds that use a CI file (rule H6)
    target_side = Side(root_folder, changes.target)
    if changes.base != map_commit:
        sides.append(select_side(test_map, project, get_file_changes(root_folder, map_commit, changes.base), "A..B", target_side))
        select_baseline_trailers(sides[-1], project, map_commit, changes.base)
    if changes.target != changes.base:
        sides.append(select_side(test_map, project, get_file_changes(root_folder, map_commit, changes.target), "A..C", target_side))
        # the working tree has no commit message, so its trailers are those of HEAD
        select_baseline_trailers(sides[-1], project, map_commit, "HEAD" if changes.target == WORKTREE else changes.target)
    # the chart tests draw their images with the Python packages of this process
    from opp_repl.test.test_map.writer import get_chart_python_packages
    kind_environment = {}
    if test_map.header.get("python_packages") is not None and test_map.header["python_packages"] != get_chart_python_packages():
        kind_environment["chart"] = Reason("4.3", None, f"the Python packages of the charts differ from the map: {get_chart_python_packages()} instead of {test_map.header['python_packages']}", None)
        if ignore_environment:
            _logger.warning(f"Ignored: {kind_environment.pop('chart').detail}")
    if test_map.get_release_only_blocks() is None:
        _logger.warning(f"The test map has version {test_map.header.get('version')} and does not list the release-only blocks, so rule R-NDEBUG does not apply")
    environment = get_environment_differences(test_map, simulation_project)
    if ignore_environment:
        for reason in environment:
            _logger.warning(f"Ignored: {reason.detail}")
    kinds = kinds or sorted(set(test_map.tests) | KIND_LEVEL_KINDS)
    # the changed files of both sides: a test that is new on the base is also unknown to the map
    changed_paths = [path for side in sides for path, _, _, _ in side.files]
    abnormal = test_map.get_abnormal_runs()
    entries = [(bits, reason) for side in sides for bits, reason in side.entries]
    if abnormal:
        entries.append((abnormal, Reason("4.3", None, "the run of the map did not end normally", None)))
    everything = [reason for side in sides for reason in side.everything] + ([] if ignore_environment else environment)
    run_reasons = collections.defaultdict(list)
    for bits, reason in entries:
        index = 0
        while bits:
            if bits & 1:
                reasons = run_reasons[index]
                if len(reasons) < MAX_REASONS:
                    reasons.append(reason)
            bits >>= 1
            index += 1
    result = {}
    for kind in kinds:
        always = [re.compile(pattern) for pattern in project.test_parameters.get(kind, {}).get("test_selection", {}).get("always", [])]
        kind_reasons = _get_kind_reasons(kind, project, sides, kind_environment)
        kind_selection = KindSelection(kind, tests=_get_test_universe(kind, project, target_side, test_map, changed_paths),
                                       everything=(everything or kind_reasons or [None])[0])
        if kind not in test_map.tests and kind not in KIND_LEVEL_KINDS:
            kind_selection.everything = kind_selection.everything or Reason("4.3", None, f"the map has no {kind} tests", None)
        if not kind_selection.everything:
            for index, reasons in run_reasons.items():
                for test_kind, key in test_map.run_tests.get(index, []):
                    if test_kind == kind:
                        kind_selection.selected.setdefault(key, []).extend(reasons)
            for side in sides:
                for test_kind, key, reason in side.tests:
                    if test_kind == kind:
                        kind_selection.selected.setdefault(key, []).append(reason)
            for key in test_map.tests.get(kind, {}):
                for pattern in always:
                    if pattern.search(key):
                        kind_selection.selected.setdefault(key, []).append(Reason("4.3", None, "the project selects this test always", None))
                        break
        probe = [side.probe_kinds[kind] for side in sides if kind in side.probe_kinds]
        if probe and not kind_selection.everything:
            if kind in KIND_LEVEL_KINDS:
                # a kind of all or nothing: its probe is all tests
                kind_selection.everything = probe[0]
            else:
                _add_probe(kind_selection, test_map, probe[0])
        if sample and not kind_selection.everything and kind not in KIND_LEVEL_KINDS:
            _add_sample(kind_selection, test_map, sample, changes.base if changes.target == WORKTREE else changes.target)
        result[kind] = kind_selection
    test_selection = TestSelection(test_map, changes, map_folder, sides, environment, result)
    test_selection.run_reasons = run_reasons
    test_selection.run_everything = [reason for reason in everything if reason.rule not in HARNESS_RULES]
    if is_ancestor:
        test_selection.age = int(_git(root_folder, "rev-list", "--count", f"{map_commit}..{changes.base}").stdout.strip())
    return test_selection

def print_test_selection(test_selection, explain=False, list_tests=True, output_stream=sys.stdout):
    """Prints the changed files and their rules, and the selected tests of each kind; with *explain*, also the reasons of each test."""
    test_map = test_selection.test_map
    print(f"Map: {test_selection.map_folder} ({test_map.header.get('project')} {str(test_map.header.get('commit'))[:10]}, {test_map.header.get('date')})", file=output_stream)
    print(f"Changes: {test_selection.changes.describe()}", file=output_stream)
    if test_selection.age is not None:
        costs = ", ".join(f"{kind} {test_selection.get_age_cost(kind)}" for kind in test_selection.kinds)
        print(f"Age of the map: {test_selection.age} commits before the base; the tests that only the age selects: {costs}", file=output_stream)
    for reason in test_selection.environment:
        print(f"Environment: {reason.rule} {reason.detail}", file=output_stream)
    for side in test_selection.sides:
        print(f"Changed files {side.side}: {len(side.files)}" + (f"; the changed headers select {side.header_bits.bit_count()} runs" if side.header_bits else ""), file=output_stream)
        if explain:
            for path, status, input_class, rules in side.files:
                parts = [f"{rule} {_describe_note(note)}" for rule, note in rules.items()]
                print(f"  {path} ({status}, {input_class}): {', '.join(parts) or 'no tests'}", file=output_stream)
    for kind, kind_selection in test_selection.kinds.items():
        selected = test_selection.get_selected_tests(kind)
        total = len(kind_selection.tests) if kind_selection.tests is not None else None
        if kind_selection.everything:
            print(f"{kind}: all tests are selected: {kind_selection.everything}", file=output_stream)
        else:
            print(f"{kind}: selected {len(selected) if selected is not None else len(kind_selection.selected)} of {total if total is not None else '?'} tests", file=output_stream)
            if kind_selection.probe:
                print(f"  the probe of the CI jobs: {kind_selection.probe}", file=output_stream)
            if list_tests:
                for key in (selected if selected is not None else sorted(kind_selection.selected)):
                    print(f"  {key}", file=output_stream)
                    if explain:
                        for reason in test_selection.get_reasons(kind, key):
                            print(f"      {reason}", file=output_stream)

#
# the test tasks
#

def get_test_kind(multiple_test_tasks):
    """Returns the kind of the tests of a task list of a run command, for example ``statistical`` for the list ``statistical test``."""
    from opp_repl.test.feature import MultipleFeatureTestTasks
    from opp_repl.test.fingerprint.task import MultipleFingerprintTestTasks
    if isinstance(multiple_test_tasks, MultipleFingerprintTestTasks):
        return "fingerprint"
    if isinstance(multiple_test_tasks, MultipleFeatureTestTasks):
        return "feature"
    name = multiple_test_tasks.name
    return name[:-len(" test")] if name.endswith(" test") else name

def get_test_key(kind, test_task):
    """
    Returns the key of a test task of *kind* in ``tests.json`` of the map: the key of its run, and for
    a fingerprint test also its ingredients. A feature test has no run: its key is
    ``feature:<type>:<feature>``.
    """
    from opp_repl.test.test_map.record import get_test_map_run_key
    if kind == "feature":
        return f"feature:{test_task.type}:{test_task.feature or ''}"
    if hasattr(test_task, "get_test_map_name"):
        # an opp test (the path of its .test file) or a binary test (its folder)
        return f"{kind}:{test_task.get_test_map_name()}"
    run_key = get_test_map_run_key(kind, test_task.simulation_task)
    return run_key + ":" + test_task.ingredients if kind == "fingerprint" else run_key

def get_fingerprint_test_key(fingerprint_test_task):
    """Returns the key of a fingerprint test task in ``tests.json`` of the map."""
    return get_test_key("fingerprint", fingerprint_test_task)

def select_fingerprint_test_tasks(multiple_fingerprint_test_tasks, test_selection):
    """
    Keeps only the selected tests of a :py:class:`MultipleFingerprintTestTasks
    <opp_repl.test.fingerprint.task.MultipleFingerprintTestTasks>`: a group of ingredients keeps its
    selected ingredients. Returns the number of selected tests and the number of all tests.
    """
    from opp_repl.test.fingerprint.task import FingerprintTestGroupTask
    groups = []
    selected = total = 0
    for group in multiple_fingerprint_test_tasks.tasks:
        tasks = [task for task in group.tasks if test_selection.is_selected("fingerprint", get_fingerprint_test_key(task))]
        total += len(group.tasks)
        selected += len(tasks)
        if len(tasks) == len(group.tasks):
            groups.append(group)
        elif tasks:
            groups.append(FingerprintTestGroupTask(sim_time_limit=group.sim_time_limit, tasks=tasks))
    multiple_fingerprint_test_tasks.tasks = groups
    return selected, total

def get_test_selection_for_run(simulation_project, changes, test_map=None, ignore_environment=False, kinds=None, sample=None, what="tests"):
    """Returns the :py:class:`TestSelection` for the ``changes`` option of a run command, and logs what the selection includes."""
    test_selection = select_tests(simulation_project=simulation_project, changes=changes, map_folder=test_map, kinds=kinds, ignore_environment=ignore_environment, sample=sample)
    if test_selection.changes.is_target_dirty():
        _logger.warning(f"The working tree has changes that the changes {changes} do not include; the {what} run with them")
    for reason in test_selection.environment:
        if not ignore_environment:
            _logger.warning(f"All {what} are selected: {reason.detail}")
    return test_selection

# The kinds of the map whose runs can stand for a simulation of opp_run_simulations, in this order. A chart test runs its
# simulations with no extra argument. A statistical test adds only omnetpp options, and of these only the eventlog, which
# it turns off, changes which code of the model runs. A fingerprint, smoke or sanitizer test turns off the statistics or
# the result files, so the code of the result filters does not run (doc/test_map.md, "Run simulations").
SIMULATION_RUN_KINDS = ("chart", "statistical")

def _get_simulation_argument_reason(simulation_task):
    # the reason if an argument of the task makes its run unlike each run of the map (doc/test_map.md, "Run simulations")
    if simulation_task.get_cpu_time_limit():
        return "a CPU time limit (-T) can stop the run at a point that is not deterministic"
    if (simulation_task.user_interface or "Cmdenv") != "Cmdenv":
        return f"the user interface {simulation_task.user_interface} is interactive"
    if simulation_task.debug:
        return "the run starts in a debugger"
    if simulation_task.record_eventlog:
        return "the eventlog calls str() of the objects of the model, and the runs of the map do not record it"
    if simulation_task.record_pcap:
        return "the PCAP recorder and the computed checksums run code that the runs of the map do not run"
    if simulation_task.inifile_entries:
        return "extra ini entries: " + ", ".join(simulation_task.inifile_entries[:3])
    return None

def _find_simulation_run_key(simulation_task, test_map, kinds):
    # the key of the run of the map that stands for the simulation: the first kind of kinds whose run has the key of the
    # task, with the sim time limit of the task, else of the ini file; None if the map has no such run
    from opp_repl.test.test_map.record import get_test_map_run_key
    simulation_config = simulation_task.simulation_config
    sim_time_limit = simulation_task.get_sim_time_limit() or simulation_config.sim_time_limit
    for kind in kinds:
        if kind == "statistical" and simulation_config.record_eventlog:
            # a statistical test turns off the eventlog that the ini file turns on
            continue
        run_key = get_test_map_run_key(kind, simulation_task, sim_time_limit=sim_time_limit)
        if run_key in test_map.run_key_index:
            return run_key
    return None

def get_simulation_reasons(simulation_task, test_selection, kinds=SIMULATION_RUN_KINDS, extra_args=False):
    """
    Returns the reasons why the simulation of *simulation_task* can give other results at the target of the changes
    of *test_selection* than at their base; an empty list if its results stay the same. A run of the map stands for
    the simulation if its kind is one of *kinds* and it has the key of the simulation (the sim time limit of the task,
    else of the ini file): then the reasons are those of that run (:py:meth:`TestSelection.get_run_reasons`). A
    simulation without such a run, or with an argument that makes its run unlike the runs of the map (a CPU time
    limit, an interactive user interface, a debugger, the eventlog, the PCAP recorder, extra ini entries, or
    *extra_args*), is always selected.
    """
    detail = "extra arguments of the command line" if extra_args else _get_simulation_argument_reason(simulation_task)
    if detail:
        return [Reason("4.3", None, detail, None)]
    if test_selection.run_everything:
        return [test_selection.run_everything[0]]
    run_key = _find_simulation_run_key(simulation_task, test_selection.test_map, kinds)
    if run_key is None:
        if "statistical" in kinds and simulation_task.simulation_config.record_eventlog:
            return [Reason("4.3", None, "the ini file turns on the eventlog, which the statistical tests turn off, and no other run of the map has the key of the simulation", None)]
        return [Reason("4.3", None, f"no {' or '.join(kinds)} run of the map has the key of the simulation", None)]
    return test_selection.get_run_reasons(run_key)

def select_simulation_tasks(multiple_simulation_tasks, test_selection, kinds=SIMULATION_RUN_KINDS, extra_args=False):
    """
    Keeps only the simulations of *multiple_simulation_tasks* whose results the changes of *test_selection* can
    change (see :py:func:`get_simulation_reasons`), and logs how many. If the map has the times of the runs, each
    simulation gets the time of its run as the weight of the split (the median time for a simulation without a run).
    """
    test_map = test_selection.test_map
    times = []
    for task in multiple_simulation_tasks.tasks:
        run_key = _find_simulation_run_key(task, test_map, kinds)
        times.append(test_map.runs[test_map.run_ids[test_map.run_key_index[run_key]]].get("elapsed") if run_key else None)
    known = [time for time in times if time is not None]
    if known:
        median = statistics.median(known)
        for task, time in zip(multiple_simulation_tasks.tasks, times):
            task.split_weight = median if time is None else time
        multiple_simulation_tasks.split_total_weight = sum(task.split_weight for task in multiple_simulation_tasks.tasks)
    tasks = []
    for task in multiple_simulation_tasks.tasks:
        reasons = get_simulation_reasons(task, test_selection, kinds=kinds, extra_args=extra_args)
        if reasons:
            _logger.debug(f"Selected the simulation {task.simulation_config.working_directory}/{task.simulation_config.ini_file} {task.simulation_config.config} #{task.run_number}: " + "; ".join(str(reason) for reason in reasons))
            tasks.append(task)
    everything = test_selection.run_everything[0] if test_selection.run_everything else None
    _logger.info(f"Selected {len(tasks)} of {len(multiple_simulation_tasks.tasks)} simulations for the changes {test_selection.changes.describe()}" + (f": {everything}" if everything else ""))
    multiple_simulation_tasks.tasks = tasks
    return multiple_simulation_tasks

def select_test_tasks(kind, multiple_test_tasks, test_selection):
    """
    Keeps only the tests of *multiple_test_tasks* that *test_selection* selects. A kind of test that
    the map does not hold keeps all its tests.
    """
    if kind == "fingerprint":
        selected, total = select_fingerprint_test_tasks(multiple_test_tasks, test_selection)
    else:
        tasks = [task for task in multiple_test_tasks.tasks if test_selection.is_selected(kind, get_test_key(kind, task))]
        selected, total = len(tasks), len(multiple_test_tasks.tasks)
        multiple_test_tasks.tasks = tasks
    everything = test_selection.get_kind(kind).everything
    _logger.info(f"Selected {selected} of {total} {kind} tests for the changes {test_selection.changes.describe()}" + (f": {everything}" if everything else ""))
    return multiple_test_tasks

def get_test_run_weights(test_map, kind):
    """
    Returns, for each test of *kind* in the map, a pair ``(run_set, weight)``: the frozenset of the run ids of
    the test and the sum of ``elapsed`` of these runs in seconds, or None if no run has a time (an old map
    has none). A test of the map without a run set has the empty set.
    """
    result = {}
    for key, run_ids in test_map.tests.get(kind, {}).items():
        times = [test_map.runs[run_id].get("elapsed") for run_id in run_ids if run_id in test_map.runs]
        times = [t for t in times if t is not None]
        result[key] = (frozenset(run_ids), float(sum(times)) if times else None)
    return result

def get_split_weights(test_map, kind):
    """
    Returns ``(weights, median)`` for the tests of *kind* in the map: the weight of each test key (see
    :py:func:`get_test_run_weights`), None where the time is unknown, and the median of the known weights,
    or None if no weight is known. A test without a known time has the median as its weight.
    """
    run_weights = get_test_run_weights(test_map, kind)
    known = [weight for _, weight in run_weights.values() if weight is not None]
    return {key: weight for key, (_, weight) in run_weights.items()}, (statistics.median(known) if known else None)

def get_selection_split_weights(test_map, kind, selected_keys):
    """
    Returns ``(selected_weight, total_weight)`` in seconds of the selected tests and of all tests of *kind* in
    the map, with the median for a test without a time, or None if no time is known. Tests of a kind of
    SHARED_RUN_KINDS that share their runs count once.
    """
    weights, median = get_split_weights(test_map, kind)
    if median is None:
        return None
    run_sets = {key: run_set for key, (run_set, _) in get_test_run_weights(test_map, kind).items()}
    def weigh(keys):
        seen = set()
        total = 0.0
        for key in keys:
            run_set = run_sets.get(key)
            if kind in SHARED_RUN_KINDS and run_set is not None:
                if run_set in seen:
                    continue
                seen.add(run_set)
            weight = weights.get(key)
            total += median if weight is None else weight
        return total
    return weigh(selected_keys), weigh(weights)

def get_split_summary(split_count, test_map, kind, selected_keys):
    """
    Returns what the split of a run into *split_count* splits does with the *selected_keys* of *kind*:
    ``{"count": N, "used": U, "weights": [W, ...]}`` with the summed weight of each used bin rounded to 0.1 s,
    or None if no time is known. It uses the same function as :py:meth:`MultipleTasks.run
    <opp_repl.common.task.MultipleTasks.run>`.
    """
    from opp_repl.common.task import get_split_plan
    totals = get_selection_split_weights(test_map, kind, selected_keys)
    if totals is None:
        return None
    weights, median = get_split_weights(test_map, kind)
    run_sets = {key: run_set for key, (run_set, _) in get_test_run_weights(test_map, kind).items()}
    items = []
    seen = set()
    for key in selected_keys:
        if kind in SHARED_RUN_KINDS and key in run_sets:
            if run_sets[key] in seen:
                continue
            seen.add(run_sets[key])
        weight = weights.get(key)
        items.append((key, median if weight is None else weight))
    used, bins = get_split_plan(split_count, items, totals[1])
    return {"count": split_count, "used": used, "weights": [round(sum(items[i][1] for i in bin), 1) for bin in bins]}

def set_split_weights(kind, multiple_test_tasks, test_map):
    """
    Sets ``split_weight`` on each task of *multiple_test_tasks* (the seconds of the runs of the test in the
    map, the median of the kind for a test without a time) and ``split_total_weight`` on the list (the weight
    of all tests of the kind in the map). A group of fingerprint tests weighs its distinct runs once. Nothing
    is set if the map has no time for the kind.
    """
    weights, median = get_split_weights(test_map, kind)
    if median is None:
        return
    run_weights = get_test_run_weights(test_map, kind)
    def get_weight(task):
        if hasattr(task, "tasks"):
            run_sets = {}
            for t in task.tasks:
                run_set, weight = run_weights.get(get_test_key(kind, t), (None, None))
                run_sets[run_set if run_set is not None else id(t)] = weight
            return sum(median if weight is None else weight for weight in run_sets.values())
        weight = weights.get(get_test_key(kind, task))
        return median if weight is None else weight
    for task in multiple_test_tasks.tasks:
        task.split_weight = get_weight(task)
    multiple_test_tasks.split_total_weight = get_selection_split_weights(test_map, kind, [])[1]

def apply_test_map_options(kind, multiple_test_tasks, kwargs, test_map_records=None, changes=None, test_map=None, ignore_environment=False, sample=None):
    """
    Applies the options of the test map to the tasks of a run command of *kind*, and returns the
    keyword arguments for the run of the tasks. With *changes*, only the selected tests stay (see
    :py:func:`select_tests`). With *test_map_records*, each run writes its record into this folder
    (see :py:mod:`opp_repl.test.test_map.record`); the records need the coverage build. Records of a
    selection are the new records of an update of the map (``opp_update_test_map --update-from``).
    """
    weight_map = None
    if changes:
        test_selection = get_test_selection_for_run(kwargs["simulation_project"], changes, test_map=test_map, ignore_environment=ignore_environment, kinds=[kind], sample=sample)
        select_test_tasks(kind, multiple_test_tasks, test_selection)
        weight_map = test_selection.test_map
    elif test_map:
        # a run of all tests takes only the run times of the map, for its split; without them the split is round-robin
        from opp_repl.test.test_map.find import find_test_map
        simulation_project = kwargs["simulation_project"]
        try:
            weight_map = TestMap(find_test_map(simulation_project, Changes(simulation_project.get_full_path("."), WORKTREE).base, test_map))
        except Exception as e:
            _logger.warning(f"The run times of the test map {test_map} are not available, so the split is round-robin: {e}")
    if weight_map is not None:
        # the weights of the tests for the split of the run by time (MultipleTasks.run)
        set_split_weights(kind, multiple_test_tasks, weight_map)
    if test_map_records:
        if kwargs.get("mode") != "coverage":
            raise Exception("The records of the test map need the coverage build (mode coverage)")
        from opp_repl.test.test_map.record import TestMapRecorderFactory, get_test_map_simulation_runner_class
        # a simulation runs with the runner; an opp test and a binary test use the recorder themselves
        kwargs = dict(kwargs, simulation_runner_class=get_test_map_simulation_runner_class(test_map_records, kind),
                      test_map_recorder=TestMapRecorderFactory(test_map_records, kind))
    return kwargs
