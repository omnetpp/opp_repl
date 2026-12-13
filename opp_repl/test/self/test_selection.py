#!/usr/bin/env python3
"""
Tests the change-based test selection: the C++ tokens and the trivial hunks, the ini sections, the
diff reader and the change syntax on a git repository, the expected NED package, and the rules of the
selection on a small map in a git repository.
"""

import json
import os
import subprocess
import tempfile
import types
import unittest
import unittest.mock

from opp_repl.test.test_map.changes import *
from opp_repl.test.test_map.ndebug import *
from opp_repl.test.test_map.select import *
from opp_repl.test.test_map.select import _is_inside, _get_kind_reasons, _get_constant_name, _describe_note

def git(folder, *args):
    return subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, check=True).stdout.strip()

def make_repository(folder, files):
    git(folder, "init", "-q")
    git(folder, "config", "user.email", "test@example.com")
    git(folder, "config", "user.name", "test")
    write_files(folder, files)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "first")
    return git(folder, "rev-parse", "HEAD")

def write_files(folder, files):
    for path, text in files.items():
        full_path = os.path.join(folder, path)
        if text is None:
            os.remove(full_path)
            continue
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w") as f:
            f.write(text)

class TokenTestCase(unittest.TestCase):
    def test_comments_and_white_space_are_left_out(self):
        tokens = tokenize_cpp_lines("int a = 1; // one\n/* two\n three */ int  b=2;\n")
        self.assertEqual(tokens[0], ["int", "a", "=", "1", ";"])
        self.assertEqual(tokens[1], [])
        self.assertEqual(tokens[2], ["int", "b", "=", "2", ";"])

    def test_literals_keep_their_text(self):
        tokens = tokenize_cpp_lines('s = "a // b"; c = \'x\'; r = R"x(a\nb)x"; n = 1\'000;\n')
        self.assertIn('"a // b"', tokens[0])
        self.assertIn("'x'", tokens[0])
        self.assertIn('R"x(a\nb)x"', tokens[0])
        self.assertIn("1'000", tokens[1])

    def test_white_space_between_punctuation_is_a_token(self):
        self.assertNotEqual(tokenize_cpp_lines("a + +b;")[0], tokenize_cpp_lines("a ++b;")[0])
        self.assertEqual(tokenize_cpp_lines("a+b;")[0], tokenize_cpp_lines("a + b;")[0])

    def test_directives_keep_white_space_and_end(self):
        self.assertNotEqual(tokenize_cpp_lines("#define F(x) x\n")[0], tokenize_cpp_lines("#define F (x) x\n")[0])
        self.assertEqual(tokenize_cpp_lines("#include \"a.h\"\n")[0][-1], "<eod>")

    def test_a_splice_continues_a_comment(self):
        tokens = tokenize_cpp_lines("// a \\\nint x;\nint y;\n")
        self.assertEqual(tokens[1], [])
        self.assertEqual(tokens[2], ["int", "y", ";"])

class TrivialHunkTestCase(unittest.TestCase):
    def trivial(self, old, new, hunks):
        return get_trivial_hunks(tokenize_cpp_lines(old), tokenize_cpp_lines(new), hunks)

    def test_a_changed_comment_is_trivial(self):
        self.assertEqual(self.trivial("int a;\n// x\nint b;\n", "int a;\n// y\nint b;\n", [(2, 1, 2, 1)]), [True])

    def test_a_changed_statement_is_not_trivial(self):
        self.assertEqual(self.trivial("int a;\nint b;\n", "int a;\nint c;\n", [(2, 1, 2, 1)]), [False])

    def test_a_new_comment_line_is_trivial(self):
        self.assertEqual(self.trivial("int a;\nint b;\n", "int a;\n// new\nint b;\n", [(1, 0, 2, 1)]), [True])

    def test_an_opened_comment_makes_all_hunks_not_trivial(self):
        # the new "/*" hides the line below the hunk
        self.assertEqual(self.trivial("// x\nint a;\n// y */\n", "/* x\nint a;\n// y */\n", [(1, 1, 1, 1)]), [False])

class InsideTestCase(unittest.TestCase):
    def test_lines_of_the_body(self):
        self.assertTrue(_is_inside([10, 20], 11, 2))
        self.assertFalse(_is_inside([10, 20], 10, 1)) # the line of the opening brace
        self.assertFalse(_is_inside([10, 20], 19, 2)) # the line of the closing brace
        self.assertTrue(_is_inside([10, 20], 10, 0)) # new lines after the opening brace
        self.assertFalse(_is_inside([10, 20], 20, 0)) # new lines after the closing brace

class IniTestCase(unittest.TestCase):
    def test_sections_and_entries(self):
        sections, error = read_ini_sections('a = 1\n[General]\nb = "x # y" # comment\n[Config Foo]\nextends = Bar\ninclude other.ini\n[Bar]\nc = 1 \\\n  + 2\n')
        self.assertIsNone(error)
        self.assertEqual(sections["General"], [("a", "1"), ("b", '"x # y"')])
        self.assertEqual(sections["Config Foo"], [("extends", "Bar"), ("include", "other.ini")])
        self.assertEqual(sections["Config Bar"], [("c", "1   + 2")])

    def test_a_line_that_is_not_an_entry_is_an_error(self):
        self.assertIsNotNone(read_ini_sections("[General]\nnot an entry\n")[1])

    def test_the_keys_of_opp_repl_in_comments_are_entries(self):
        sections, error = read_ini_sections('[Config A]\n#expected-result = "ERROR"\n# a comment\n#abstract = true\nx = 1\n')
        self.assertIsNone(error)
        self.assertEqual(sections["Config A"], [("#expected-result", '"ERROR"'), ("#abstract", "true"), ("x", "1")])

class DiffTestCase(unittest.TestCase):
    def test_parse_diff(self):
        text = "\n".join(["diff --git a/x.cc b/x.cc", "index 1..2 100644", "--- a/x.cc", "+++ b/x.cc", "@@ -3,2 +3 @@",
                          "--- a/looks like a header", "-b", "+c",
                          "diff --git a/new file.txt b/new file.txt", "new file mode 100644", "--- /dev/null", "+++ b/new file.txt", "@@ -0,0 +1 @@", "+x",
                          "diff --git a/img.png b/img.png", "deleted file mode 100644", "Binary files a/img.png and /dev/null differ", ""])
        changes = parse_diff(text, None, None)
        self.assertEqual([(change.path, change.status, change.hunks) for change in changes],
                         [("x.cc", "modified", [(3, 2, 3, 1)]), ("new file.txt", "added", [(0, 0, 1, 1)]), ("img.png", "removed", None)])

    def test_changes_of_a_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            first = make_repository(folder, {"a.txt": "1\n2\n3\n", "b.txt": "b\n"})
            write_files(folder, {"a.txt": "1\nx\n3\n", "b.txt": None})
            git(folder, "commit", "-q", "-am", "second")
            second = git(folder, "rev-parse", "HEAD")
            write_files(folder, {"c.txt": "new\n"})
            self.assertEqual(Changes(folder, second).base, first)
            self.assertEqual(Changes(folder, "HEAD~1..HEAD").target, second)
            self.assertEqual(Changes(folder, "HEAD...worktree").target, WORKTREE)
            changes = {change.path: change for change in get_file_changes(folder, first, WORKTREE)}
            self.assertEqual({path: change.status for path, change in changes.items()}, {"a.txt": "modified", "b.txt": "removed", "c.txt": "added"})
            self.assertEqual(changes["a.txt"].hunks, [(2, 1, 2, 1)])
            self.assertEqual((changes["a.txt"].get_old_text(), changes["a.txt"].get_new_text()), ("1\n2\n3\n", "1\nx\n3\n"))
            with open(os.path.join(folder, "x.patch"), "w") as f:
                f.write(git(folder, "diff", "HEAD~1", "HEAD") + "\n")
            git(folder, "checkout", "-q", "HEAD~1")
            patch = Changes(folder, os.path.join(folder, "x.patch"))
            self.assertEqual(patch.base, first)
            self.assertEqual(Side(folder, patch.target).read("a.txt"), "1\nx\n3\n")
            self.assertEqual(git(folder, "status", "--porcelain", "--untracked-files=no"), "")

class ExpectedNedPackageTestCase(unittest.TestCase):
    def test_root_package_and_folders(self):
        side = types.SimpleNamespace(read=lambda path: {"examples/package.ned": "// x\npackage inet.examples;\n"}.get(path))
        self.assertEqual(get_expected_ned_package("examples/a/b/X.ned", ["src", "examples"], side), "inet.examples.a.b")
        self.assertEqual(get_expected_ned_package("src/inet/X.ned", ["src", "examples"], side), "inet")
        self.assertIsNone(get_expected_ned_package("other/X.ned", ["src", "examples"], side))

class FakeProject:
    def __init__(self, root_folder):
        self.root_folder = root_folder
        self.cpp_folders = ["src"]
        self.msg_folders = ["src"]
        self.ned_folders = ["src"]
        self.python_folders = ["python"]
        self.ci_files = ["^_scripts/ci/"]
        self.test_parameters = {"fingerprint": {"store": "store.json"}, "unit": {"defaults": {"test_folder": "tests/unit"}}}

    def get_name(self):
        return "fake"

    def get_full_path(self, path):
        return os.path.join(self.root_folder, path)

SOURCES = {
    "src/a.h": "#pragma once\nstruct A {\n    int x;\n    int get() {\n        return x;\n    }\n};\n",
    "src/a.cc": "#include \"a.h\"\n\nint f()\n{\n    return 1;\n}\n\nint g()\n{\n    return 2;\n}\n",
    "src/b.cc": "#include \"a.h\"\n\nint h()\n{\n    return 3;\n}\n",
    "examples/omnetpp.ini": "[General]\na = 1\n[Config One]\nb = 1\n[Config Two]\nb = 2\n",
    "examples/data.xml": "<x/>\n",
    "tests/unit/A.test": "%description: a test\n",
    "examples/results.anf": "<analysis/>\n",
    "python/x/plot.py": "x = 1\n",
    "tests/unit/Support.h": "#pragma once\n",
    "tests/unit/lib/L.cc": "int l() { return 0; }\n",
    "store.json": json.dumps([{"working_directory": "examples", "ini_file": "omnetpp.ini", "config": "One", "run_number": 0, "sim_time_limit": "1s",
                               "test_result": "PASS", "ingredients": "tplx", "fingerprint": "1111-1111", "timestamp": 1, "itervars": "$repetition==0"}]),
}

def run_entry(run_id, config, normal_end=True):
    return {"key": f"fingerprint:examples/omnetpp.ini:{config}:#0:1s", "kind": "fingerprint", "working_directory": "examples", "ini_file": "omnetpp.ini",
            "config": config, "run_number": 0, "sim_time_limit": "1s", "exit_code": 0, "end": None, "normal_end": normal_end,
            "sections": [f"Config {config}", "General"]}

MAP_FILES = {
    "header.json": {"version": 2, "project": "fake"},
    "runs.json": {"r1": run_entry("r1", "One"), "r2": run_entry("r2", "Two"), "r3": run_entry("r3", "Three", normal_end=False)},
    "tests.json": {"fingerprint": {f"fingerprint:examples/omnetpp.ini:{config}:#0:1s:tplx": [run_id] for run_id, config in [("r1", "One"), ("r2", "Two"), ("r3", "Three")]},
                   # the statistical tests share the runs here, which keeps the run sets of the other tests
                   "statistical": {f"statistical:examples/omnetpp.ini:{config}:#0:1s": [run_id] for run_id, config in [("r1", "One"), ("r2", "Two")]},
                   "unit": {"unit:tests/unit/A.test": ["r1"]},
                   "chart": {"chart:examples/results.anf:1": ["r1", "r2"]}},
    "src/a.h.json": {"functions": [{"lines": [4, 6], "name": "A::get()", "runs": ["r2"], "tus": ["src/b.cc"]}], "included_by": ["src/a.cc", "src/b.cc"]},
    "src/a.cc.json": {"functions": [{"lines": [4, 6], "name": "f()", "runs": ["r1"]}, {"lines": [9, 11], "name": "g()", "runs": "all"}], "tu_runs": "all"},
    "src/b.cc.json": {"functions": [{"lines": [4, 6], "name": "h()", "runs": ["r2"]}], "tu_runs": ["r2"]},
    "examples/omnetpp.ini.json": {"sections": {"Config One": ["r1"], "Config Two": ["r2"], "General": ["r1", "r2"]}, "data": {"read": ["r1", "r2"]}},
    "examples/data.xml.json": {"data": {"read": ["r2"]}},
    "tests/unit/Support.h.json": {"test_runs": ["r2"]},
    "examples/index.json": {"data": 2, "listed": ["r1"]},
}

class SelectionTestCase(unittest.TestCase):
    """The rules on a repository with two C++ files, a header, an ini file, a data file and a store, and a map of three runs."""
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.folder.name, "project")
        os.makedirs(self.root)
        self.map_commit = make_repository(self.root, SOURCES)
        self.map_folder = os.path.join(self.folder.name, "map")
        for path, content in MAP_FILES.items():
            full_path = os.path.join(self.map_folder, path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w") as f:
                json.dump(content, f)
        self.test_map = TestMap(self.map_folder)
        self.project = ProjectInfo(FakeProject(self.root))

    def tearDown(self):
        self.folder.cleanup()

    def select(self, files):
        write_files(self.root, files)
        selection = select_side(self.test_map, self.project, get_file_changes(self.root, self.map_commit, WORKTREE), "A..C")
        runs = 0
        for bits, reason in selection.entries:
            runs |= bits
        return {self.test_map.run_ids[index] for index in range(len(self.test_map.run_ids)) if runs >> index & 1}, selection

    def test_a_body_change_selects_the_runs_of_the_function(self):
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        self.assertEqual(runs, {"r1"})
        self.assertEqual([reason.rule for _, reason in selection.entries], ["R2"])

    def test_a_comment_selects_nothing(self):
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 1; // one")})
        self.assertEqual((runs, selection.everything), (set(), []))

    def test_a_comment_that_moves_the_lines_below_it_selects_nothing(self):
        # no test checks a source line number, so __LINE__ below the hunk changes no result
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("int g()", "// new\nint g()")})
        self.assertEqual((runs, selection.entries, selection.everything), (set(), [], []))

    def test_a_change_outside_the_bodies_of_a_source_selects_all(self):
        runs, selection = self.select({"src/a.cc": "#include <vector>\n" + SOURCES["src/a.cc"]})
        self.assertEqual([reason.rule for reason in selection.everything], ["R6"])

    def test_a_header_change_selects_the_functions_whose_emitters_include_it(self):
        # all three functions of the map: each translation unit that emits them includes a.h
        runs, selection = self.select({"src/a.h": SOURCES["src/a.h"].replace("int x;", "int x;\n    int y;")})
        self.assertEqual(runs, {"r1", "r2", "r3"})
        self.assertIn("R4", [reason.rule for _, reason in selection.entries])

    def test_a_renamed_function_selects_the_runs_of_the_old_function(self):
        # rule R6 v2: the hunk is the signature line, outside the bodies, but holds only a function definition
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("int f()", "int f2()")})
        self.assertEqual((runs, selection.everything), ({"r1"}, []))

    def test_a_new_function_selects_nothing_by_itself(self):
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("\nint g()", "\nint k()\n{\n    return 3;\n}\n\nint g()")})
        # the new lines move g, which changes no result
        self.assertEqual((runs, selection.everything), (set(), []))

    def test_a_new_global_variable_selects_all(self):
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("\nint g()", "\nint counter = 0;\n\nint g()")})
        self.assertEqual([reason.rule for reason in selection.everything], ["R6"])

    def test_a_macro_or_a_constant_selects_the_functions_that_use_its_name(self):
        # rule R6 v3: f uses the macro K and the constant L, and g uses neither
        base = "#include \"a.h\"\n\n#define K 1\nstatic constexpr int L = 2;\n\nint f()\n{\n    return K + L;\n}\n\nint g()\n{\n    return 2;\n}\n"
        write_files(self.root, {"src/a.cc": base})
        git(self.root, "add", "src/a.cc")
        git(self.root, "commit", "-q", "-m", "k")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        with open(os.path.join(self.map_folder, "src/a.cc.json"), "w") as f:
            json.dump({"functions": [{"lines": [7, 9], "name": "f()", "runs": ["r1"]}, {"lines": [12, 14], "name": "g()", "runs": ["r2"]}], "tu_runs": ["r1", "r2"]}, f)
        self.test_map = TestMap(self.map_folder)
        for old, new, expected in (("#define K 1", "#define K 3", {"r1"}), ("#define K 1", "#undef K", {"r1"}),
                                   ("static constexpr int L = 2;", "static constexpr int L = 4;", {"r1"}),
                                   ("static constexpr int L = 2;", "static const int L = 4;", {"r1"}),
                                   ("\n\nint f()", "\nconstexpr int M = 5;\nint f()", set())):
            runs, selection = self.select({"src/a.cc": base.replace(old, new)})
            self.assertEqual((runs, selection.everything), (expected, []), new)
        # an item outside the function bodies that uses the name: L = K, outside the hunk
        base = base.replace("= 2;", "= K;")
        write_files(self.root, {"src/a.cc": base})
        git(self.root, "commit", "-q", "-am", "l")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        runs, selection = self.select({"src/a.cc": base.replace("#define K 1", "#define K 3")})
        self.assertEqual([reason.rule for reason in selection.everything], ["R6"])

    def test_a_macro_before_an_include_or_another_declaration_selects_all(self):
        for text in ("#define K 1\n" + SOURCES["src/a.cc"], SOURCES["src/a.cc"].replace("\nint g()", "\nconst int A::z = 1;\nint g()"),
                     SOURCES["src/a.cc"].replace("\nint g()", "\nconst int z = f();\nint g()"),
                     SOURCES["src/a.cc"].replace("\nint g()", "\nusing namespace std;\nint g()")):
            runs, selection = self.select({"src/a.cc": text})
            self.assertEqual([reason.rule for reason in selection.everything], ["R6"], text)

    def test_an_include_of_a_header_that_the_file_includes_already_selects_nothing(self):
        # rule R6 v3: a.cc includes sub/c.h already through another header, and only b.cc includes sub/d.h
        for path, content in {"src/sub/c.h.json": {"functions": [], "included_by": ["src/a.cc"]}, "src/sub/d.h.json": {"functions": [], "included_by": ["src/b.cc"]}}.items():
            os.makedirs(os.path.dirname(os.path.join(self.map_folder, path)), exist_ok=True)
            with open(os.path.join(self.map_folder, path), "w") as f:
                json.dump(content, f)
        self.test_map = TestMap(self.map_folder)
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("#include \"a.h\"\n", "#include \"a.h\"\n#include \"sub/c.h\"")})
        self.assertEqual((runs, selection.everything), (set(), []))
        for text in (SOURCES["src/a.cc"].replace("#include \"a.h\"\n", "#include \"a.h\"\n#include \"sub/d.h\""), SOURCES["src/a.cc"].replace("#include \"a.h\"\n", "\n")):
            runs, selection = self.select({"src/a.cc": text})
            self.assertEqual([reason.rule for reason in selection.everything], ["R6"], text)

    def test_an_include_of_a_system_header_that_the_file_includes_already_selects_nothing(self):
        # rule R6 v4: a.cc includes <limits> and /usr/include/stdlib.h already, but <stdlib.h> resolves to the stdlib.h of
        # libstdc++, which a.cc does not include; <vector> has no name in the table; <sub/c.h> is a project header
        add = lambda text, line: text.replace("#include \"a.h\"\n", "#include \"a.h\"\n" + line + "\n")
        everything = lambda selection: [reason.rule for reason in selection.everything]
        # a map without the table: R6, as before
        runs, selection = self.select({"src/a.cc": add(SOURCES["src/a.cc"], "#include <limits>")})
        self.assertEqual(everything(selection), ["R6"])
        table = {"headers": ["/usr/include/c++/15/limits", "/usr/include/c++/15/stdlib.h", "/usr/include/stdlib.h"],
                 "units": {"src/a.cc": format(0b101, "x"), "src/b.cc": "2"},
                 "names": {"src": {"limits": 0, "stdlib.h": 1, "sub/c.h": "src/sub/c.h"}}}
        for path, content in {"system-includes.json": table, "src/sub/c.h.json": {"functions": [], "included_by": ["src/a.cc"]}}.items():
            os.makedirs(os.path.dirname(os.path.join(self.map_folder, path)), exist_ok=True)
            with open(os.path.join(self.map_folder, path), "w") as f:
                json.dump(content, f)
        self.test_map = TestMap(self.map_folder)
        for line in ("#include <limits>", "#include <sub/c.h>"):
            runs, selection = self.select({"src/a.cc": add(SOURCES["src/a.cc"], line)})
            self.assertEqual((runs, selection.everything), (set(), []), line)
        for line in ("#include <stdlib.h>", "#include <vector>", "#include <sub/d.h>"):
            runs, selection = self.select({"src/a.cc": add(SOURCES["src/a.cc"], line)})
            self.assertEqual(everything(selection), ["R6"], line)
        # b.cc includes only the stdlib.h of libstdc++
        runs, selection = self.select({"src/a.cc": SOURCES["src/a.cc"], "src/b.cc": add(SOURCES["src/b.cc"], "#include <limits>")})
        self.assertEqual(everything(selection), ["R6"])
        runs, selection = self.select({"src/b.cc": add(SOURCES["src/b.cc"], "#include <stdlib.h>")})
        self.assertEqual((runs, selection.everything), (set(), []))

    def test_the_names_of_constants(self):
        tokens = lambda text: [token for line in tokenize_cpp_lines(text) for token in line if token != " "]
        for text, name in (("static constexpr int X = 1;", "X"), ("constexpr double Y{2.5};", "Y"), ("const int Z = -3;", "Z"),
                           ("static const unsigned long W = 0x10UL;", "W"), ("constexpr int A[] = {1, 2};", "A"),
                           ("constexpr simtime_t T = SimTime(1, SIMTIME_MS);", "T"), ("const bool B = 1 == 2;", "B")):
            self.assertEqual(_get_constant_name(tokens(text)), name, text)
        for text in ("int counter = 0;", "const int A::z = 1;", "extern const int E = 1;", "inline constexpr int I = 1;", "const char *S = \"x\";",
                     "const int M = f();", "constexpr int a = 1, b = 2;", "const std::string s = \"x\";", "static const Foo foo(1);",
                     "const int N = MAX;", "constexpr int f(int x);"):
            self.assertIsNone(_get_constant_name(tokens(text)), text)

    def test_a_new_source_selects_all(self):
        runs, selection = self.select({"src/c.cc": "int k() { return 0; }\n"})
        self.assertEqual([reason.rule for reason in selection.everything], ["R7"])

    def test_an_ini_section_selects_its_runs(self):
        runs, selection = self.select({"examples/omnetpp.ini": SOURCES["examples/omnetpp.ini"].replace("b = 2", "b = 3")})
        self.assertEqual(runs, {"r2"})

    def test_an_expected_result_comment_selects_the_runs_of_its_section(self):
        runs, selection = self.select({"examples/omnetpp.ini": SOURCES["examples/omnetpp.ini"].replace("b = 2", 'b = 2\n#expected-result = "ERROR"')})
        self.assertEqual(runs, {"r2"})

    def test_an_iteration_variable_selects_the_runs_of_the_file(self):
        runs, selection = self.select({"examples/omnetpp.ini": SOURCES["examples/omnetpp.ini"].replace("b = 2", "b = ${x=1,2}")})
        self.assertEqual(runs, {"r1", "r2", "r3"})

    def test_a_data_file_and_a_listed_folder(self):
        runs, _ = self.select({"examples/data.xml": "<y/>\n"})
        self.assertEqual(runs, {"r2"})
        runs, _ = self.select({"examples/data.xml": SOURCES["examples/data.xml"], "examples/new.xml": "<z/>\n"})
        self.assertEqual(runs, {"r1"})

    def test_a_changed_store_entry_selects_its_test(self):
        entries = json.loads(SOURCES["store.json"])
        entries[0]["fingerprint"] = "2222-2222"
        _, selection = self.select({"store.json": json.dumps(entries)})
        self.assertEqual([(kind, key) for kind, key, _ in selection.tests], [("fingerprint", "fingerprint:examples/omnetpp.ini:One:#0:1s:tplx")])

    def test_a_changed_entry_of_a_yaml_store_of_two_files_selects_its_test(self):
        # the store of the project: store.json, and a grouped YAML file that is new in the change
        project = FakeProject(self.root)
        project.test_parameters = dict(project.test_parameters, fingerprint={"store": ["store.json", "more.yaml"]})
        self.project = ProjectInfo(project)
        record = "- {working_directory: examples, config: Two, sim_time_limit: 1s, fingerprints: {tplx: 3333-3333, ~tNl: 4444-4444}}\n"
        _, selection = self.select({"more.yaml": record})
        self.assertEqual([(kind, key) for kind, key, _ in selection.tests], [("fingerprint", "fingerprint:examples/omnetpp.ini:Two:#0:1s:tplx"),
                                                                             ("fingerprint", "fingerprint:examples/omnetpp.ini:Two:#0:1s:~tNl")])
        from opp_repl.test.test_map.select import _get_test_universe
        self.assertEqual(_get_test_universe("fingerprint", self.project, Side(self.root, WORKTREE)),
                         ["fingerprint:examples/omnetpp.ini:One:#0:1s:tplx", "fingerprint:examples/omnetpp.ini:Two:#0:1s:tplx", "fingerprint:examples/omnetpp.ini:Two:#0:1s:~tNl"])
        # a store that does not parse selects all its tests
        _, selection = self.select({"more.yaml": record.replace("Two", "No")})
        self.assertEqual([(kind, reason.rule) for kind, reason in selection.kinds.items()], [("fingerprint", "E1")])
        self.assertIn("config must be a string, not False", str(selection.kinds["fingerprint"]))

    def test_a_file_of_the_ci_jobs_selects_all(self):
        for path in (".github/workflows/tests.yml", "_scripts/ci/build.sh"):
            _, selection = self.select({path: "x\n"})
            self.assertEqual([reason.rule for reason in selection.everything], ["H6"])
            os.remove(os.path.join(self.root, path))

    def test_a_constructor_that_every_run_uses_selects_only_the_shortest_run(self):
        # a header that only c.cc includes; c.cc has the constructor of a static object and k(), which r2 uses
        write_files(self.root, {"src/c.h": "#pragma once\nstruct C {\n    C();\n};\n", "src/c.cc": "#include \"c.h\"\nC::C() {}\nint k() { return 4; }\n"})
        git(self.root, "add", "src/c.h", "src/c.cc")
        git(self.root, "commit", "-q", "-m", "c")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        # the mark of the writer, the mangled name of a map without a demangler, and a demangled name without the mark,
        # which can be the function C() of a namespace C; a run that did not end normally (r3) can have no records, and
        # rule 4.3 selects it anyway, but a run that ended normally without the constructor (r2) shows no static object
        marked = {"name": "C::C()", "constructor_or_destructor": True}
        for constructor, constructor_runs, expected_runs in ((marked, "all", {"r1", "r2"}), ({"name": "_ZN1CC2Ev"}, "all", {"r1", "r2"}),
                                                             ({"name": "C::C()"}, "all", {"r1", "r2", "r3"}),
                                                             (marked, {"except": ["r3"]}, {"r1", "r2"}),
                                                             (marked, {"except": ["r2"]}, {"r1", "r2", "r3"})):
            for path, content in {"src/c.h.json": {"functions": [], "included_by": ["src/c.cc"]},
                                  "src/c.cc.json": {"functions": [dict(constructor, lines=[2, 2], runs=constructor_runs),
                                                                  {"lines": [3, 3], "name": "k()", "runs": ["r2"]}], "tu_runs": "all"}}.items():
                with open(os.path.join(self.map_folder, path), "w") as f:
                    json.dump(content, f)
            self.test_map = TestMap(self.map_folder)
            runs, selection = self.select({"src/c.h": "#pragma once\nstruct C {\n    C();\n    int y = 0;\n};\n"})
            # r1 and r2 end normally with the same number of events, so r1 is the shortest run; r3 did not end normally
            self.assertEqual(runs, expected_runs, (constructor, constructor_runs))
            self.assertEqual("the shortest run tests them" in " ".join(reason.detail for _, reason in selection.entries), expected_runs == {"r1", "r2"})

    def test_the_shortest_run_has_exit_code_0(self):
        # r1 and r2 end at event 10 and 20; r3 ends at an error in its initialization, with no event number
        runs = {"r1": dict(run_entry("r1", "One"), end={"event": 10}), "r2": dict(run_entry("r2", "Two"), end={"event": 20}),
                "r3": dict(run_entry("r3", "Three"), exit_code=1, end={"event": None})}
        with open(os.path.join(self.map_folder, "runs.json"), "w") as f:
            json.dump(runs, f)
        test_map = TestMap(self.map_folder)
        self.assertEqual(test_map.get_shortest_run(), 1 << test_map.run_ids.index("r1"))
        # the run of a test with its own program is not the shortest run, also with fewer events
        runs["r1"]["own_program"] = True
        with open(os.path.join(self.map_folder, "runs.json"), "w") as f:
            json.dump(runs, f)
        self.assertEqual(TestMap(self.map_folder).get_shortest_run(), 1 << test_map.run_ids.index("r2"))

    def test_the_shortest_run_is_the_run_whose_tests_need_the_least_time(self):
        # r1 has the fewest events, but its chart also holds r3 (100 s); the chart of r2 needs 3 s
        runs = {"r1": dict(run_entry("r1", "One"), end={"event": 10}, elapsed=1.0), "r2": dict(run_entry("r2", "Two"), end={"event": 20}, elapsed=3.0),
                "r3": dict(run_entry("r3", "Three"), end={"event": 30}, elapsed=100.0)}
        def shortest():
            for name, content in (("runs.json", runs), ("tests.json", {"chart": {"chart:examples/results.anf:1": ["r1", "r3"], "chart:examples/results.anf:2": ["r2"]}})):
                with open(os.path.join(self.map_folder, name), "w") as f:
                    json.dump(content, f)
            test_map = TestMap(self.map_folder)
            return test_map.run_ids[test_map.get_shortest_run().bit_length() - 1]
        self.assertEqual(shortest(), "r2")
        # the same time (101 s for each run): the run with the fewest events
        runs["r2"]["elapsed"] = 101.0
        self.assertEqual(shortest(), "r1")
        # a run without a time counts as the median time of the runs (50.5 s)
        runs["r2"]["elapsed"] = None
        self.assertEqual(shortest(), "r2")
        # a map without times: the run with the fewest events
        for run in runs.values():
            run["elapsed"] = None
        self.assertEqual(shortest(), "r1")

    def test_a_ned_change_selects_the_runs_of_an_own_program(self):
        # rule N6: r2 is the run of a test with its own program (%testprog), which has no NED types; a changed NED file
        # whose types no run used selects it, and no other run
        runs = json.loads(json.dumps(MAP_FILES["runs.json"]))
        runs["r2"]["own_program"] = True
        with open(os.path.join(self.map_folder, "runs.json"), "w") as f:
            json.dump(runs, f)
        self.test_map = TestMap(self.map_folder)
        self.project.simulation_project.get_omnetpp_project = lambda: None
        types = lambda texts, omnetpp_project, packages=None: ({path: {"inet.X"} for path in texts}, {})
        with unittest.mock.patch("opp_repl.test.test_map.select.read_ned_declared_types", types), \
             unittest.mock.patch("opp_repl.test.test_map.select._check_ned_duplicates", lambda *args: None):
            selected, selection = self.select({"src/X.ned": "package inet;\nsimple X {}\n"})
        self.assertEqual(selected, {"r2"})
        self.assertEqual([reason.rule for _, reason in selection.entries], ["N6"])
        # an unsupported run (#UNSUPPORTED, no profile) started no simulation, so it read no NED file
        runs["r2"]["unsupported"] = "mid-script tc qdisc"
        with open(os.path.join(self.map_folder, "runs.json"), "w") as f:
            json.dump(runs, f)
        self.test_map = TestMap(self.map_folder)
        self.assertEqual(self.test_map.get_own_program_runs(), 0)
        with unittest.mock.patch("opp_repl.test.test_map.select.read_ned_declared_types", types), \
             unittest.mock.patch("opp_repl.test.test_map.select._check_ned_duplicates", lambda *args: None):
            selected, selection = self.select({"src/X.ned": "package inet;\nsimple X {}\n"})
        self.assertEqual(selected, set())

    def test_the_names_of_lambdas(self):
        from opp_repl.test.test_map.select import _is_lambda
        for name in ("inet::foo()::$_0::operator()() const", "inet::foo()::'lambda'()::operator()() const", "inet::foo()::'lambda0'(int)::operator()(int) const",
                     "inet::foo()::{lambda()#1}::operator()() const", "_ZZN4inet3fooEvENK3$_0clIiEEDaT_",
                     "_ZZNK4inet3Foo3barEvENK3$_12clIPiEEDaRKT_"):
            self.assertTrue(_is_lambda(name), name)
        for name in ("inet::Foo::operator()() const", "inet::lambda(int)", "_ZN4inet3FooclEv", "_ZN4inet3fooEv"):
            self.assertFalse(_is_lambda(name), name)

    def test_the_names_of_constructors_and_destructors(self):
        for name in ("_ZN4inet3FooC2Ev", "_ZN4inet3FooD0Ev", "_ZN4inet4sctp20SctpHeaderSerializerC2EPKc", "_ZN1AC2IiEET_",
                     "_ZNSt6vectorIiSaIiEED2Ev", "_ZN1XILi3EEC2Ev", "_ZN4inet5units5valueIlNS0_5units1bEEC2ERKl", "x.cc:_ZN1AD1Ev",
                     "_ZN4inet18DelayedInitializerINS_13physicallayer14Ieee80211HtmcsEEC2ESt8functionIFPS2_vEE"):
            self.assertTrue(is_constructor_or_destructor(name), name)
        for name in ("_ZNK4inet13physicallayer19Ieee802154UwbIrMode6make_sEv", "_ZN4inet17InitStageRegistry12addInitStageEPKNS_9InitStageE",
                     "x.cc:_ZN4inet12_GLOBAL__N_119__onstartup_func_15Ev", "_ZN1XILi3EE3getEv", "_ZN4inet5C1E2x3getEv", "_Z1kv", "main"):
            self.assertFalse(is_constructor_or_destructor(name), name)

    def test_a_kind_that_names_the_files_of_its_ci_jobs(self):
        project = FakeProject(self.root)
        project.test_parameters = dict(project.test_parameters, fingerprint={"store": "store.json", "test_selection": {"ci_files": [r"^\.github/workflows/fingerprint\.yml$"]}})
        self.project = ProjectInfo(project)
        rules = lambda reasons: [reason.rule for reason in reasons]
        # another workflow: all tests of the kinds that name no files, none of the fingerprint tests
        _, other = self.select({".github/workflows/other.yml": "x\n"})
        self.assertEqual((other.everything, other.kinds, rules(other.unnamed_kinds)), ([], {}, ["H6"]))
        self.assertEqual(rules(_get_kind_reasons("fingerprint", self.project, [other], {})), [])
        self.assertEqual(rules(_get_kind_reasons("statistical", self.project, [other], {})), ["H6"])
        os.remove(os.path.join(self.root, ".github/workflows/other.yml"))
        # the own workflow of the fingerprint tests: all of them, and it is a workflow file for the other kinds
        _, own = self.select({".github/workflows/fingerprint.yml": "x\n"})
        self.assertEqual(rules(_get_kind_reasons("fingerprint", self.project, [own], {})), ["H6"])
        self.assertEqual(rules(_get_kind_reasons("unit", self.project, [own], {})), ["H6"])
        os.remove(os.path.join(self.root, ".github/workflows/fingerprint.yml"))
        # a CI file of the project that no workflow of the fingerprint tests names: all tests of the kinds that name
        # no files, none of the fingerprint tests
        _, script = self.select({"_scripts/ci/build.sh": "x\n"})
        self.assertEqual((script.everything, script.kinds, rules(script.unnamed_kinds)), ([], {}, ["H6"]))
        self.assertEqual(rules(_get_kind_reasons("fingerprint", self.project, [script], {})), [])
        self.assertEqual(rules(_get_kind_reasons("unit", self.project, [script], {})), ["H6"])

    def test_a_ci_file_selects_the_kinds_whose_ci_jobs_use_it(self):
        project = FakeProject(self.root)
        project.ci_files = [r"^_scripts/ci/", r"^\.github/actions/"]
        project.test_parameters = dict(project.test_parameters,
                                       fingerprint={"store": "store.json", "test_selection": {"ci_files": [r"^\.github/workflows/fingerprint\.yml$"]}},
                                       unit={"defaults": {"test_folder": "tests/unit"}, "test_selection": {"ci_files": [r"^\.github/workflows/unit\.yml$"]}})
        self.project = ProjectInfo(project)
        write_files(self.root, {
            # a workflow names a script and an action with the path of the checkout of the job
            ".github/workflows/fingerprint.yml": "run: $GITHUB_WORKSPACE/project/_scripts/ci/build.sh\nuses: ./project/.github/actions/setup\n",
            # a comment names no file
            ".github/workflows/unit.yml": "# as in fingerprint.yml\nrun: $GITHUB_WORKSPACE/project/_scripts/ci/build-tree.sh\n",
            # a script names a script of its folder by its name
            "_scripts/ci/build.sh": "source \"$(dirname \"$0\")/common.sh\"\n",
            "_scripts/ci/common.sh": "x=1\n",
            "_scripts/ci/build-tree.sh": "y=1\n",
            ".github/actions/setup/action.yml": "run: $GITHUB_WORKSPACE/project/_scripts/ci/tool.sh\n",
            "_scripts/ci/tool.sh": "z=1\n",
            # a workflow that runs no test, and its script
            ".github/workflows/other.yml": "run: _scripts/ci/cleanup.sh\n",
            "_scripts/ci/cleanup.sh": "w=1\n"})
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "ci")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        fingerprint = {".github/workflows/fingerprint.yml", "_scripts/ci/build.sh", "_scripts/ci/common.sh", ".github/actions/setup/action.yml", "_scripts/ci/tool.sh"}
        self.assertEqual(get_ci_file_kinds(self.project, Side(self.root, WORKTREE)),
                         {**{path: {"fingerprint"} for path in fingerprint}, ".github/workflows/unit.yml": {"unit"}, "_scripts/ci/build-tree.sh": {"unit"}})
        # a script that the fingerprint jobs use through another script: all fingerprint tests, no unit test
        _, common = self.select({"_scripts/ci/common.sh": "x=2\n"})
        self.assertEqual((common.everything, list(common.kinds)), ([], ["fingerprint"]))
        self.assertEqual(common.kinds["fingerprint"].detail, "a file that the CI jobs of the fingerprint tests use")
        # a script that only a workflow without tests runs: no test
        _, cleanup = self.select({"_scripts/ci/common.sh": "x=1\n", "_scripts/ci/cleanup.sh": "w=2\n"})
        self.assertEqual((cleanup.everything, cleanup.kinds), ([], {}))
        # a removed script that the action names: the kinds that use the action
        _, removed = self.select({"_scripts/ci/cleanup.sh": "w=1\n", "_scripts/ci/tool.sh": None})
        self.assertEqual(list(removed.kinds), ["fingerprint"])

    def test_the_probe_is_the_test_with_the_shortest_time(self):
        from opp_repl.test.test_map.select import KindSelection, _add_probe
        one, two, three = (f"fingerprint:examples/omnetpp.ini:{config}:#0:1s:tplx" for config in ("One", "Two", "Three"))
        self.test_map.runs["r1"]["elapsed"] = 3.0
        self.test_map.runs["r2"]["elapsed"] = 1.0
        reason = Reason("H6", "_scripts/ci/build.sh", "a file that the CI jobs of the fingerprint tests use, so a probe of them", "A..C")
        def probe(kind="fingerprint", tests=None, selected=()):
            kind_selection = KindSelection(kind, tests=tests)
            kind_selection.selected = {key: [Reason("R2", None, None, None)] for key in selected}
            _add_probe(kind_selection, self.test_map, reason)
            self.assertIs(kind_selection.probe, reason)
            return kind_selection
        # no selected test: the test with the shortest time, and a test without a time comes last
        kind_selection = probe()
        self.assertEqual(list(kind_selection.selected), [two])
        self.assertEqual(kind_selection.selected[two][0].detail, reason.detail + ": the test with the shortest time in the map")
        self.assertEqual(list(probe(tests=[one, three]).selected), [one])
        # a selected test at C, or a test that the map does not know, runs the jobs
        self.assertEqual(list(probe(selected=[one]).selected), [one])
        self.assertEqual(list(probe(tests=[one, "fingerprint:new"]).selected), [])
        # a selected test that is not at C does not run
        self.assertEqual(list(probe(tests=[one], selected=[three]).selected), [three, one])
        # no test of the map: all tests
        self.assertIs(probe(kind="smoke").everything, reason)
        # a run that ended with an error (the store can expect it) comes after a run with the exit code 0
        self.test_map.runs["r2"]["exit_code"] = 1
        self.assertEqual(list(probe().selected), [one])
        # the exit code comes before the time: r3 has no time
        self.assertEqual(list(probe(tests=[two, three]).selected), [three])
        # without a test whose runs ended with the exit code 0, the shortest test
        self.test_map.runs["r3"]["exit_code"] = 1
        self.assertEqual(list(probe(tests=[two, three]).selected), [two])

    def test_a_kind_with_a_probe_of_its_ci_jobs(self):
        project = FakeProject(self.root)
        project.test_parameters = dict(project.test_parameters,
                                       fingerprint={"store": "store.json", "test_selection": {"ci_files": [r"^\.github/workflows/fingerprint\.yml$"], "ci_probe": True}})
        self.project = ProjectInfo(project)
        write_files(self.root, {".github/workflows/fingerprint.yml": "run: _scripts/ci/build.sh\n", "_scripts/ci/build.sh": "x=1\n"})
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "ci")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        _, side = self.select({"_scripts/ci/build.sh": "x=2\n"})
        self.assertEqual((side.everything, side.kinds, list(side.probe_kinds)), ([], {}, ["fingerprint"]))
        self.assertTrue(_describe_note(side.files[0][3]["H6"]).endswith(", a probe of the fingerprint tests"))
        # the whole selection: the store holds only config One, and the run of config Three did not end normally
        with open(os.path.join(self.map_folder, "header.json"), "w") as f:
            json.dump(dict(MAP_FILES["header.json"], commit=self.map_commit), f)
        with unittest.mock.patch("opp_repl.test.test_map.find.find_test_map", lambda simulation_project, base, map_folder: map_folder), \
             unittest.mock.patch("opp_repl.test.test_map.select.get_environment_differences", lambda test_map, simulation_project: []):
            selection = select_tests(project, map_folder=self.map_folder, kinds=["fingerprint", "unit"])
        self.assertEqual(selection.get_selected_tests("fingerprint"), ["fingerprint:examples/omnetpp.ini:One:#0:1s:tplx"])
        self.assertEqual(selection.to_dict()["kinds"]["fingerprint"]["probe"], f"H6 _scripts/ci/build.sh: {side.probe_kinds['fingerprint'].detail} (A..C)")
        # the unit tests name no CI files: all of them
        self.assertEqual(selection.get_kind("unit").everything.rule, "H6")

    def test_a_build_file_selects_all(self):
        _, selection = self.select({"src/makefrag": "X = 1\n"})
        self.assertEqual([reason.rule for reason in selection.everything], ["R11"])

    def test_a_changed_timestamp_selects_nothing(self):
        entries = json.loads(SOURCES["store.json"])
        entries[0]["timestamp"] = 2
        _, selection = self.select({"store.json": json.dumps(entries)})
        self.assertEqual(selection.tests, [])

    def make_statistics_pins(self):
        # a statistics repository with two pins, of which the second changes the result of config One,
        # and a .opp file in the map commit that pins the first
        statistics = os.path.join(self.root, "statistics")
        os.makedirs(statistics)
        files = {f"examples/omnetpp.ini-{config}-#0.sca": f"scalar x y {value}\n" for config, value in [("One", 1), ("Two", 2)]}
        old_ref = make_repository(statistics, files)
        write_files(statistics, {"examples/omnetpp.ini-One-#0.sca": "scalar x y 5\n"})
        git(statistics, "commit", "-q", "-a", "-m", "second")
        new_ref = git(statistics, "rev-parse", "HEAD")
        write_files(self.root, {".gitignore": "/statistics\n", "fake.opp": self.opp_text(old_ref)})
        git(self.root, "add", ".gitignore", "fake.opp")
        git(self.root, "commit", "-q", "-m", "pin")
        self.map_commit = git(self.root, "rev-parse", "HEAD")
        return old_ref, new_ref

    def opp_text(self, ref, mode="release"):
        parameters = {"statistical": {"defaults": {"mode": mode}, "baseline": {"repository": "x/statistics", "ref": ref, "folder": "statistics"}}}
        return f"SimulationProject(name=\"fake\", test_parameters={parameters!r})\n"

    def test_a_moved_statistics_pin_selects_the_tests_of_the_changed_results(self):
        old_ref, new_ref = self.make_statistics_pins()
        _, selection = self.select({"fake.opp": self.opp_text(new_ref)})
        self.assertEqual([(kind, key, reason.rule) for kind, key, reason in selection.tests], [("statistical", "statistical:examples/omnetpp.ini:One:#0:1s", "E2")])
        self.assertEqual(selection.kinds, {})

    def test_a_pin_that_the_checkout_does_not_have_selects_all_statistical_tests(self):
        self.make_statistics_pins()
        _, selection = self.select({"fake.opp": self.opp_text("0" * 40)})
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"statistical": "E2"})

    def test_another_statistical_parameter_selects_all_statistical_tests(self):
        old_ref, new_ref = self.make_statistics_pins()
        _, selection = self.select({"fake.opp": self.opp_text(new_ref, mode="debug")})
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"statistical": "E5"})

    def test_the_fields_of_the_selection_select_no_test(self):
        old_ref, new_ref = self.make_statistics_pins()
        def opp_text(ref, test_selection=None, **fields):
            parameters = {"statistical": {"defaults": {"mode": "release"}, "baseline": {"repository": "x/statistics", "ref": ref, "folder": "statistics"}}}
            if test_selection:
                parameters["statistical"]["test_selection"] = test_selection
            return "SimulationProject(name=\"fake\", " + "".join(f"{name}={value!r}, " for name, value in fields.items()) + f"test_parameters={parameters!r})\n"
        # the CI files, the repository of the maps, and the parameters of the selection of a kind
        _, selection = self.select({"fake.opp": opp_text(old_ref, ci_files=["^_scripts/ci/"], test_map_repository={"repository": "x/maps"},
                                                         test_selection={"ci_files": ["^x$"], "ci_probe": True, "always": ["One"]})})
        self.assertEqual((selection.everything, selection.kinds, selection.tests), ([], {}, []))
        # with a moved pin, only the tests whose results changed
        _, selection = self.select({"fake.opp": opp_text(new_ref, test_selection={"ci_probe": True})})
        self.assertEqual([(kind, key, reason.rule) for kind, key, reason in selection.tests], [("statistical", "statistical:examples/omnetpp.ini:One:#0:1s", "E2")])
        # another field still selects all tests
        _, selection = self.select({"fake.opp": opp_text(old_ref, cpp_folders=["src"])})
        self.assertEqual([reason.rule for reason in selection.everything], ["R11"])

    def test_the_switch_of_the_recorded_environments_selects_no_test(self):
        # it writes the environment of each new value into the store, and changes no value
        old_ref, _ = self.make_statistics_pins()
        parameters = {"statistical": {"defaults": {"mode": "release"}, "baseline": {"repository": "x/statistics", "ref": old_ref, "folder": "statistics"}},
                      "fingerprint": {"recorded_with": True}}
        _, selection = self.select({"fake.opp": f"SimulationProject(name=\"fake\", test_parameters={parameters!r})\n"})
        self.assertEqual((selection.everything, selection.kinds, selection.tests), ([], {}, []))

    def test_the_feature_tests_are_selected_by_the_class_of_the_file(self):
        _, selection = self.select({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"feature": "V1", "validation": "V1"})
        _, selection = self.select({"src/a.cc": SOURCES["src/a.cc"], "examples/data.xml": "<y/>\n"})
        self.assertEqual(sorted(selection.kinds), ["feature", "validation"])
        # a file that no run used selects no feature test
        _, selection = self.select({"examples/data.xml": SOURCES["examples/data.xml"], "doc/notes.txt": "x\n"})
        self.assertEqual(selection.kinds, {})

    def test_the_file_of_an_opp_test_selects_the_test(self):
        _, selection = self.select({"tests/unit/A.test": SOURCES["tests/unit/A.test"] + "%activity: x\n"})
        self.assertEqual([(kind, key, reason.rule) for kind, key, reason in selection.tests], [("unit", "unit:tests/unit/A.test", "E6")])

    def test_a_file_that_the_own_code_of_a_test_includes_selects_the_test(self):
        runs, selection = self.select({"tests/unit/Support.h": "#pragma once\nint x;\n"})
        self.assertEqual(runs, {"r2"})

    def test_an_analysis_file_selects_its_chart_tests(self):
        _, selection = self.select({"examples/results.anf": "<analysis version='2'/>\n"})
        self.assertEqual([(kind, key, reason.rule) for kind, key, reason in selection.tests], [("chart", "chart:examples/results.anf:1", "H3")])

    def test_the_python_code_selects_all_chart_and_validation_tests(self):
        _, selection = self.select({"python/x/plot.py": "x = 2\n"})
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"chart": "H2", "validation": "H2"})

    def test_the_opp_tests_at_the_target_also_hold_a_new_test(self):
        write_files(self.root, {"tests/unit/B.test": "%description: new\n", "tests/unit/work/C.test": "%description: scratch\n"})
        from opp_repl.test.test_map.select import _get_test_universe
        tests = _get_test_universe("unit", self.project, Side(self.root, WORKTREE))
        self.assertEqual(tests, ["unit:tests/unit/A.test", "unit:tests/unit/B.test"])

    def test_the_simulation_tests_at_the_target_without_a_build(self):
        from opp_repl.test.test_map.select import _get_test_universe
        side = Side(self.root, WORKTREE)
        # no ini, anf or opp file changed: the tests of the map
        self.assertEqual(_get_test_universe("statistical", self.project, side, self.test_map, ["src/a.cc", "examples/data.xml"]),
                         ["statistical:examples/omnetpp.ini:One:#0:1s", "statistical:examples/omnetpp.ini:Two:#0:1s"])
        self.assertEqual(_get_test_universe("chart", self.project, side, self.test_map, ["src/a.cc"]), ["chart:examples/results.anf:1"])
        # a changed file that can define a test: unknown without the build
        for path in ("examples/omnetpp.ini", "examples/results.anf", "inet.opp"):
            self.assertIsNone(_get_test_universe("statistical", self.project, side, self.test_map, [path]), path)
        # a kind of all or nothing, and a kind that the map does not hold
        self.assertIsNone(_get_test_universe("validation", self.project, side, self.test_map, []))
        self.assertIsNone(_get_test_universe("smoke", self.project, side, self.test_map, []))

    def test_the_support_library_selects_all_tests_of_its_kind(self):
        _, selection = self.select({"tests/unit/lib/L.cc": "int l() { return 1; }\n"})
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"unit": "H4"})

    def test_the_sample_takes_runs_that_the_selection_does_not_give(self):
        from opp_repl.test.test_map.select import KindSelection, _add_sample
        def sample(fraction, seed, tests=None):
            kind_selection = KindSelection("fingerprint", tests=tests)
            kind_selection.selected = {"fingerprint:examples/omnetpp.ini:One:#0:1s:tplx": [Reason("R2", None, None, None)]}
            _add_sample(kind_selection, self.test_map, fraction, seed)
            return {key: [reason.rule for reason in reasons] for key, reasons in kind_selection.selected.items()}
        # r2 and r3 are not selected: half of them is one run, and the seed decides which
        one = sample(0.5, "c1")
        self.assertEqual(len(one), 2)
        self.assertEqual([rules for key, rules in one.items() if "One" not in key], [["V5"]])
        self.assertEqual(sample(0.5, "c1"), one)
        self.assertEqual(len(sample(1, "c1")), 3)
        # a test that is not a test at the target is not in the sample
        self.assertEqual(sample(1, "c1", tests=["fingerprint:examples/omnetpp.ini:Two:#0:1s:tplx"]),
                         {"fingerprint:examples/omnetpp.ini:One:#0:1s:tplx": ["R2"], "fingerprint:examples/omnetpp.ini:Two:#0:1s:tplx": ["V5"]})
        with self.assertRaises(Exception):
            sample(1.5, "c1")

    def test_the_sample_takes_whole_tests_until_their_runs_reach_the_part(self):
        from opp_repl.test.test_map.select import KindSelection, _add_sample
        charts = {"chart:examples/results.anf:1": ["r1", "r2"], "chart:examples/results.anf:2": ["r2", "r3"],
                  "chart:examples/results.anf:3": ["r3", "r4"], "chart:examples/results.anf:4": ["r1"]}
        self.test_map.tests["chart"] = charts
        def sample(fraction, seed, selected=()):
            kind_selection = KindSelection("chart")
            kind_selection.selected = {key: [Reason("R2", None, None, None)] for key in selected}
            _add_sample(kind_selection, self.test_map, fraction, seed)
            return {key for key, reasons in kind_selection.selected.items() if reasons[-1].rule == "V5"}
        for fraction in (0.25, 0.5):
            for seed in range(20):
                # 1 or 2 of the 4 runs: the first random test with all its runs, then only tests that do not go over the
                # part, and each test whose runs are in the sample; all tests of a run would be 2 or 3 charts with 3 or 4 runs
                keys = sample(fraction, str(seed))
                runs = set().union(*(charts[key] for key in keys))
                self.assertLessEqual(len(runs), 2)
                self.assertEqual(keys, {key for key, key_runs in charts.items() if set(key_runs) <= runs})
                self.assertEqual(sample(fraction, str(seed)), keys)
        # the runs of a selected test are not in the sample, and a test whose other runs are in the sample is
        self.assertEqual(sample(1, "c1", selected=["chart:examples/results.anf:3"]),
                         {"chart:examples/results.anf:1", "chart:examples/results.anf:2", "chart:examples/results.anf:4"})

    def test_the_sample_of_a_map_with_times_takes_whole_tests_until_their_time_reaches_the_part(self):
        import random
        from opp_repl.test.test_map.select import KindSelection, _add_sample
        # 10 charts of 1 s and a chart of 90 s; t0 has no time, so it counts as the median time (1 s). 5% of the 100 s is
        # 5 s: the sample takes 5 charts of 1 s, and the chart of 90 s never goes into it, also not as the first test
        times = {f"t{i}": 1.0 for i in range(10)}
        times.update(t0=None, heavy=90.0)
        for run_id, elapsed in times.items():
            self.test_map.runs[run_id] = {"elapsed": elapsed}
        self.test_map.tests["chart"] = {f"chart:examples/results.anf:{run_id}": [run_id] for run_id in times}
        heavy_first = 0
        for seed in range(50):
            kind_selection = KindSelection("chart")
            kind_selection.selected = {}
            _add_sample(kind_selection, self.test_map, 0.05, str(seed))
            self.assertEqual(len(kind_selection.selected), 5)
            self.assertNotIn("chart:examples/results.anf:heavy", kind_selection.selected)
            self.assertTrue(all(reasons[0].detail.endswith(", 5 of 100 s") for reasons in kind_selection.selected.values()))
            order = random.Random(f"{seed}:chart").sample(sorted(self.test_map.tests["chart"]), len(times))
            heavy_first += order[0] == "chart:examples/results.anf:heavy"
        # the seeds include a sample whose first random test is the chart of 90 s
        self.assertGreater(heavy_first, 0)

    def add_release_only_block(self, names=[], includes=[]):
        with open(os.path.join(self.map_folder, "release-only.json"), "w") as f:
            json.dump({"blocks": [{"path": "src/a.h", "lines": [2, 4], "names": names, "includes": includes, "inside_function": False, "runs": ["r1"]}]}, f)
        self.test_map = TestMap(self.map_folder)

    def test_a_function_that_a_release_only_block_names_also_selects_the_runs_of_the_block(self):
        self.add_release_only_block(names=["h"])
        runs, selection = self.select({"src/b.cc": SOURCES["src/b.cc"].replace("return 3;", "return 4;")})
        self.assertEqual(runs, {"r1", "r2"})
        self.assertEqual([reason.rule for _, reason in selection.entries], ["R2", "R-NDEBUG"])

    def test_a_file_that_a_release_only_block_includes_selects_the_runs_of_the_block(self):
        self.add_release_only_block(includes=["examples/data.xml"])
        runs, selection = self.select({"examples/data.xml": "<y/>\n"})
        self.assertEqual(runs, {"r1", "r2"})
        self.assertIn("R-NDEBUG", [reason.rule for _, reason in selection.entries])

    def select_runs(self, files):
        # the whole selection of the changes in the working tree, and the rules of each run of the map by its key
        write_files(self.root, files)
        with open(os.path.join(self.map_folder, "header.json"), "w") as f:
            json.dump(dict(MAP_FILES["header.json"], commit=self.map_commit), f)
        with unittest.mock.patch("opp_repl.test.test_map.find.find_test_map", lambda simulation_project, base, map_folder: map_folder), \
             unittest.mock.patch("opp_repl.test.test_map.select.get_environment_differences", lambda test_map, simulation_project: []):
            selection = select_tests(FakeProject(self.root), map_folder=self.map_folder, kinds=["fingerprint"])
        return {run_id: [reason.rule for reason in selection.get_run_reasons(self.test_map.runs[run_id]["key"])] for run_id in self.test_map.run_ids}, selection

    def test_a_body_change_selects_the_run_of_the_function(self):
        # r3 did not end normally, so each selection selects it
        runs, selection = self.select_runs({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        self.assertEqual(runs, {"r1": ["R2"], "r2": [], "r3": ["4.3"]})
        self.assertEqual([reason.detail for reason in selection.get_run_reasons("fingerprint:examples/omnetpp.ini:Four:#0:1s")], ["the run is not in the map"])

    def test_a_change_of_the_test_harness_selects_no_run(self):
        # a store entry selects its test (E1), and a file of the CI jobs selects all tests (H6), but no run
        entries = json.loads(SOURCES["store.json"])
        entries[0]["fingerprint"] = "2222-2222"
        runs, selection = self.select_runs({"store.json": json.dumps(entries), "_scripts/ci/build.sh": "x\n"})
        self.assertEqual(runs, {"r1": [], "r2": [], "r3": ["4.3"]})
        self.assertEqual(selection.get_kind("fingerprint").everything.rule, "H6")

    def test_a_change_outside_the_bodies_of_a_source_selects_all_runs(self):
        runs, _ = self.select_runs({"src/a.cc": "#include <vector>\n" + SOURCES["src/a.cc"]})
        self.assertEqual(runs, {"r1": ["R6"], "r2": ["R6"], "r3": ["R6"]})

    def simulation_task(self, config, ini_record_eventlog=False, **kwargs):
        # a simulation of the ini file of the map, with the sim time limit 1s of the runs of the map in the ini file
        from opp_repl.simulation.config import SimulationConfig
        from opp_repl.simulation.task import SimulationTask
        simulation_config = SimulationConfig(None, "examples", "omnetpp.ini", config, sim_time_limit="1s", record_eventlog=ini_record_eventlog)
        return SimulationTask(simulation_config=simulation_config, run_number=0, **kwargs)

    def set_run_keys(self, kind, elapsed=None):
        # makes the runs of the map runs of another kind, with times
        runs = {run_id: dict(run, key=run["key"].replace("fingerprint:", kind + ":"), kind=kind) for run_id, run in MAP_FILES["runs.json"].items()}
        for run_id, time in (elapsed or {}).items():
            runs[run_id]["elapsed"] = time
        with open(os.path.join(self.map_folder, "runs.json"), "w") as f:
            json.dump(runs, f)

    def rules(self, reasons):
        return [reason.rule if reason.rule != "4.3" else reason.detail for reason in reasons]

    def test_a_simulation_has_the_reasons_of_the_run_with_its_key(self):
        self.set_run_keys("statistical")
        _, selection = self.select_runs({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("One"), selection)), ["R2"])
        self.assertEqual(get_simulation_reasons(self.simulation_task("Two"), selection), [])
        # the run of Three did not end normally
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Three"), selection)), ["the run of the map did not end normally"])

    def test_a_fingerprint_run_or_another_sim_time_limit_does_not_stand_for_a_simulation(self):
        # decision D1: the fingerprint tests turn off the statistics
        _, selection = self.select_runs({})
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Two"), selection)), ["no chart or statistical run of the map has the key of the simulation"])
        self.assertEqual(get_simulation_reasons(self.simulation_task("Two"), selection, kinds=("fingerprint",)), [])
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Two", sim_time_limit="2s"), selection, kinds=("fingerprint",))),
                         ["no fingerprint run of the map has the key of the simulation"])

    def test_an_argument_unlike_the_runs_of_the_map_selects_the_simulation(self):
        self.set_run_keys("chart")
        _, selection = self.select_runs({})
        self.assertEqual(get_simulation_reasons(self.simulation_task("Two"), selection), [])
        for kwargs, detail in [({"cpu_time_limit": "5s"}, "a CPU time limit (-T) can stop the run at a point that is not deterministic"),
                               ({"user_interface": "Qtenv"}, "the user interface Qtenv is interactive"),
                               ({"break_at_event_number": 10}, "the run starts in a debugger"),
                               ({"record_eventlog": True}, "the eventlog calls str() of the objects of the model, and the runs of the map do not record it"),
                               ({"record_pcap": True}, "the PCAP recorder and the computed checksums run code that the runs of the map do not run"),
                               ({"inifile_entries": ["**.x = 1"]}, "extra ini entries: **.x = 1")]:
            self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Two", **kwargs), selection)), [detail])
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Two"), selection, extra_args=True)), ["extra arguments of the command line"])

    def test_an_eventlog_in_the_ini_file_needs_a_chart_run(self):
        self.set_run_keys("statistical")
        _, selection = self.select_runs({})
        self.assertEqual(self.rules(get_simulation_reasons(self.simulation_task("Two", ini_record_eventlog=True), selection)),
                         ["the ini file turns on the eventlog, which the statistical tests turn off, and no other run of the map has the key of the simulation"])
        self.set_run_keys("chart")
        _, selection = self.select_runs({})
        self.assertEqual(get_simulation_reasons(self.simulation_task("Two", ini_record_eventlog=True), selection), [])

    def test_select_simulation_tasks_keeps_the_selected_simulations_with_the_times_of_their_runs(self):
        self.set_run_keys("statistical", elapsed={"r1": 3.0, "r2": 5.0})
        _, selection = self.select_runs({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        tasks = [self.simulation_task(config) for config in ("One", "Two", "Three", "Four")]
        multiple_simulation_tasks = types.SimpleNamespace(tasks=list(tasks))
        select_simulation_tasks(multiple_simulation_tasks, selection)
        # One: R2; Three: did not end normally; Four: not in the map
        self.assertEqual([task.simulation_config.config for task in multiple_simulation_tasks.tasks], ["One", "Three", "Four"])
        # Three and Four have no time: the median, 4 s
        self.assertEqual([task.split_weight for task in tasks], [3.0, 5.0, 4.0, 4.0])
        self.assertEqual(multiple_simulation_tasks.split_total_weight, 16.0)

    def test_run_simulations_runs_only_the_selected_simulations(self):
        from opp_repl.simulation import task as task_module
        self.set_run_keys("statistical")
        _, selection = self.select_runs({"src/a.cc": SOURCES["src/a.cc"].replace("return 1;", "return 5;")})
        calls = []
        def get_test_selection_for_run(simulation_project, changes, **kwargs):
            calls.append((changes, kwargs))
            return selection
        def run(tasks, **kwargs):
            calls.append(sorted(kwargs))
            return [task.simulation_config.config for task in tasks.tasks]
        def get_simulation_tasks(**kwargs):
            tasks = types.SimpleNamespace(tasks=[self.simulation_task(config) for config in ("One", "Two")])
            tasks.run = lambda **kwargs: run(tasks, **kwargs)
            return tasks
        with unittest.mock.patch.object(task_module, "get_simulation_tasks", get_simulation_tasks), \
             unittest.mock.patch("opp_repl.test.test_map.select.get_test_selection_for_run", get_test_selection_for_run):
            self.assertEqual(task_module.run_simulations(simulation_project="P", changes="worktree", test_map="M"), ["One"])
            self.assertEqual(calls, [("worktree", {"test_map": "M", "ignore_environment": False, "kinds": ["chart", "statistical"], "what": "simulations"}), ["simulation_project"]])
            # extra arguments of Python select all simulations; without changes, no selection
            self.assertEqual(task_module.run_simulations(simulation_project="P", changes="worktree", append_args=["--x"]), ["One", "Two"])
            del calls[:]
            self.assertEqual(task_module.run_simulations(simulation_project="P"), ["One", "Two"])
            self.assertEqual(calls, [["simulation_project"]])

    def test_the_config_discovery_reads_the_eventlog_of_the_ini_file(self):
        from opp_repl.simulation.project import SimulationProject
        write_files(self.root, {"examples/eventlog.ini": "[General]\nnetwork = N\nrecord-eventlog = true\n[Config A]\n[Config B]\nrecord-eventlog = false\n"
                                                         "[Config C]\nextends = B\n[Config D]\nrecord-eventlog = ${e=false,true}\n"})
        project = types.SimpleNamespace(get_num_runs_in_configs=lambda ini_path, configs, mode, errors=None: {config: 1 for config in configs}, get_full_path=lambda path: os.path.join(self.root, path),
                                        emulation_working_directory_filter=None)
        configs = SimulationProject.collect_ini_file_simulation_configs(project, os.path.join(self.root, "examples/eventlog.ini"))
        self.assertEqual({config.config: config.record_eventlog for config in configs}, {"General": True, "A": True, "B": False, "C": False, "D": True})

class BaselineTrailerTestCase(unittest.TestCase):
    """
    Rules E2 and E3 for the trailer form of a baseline entry: the map commit A has a mark in the
    statistics repository, and a series commit C names a new baseline in its trailer.
    """

    ONE = "statistical:examples/omnetpp.ini:One:#0:1s"
    TWO = "statistical:examples/omnetpp.ini:Two:#0:1s"

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        folder = os.path.realpath(self.folder.name)
        self.statistics = os.path.join(folder, "statistics.git")
        os.makedirs(self.statistics)
        files = {f"examples/omnetpp.ini-{config}-#0.sca": f"scalar x y {value}\n" for config, value in [("One", 1), ("Two", 2)]}
        self.first = make_repository(self.statistics, files)
        git(self.statistics, "branch", "-M", "master")
        self.root = os.path.join(folder, "demo")
        os.makedirs(self.root)
        entry = {"repository": "file://" + self.statistics, "folder": "statistics", "trailer": "Statistical-Baseline"}
        self.parameters = {"statistical": {"baseline": entry}}
        self.map_commit = make_repository(self.root, {".gitignore": "/statistics\n", "demo.opp": f"SimulationProject(test_parameters={self.parameters!r})\n"})
        git(self.root, "branch", "-M", "master")
        # the mark of the map commit, and a baseline branch whose commit changes the result of One
        git(self.statistics, "commit", "-q", "--allow-empty", "-m", f"Baseline of demo\n\nBaseline-Of: {self.map_commit} {self.first}")
        git(self.statistics, "checkout", "-q", "-b", "series", self.first)
        write_files(self.statistics, {"examples/omnetpp.ini-One-#0.sca": "scalar x y 5\n"})
        git(self.statistics, "commit", "-q", "-a", "-m", "second")
        self.second = git(self.statistics, "rev-parse", "HEAD")
        git(self.statistics, "checkout", "-q", "master")
        self.test_map = types.SimpleNamespace(tests={"statistical": {self.ONE: None, self.TWO: None}})

    def commit(self, pin=None):
        # a commit of a series, which is not on the target branch master
        git(self.root, "checkout", "-q", "-B", "series", self.map_commit)
        write_files(self.root, {"source.txt": "change\n"})
        git(self.root, "add", "source.txt")
        git(self.root, "commit", "-q", "-m", "change" + (f"\n\nStatistical-Baseline: {pin}" if pin else ""))
        return git(self.root, "rev-parse", "HEAD")

    def select(self, end, clone=True):
        from opp_repl.simulation.project import SimulationProject
        if clone:
            git(self.root, "clone", "-q", "--no-checkout", "file://" + self.statistics, "statistics")
        project = ProjectInfo(SimulationProject(name="demo", root_folder=self.root, test_parameters=self.parameters))
        selection = SideSelection(self.test_map, "A..C")
        select_baseline_trailers(selection, project, self.map_commit, end)
        return selection

    def test_a_pin_trailer_selects_the_tests_of_the_changed_results(self):
        end = self.commit(pin=self.second)
        selection = self.select(end)
        self.assertEqual([(kind, key, reason.rule) for kind, key, reason in selection.tests], [("statistical", self.ONE, "E2")])
        self.assertIn("Statistical-Baseline of " + end[:10], str(selection.tests[0][2]))
        self.assertEqual(selection.kinds, {})

    def test_a_commit_without_a_trailer_selects_no_statistical_test(self):
        selection = self.select(self.commit())
        self.assertEqual((selection.tests, selection.kinds), ([], {}))

    def test_a_missing_checkout_selects_all_statistical_tests(self):
        selection = self.select(self.commit(pin=self.second), clone=False)
        self.assertEqual({kind: reason.rule for kind, reason in selection.kinds.items()}, {"statistical": "E2"})

    def test_a_kind_that_the_map_does_not_hold_is_not_resolved(self):
        self.test_map.tests = {"fingerprint": {}}
        selection = self.select(self.commit(pin=self.second), clone=False)
        self.assertEqual((selection.tests, selection.kinds), ([], {}))

class SmokeTestTimeLimitsTestCase(unittest.TestCase):
    """The bound of the smoke tests from the store of the simulation-time limits (decision D2c)."""
    def test_the_limits_of_a_config_with_and_without_a_value(self):
        from opp_repl.test.smoke import SMOKE_TEST_SAFETY_CPU_TIME_LIMIT, get_smoke_test_time_limits
        limits = {("examples", "omnetpp.ini", "Fast", 0): "0.5s", ("examples", "omnetpp.ini", "Short", 0): None}
        sim_time_limit, cpu_time_limit = get_smoke_test_time_limits(None, cpu_time_limit="1s", sim_time_limits=limits)
        def config(name, limit=None):
            return types.SimpleNamespace(working_directory="examples", ini_file="omnetpp.ini", config=name, sim_time_limit=limit)
        self.assertEqual((sim_time_limit(config("Fast"), 0), cpu_time_limit(config("Fast"), 0)), ("0.5s", SMOKE_TEST_SAFETY_CPU_TIME_LIMIT))
        # a run that ends by itself keeps the limit of its config
        self.assertEqual((sim_time_limit(config("Short", "10s"), 0), cpu_time_limit(config("Short"), 0)), ("10s", SMOKE_TEST_SAFETY_CPU_TIME_LIMIT))
        # a config without a value keeps the CPU-time limit
        self.assertEqual((sim_time_limit(config("Other"), 0), cpu_time_limit(config("Other"), 0)), (None, "1s"))
        self.assertEqual(get_smoke_test_time_limits(types.SimpleNamespace(test_parameters={}), cpu_time_limit="1s"), (None, "1s"))

class StatisticalTestTimeLimitsTestCase(unittest.TestCase):
    """The limit of a statistical test and of its update from the store of the simulation-time limits."""
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def get_limits(self, test_parameters, **kwargs):
        # the limits of the tasks of the test and of the update for a project with three configs
        from opp_repl.simulation.config import SimulationConfig
        from opp_repl.simulation.project import SimulationProject
        from opp_repl.test.statistical import get_statistical_test_sim_time_limit, get_statistical_test_tasks, get_update_statistical_result_tasks
        simulation_project = SimulationProject(name="demo", root_folder=self.folder.name, test_parameters=test_parameters)
        simulation_configs = [SimulationConfig(simulation_project, "examples", "omnetpp.ini", config, sim_time_limit=limit, num_runs=2)
                              for config, limit in [("Long", "10000s"), ("Other", "10s"), ("Endless", None)]]
        kwargs = {"sim_time_limit": get_statistical_test_sim_time_limit, **kwargs}
        results = []
        for get_tasks in (get_statistical_test_tasks, get_update_statistical_result_tasks):
            multiple_tasks = get_tasks(simulation_project=simulation_project, simulation_configs=simulation_configs, **kwargs)
            results.append([getattr(task, "simulation_task", task).get_sim_time_limit() for task in multiple_tasks.tasks])
        self.assertEqual(results[0], results[1])
        return results[0]

    def write_store(self):
        write_files(self.folder.name, {"limits.json": json.dumps([{"working_directory": "examples", "ini_file": "omnetpp.ini", "config": config, "run_number": 0, "sim_time_limit": limit}
                                                                 for config, limit in [("Long", "100s"), ("Endless", "5s")]])})
        return {"statistical": {"sim_time_limits": "limits.json"}}

    def test_without_a_store_each_config_keeps_the_limit_of_its_ini_file(self):
        self.assertEqual(self.get_limits({}, run_number=0), ["10000s", "10s", None])

    def test_a_config_with_a_value_gets_it_and_the_others_keep_their_limit(self):
        self.assertEqual(self.get_limits(self.write_store(), run_number=0), ["100s", "10s", "5s"])

    def test_a_value_is_for_one_run_number(self):
        self.assertEqual(self.get_limits(self.write_store(), run_number=1), ["10000s", "10s", None])

    def test_the_limit_of_the_caller_wins(self):
        self.assertEqual(self.get_limits(self.write_store(), run_number=0, sim_time_limit="1s"), ["1s", "1s", "1s"])

    def test_a_store_that_does_not_exist_is_an_error(self):
        # without the store, the tests would run to other limits than their stored results
        with self.assertRaises(FileNotFoundError):
            self.get_limits({"statistical": {"sim_time_limits": "missing.json"}}, run_number=0)

class FindTestMapTestCase(unittest.TestCase):
    """The map for a base: the newest version of a map repository whose commit is an ancestor of the base, or the nearer local map."""
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.folder.name, "project")
        os.makedirs(self.root)
        self.commits = [make_repository(self.root, {"a.txt": "0\n"})]
        for index in range(1, 4):
            write_files(self.root, {"a.txt": f"{index}\n"})
            git(self.root, "commit", "-q", "-a", "-m", str(index))
            self.commits.append(git(self.root, "rev-parse", "HEAD"))
        # the map repository has the maps of the commits 0 and 2, and later one of a commit of another branch
        self.repository = os.path.join(self.folder.name, "coverage")
        os.makedirs(self.repository)
        make_repository(self.repository, {"map/header.json": json.dumps({"commit": self.commits[0]})})
        for commit in (self.commits[2], "f" * 40):
            write_files(self.repository, {"map/header.json": json.dumps({"commit": commit})})
            git(self.repository, "commit", "-q", "-a", "-m", "map")
        self.project = types.SimpleNamespace(test_map_repository={"repository": "x/coverage", "folder": "../coverage"},
                                             get_full_path=lambda path: os.path.normpath(os.path.join(self.root, path)))

    def tearDown(self):
        self.folder.cleanup()

    def header_commit(self, folder):
        with open(os.path.join(folder, "header.json")) as f:
            return json.load(f)["commit"]

    def test_the_newest_ancestor_of_the_repository(self):
        from opp_repl.test.test_map.find import find_test_map
        self.assertEqual(self.header_commit(find_test_map(self.project, self.commits[3])), self.commits[2])
        self.assertEqual(self.header_commit(find_test_map(self.project, self.commits[1])), self.commits[0])

    def test_the_nearer_local_map_wins(self):
        from opp_repl.test.test_map.find import find_test_map
        write_files(self.root, {"coverage/test-map/map/header.json": json.dumps({"commit": self.commits[3]})})
        self.assertEqual(self.header_commit(find_test_map(self.project, self.commits[3])), self.commits[3])

class CheckTestSelectionTestCase(unittest.TestCase):
    def test_the_outcomes_of_a_result_file(self):
        from opp_repl.test.test_map.check import read_test_outcomes
        data = {"result": "FAIL", "results": [{"result": "PASS", "expected": True, "results": [
            {"result": "PASS", "expected": True, "test_map_key": "fingerprint:a.ini:A:#0:1s:tplx"},
            {"result": "FAIL", "expected": False, "test_map_key": "fingerprint:a.ini:A:#0:1s:~tNl"}]}]}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(data, f)
        try:
            self.assertEqual(read_test_outcomes(f.name), {"fingerprint:a.ini:A:#0:1s:tplx": ("PASS", True), "fingerprint:a.ini:A:#0:1s:~tNl": ("FAIL", False)})
        finally:
            os.remove(f.name)

class TopLevelItemsTestCase(unittest.TestCase):
    def items(self, text):
        return [(kind, first, last) for kind, first, last, _ in get_top_level_items(tokenize_cpp_lines(text))]

    def test_functions_declarations_and_directives(self):
        text = ('#include "a.h"\nnamespace inet {\nRegister_Class(X)\nstatic int count = 0;\nX::X(int a) : b(a), c{a}\n{\n    f([] { return 1; });\n}\n'
                'X& X::operator=(const X& o) { return *this; }\nauto h() -> int { return 2; }\nauto l = [](int x) { return x; };\nclass L { int x; };\n} // namespace inet\n')
        self.assertEqual(self.items(text), [("directive", 1, 1), ("other", 3, 3), ("other", 4, 4), ("function", 5, 8), ("function", 9, 9),
                                            ("function", 10, 10), ("other", 11, 11), ("other", 12, 12)])

    def test_unbalanced_braces_give_no_structure(self):
        self.assertIsNone(get_top_level_items(tokenize_cpp_lines("namespace inet {\nvoid f() {\n")))

class ReleaseOnlyTestCase(unittest.TestCase):
    """The release-only blocks of rule R-NDEBUG."""
    def blocks(self, text, texts=None):
        macros = find_release_dependent_macros(texts or [text])
        return sorted(find_release_only_blocks(text, macros))

    def test_the_branches_that_only_a_release_build_compiles(self):
        text = "#ifdef NDEBUG\na();\n#else\nb();\n#endif\n#ifndef NDEBUG\nc();\n#else\nd();\n#endif\n#if !defined(NDEBUG)\ne();\n#endif\n"
        self.assertEqual(self.blocks(text), [(1, 3), (8, 10)])

    def test_a_macro_that_depends_on_NDEBUG(self):
        # a guard around the definition, and a conditional on the macro in another file
        header = "#ifndef CHECK\n#ifdef NDEBUG\n#define CHECK 0\n#else\n#define CHECK 1\n#endif\n#endif\n"
        user = "#if CHECK\nf();\n#else\ng();\n#endif\n"
        self.assertEqual(find_release_dependent_macros([header, user])["CHECK"], {"release": ("defined", "0"), "debug": ("defined", "1")})
        self.assertEqual(self.blocks(user, [header, user]), [(3, 5)])
        self.assertEqual(self.blocks(header, [header, user]), [(2, 4)])

    def test_conditions_without_NDEBUG_give_no_block(self):
        text = "#if defined(A)\na();\n#elif defined(B)\nb();\n#else\nc();\n#endif\n#ifdef NDEBUG\n#if defined(A)\nd();\n#endif\n#endif\n"
        self.assertEqual(self.blocks(text), [(8, 12), (9, 11)])

    def test_a_definition_that_a_release_build_makes_and_a_debug_build_tests(self):
        # not a guard: the #ifndef comes after the definition
        text = "#ifdef NDEBUG\n#define QUIET\n#endif\n#ifndef QUIET\nlog();\n#else\nskip();\n#endif\n"
        self.assertEqual(self.blocks(text), [(1, 3), (6, 8)])

    def test_the_names_and_includes_of_a_block(self):
        with tempfile.TemporaryDirectory() as folder:
            write_files(folder, {"src/a.h": "#ifdef NDEBUG\n#include \"b.h\"\nint x = compute(1); // check()\n#endif\n", "src/b.h": "#include \"c.h\"\n", "src/c.h": "\n"})
            self.assertEqual(scan_release_only_blocks(folder, ["src/a.h", "src/b.h", "src/c.h"], ["src"]),
                             [{"path": "src/a.h", "lines": [1, 4], "names": ["compute", "x"], "includes": ["src/b.h", "src/c.h"]}])

    def test_simple_function_names(self):
        for name, simple in [("inet::Foo<int>::bar(int) const", "bar"), ("inet::Ipv4::~Ipv4()", "Ipv4"), ("f()", "f"),
                             ("inet::X::get<inet::Y>(std::function<void (int)>) const", "get")]:
            self.assertEqual(get_simple_function_name(name), simple)

def make_simulation_test_task(config):
    simulation_config = types.SimpleNamespace(working_directory="examples", ini_file="omnetpp.ini", config=config)
    return types.SimpleNamespace(simulation_task=types.SimpleNamespace(simulation_config=simulation_config, run_number=0, get_sim_time_limit=lambda: "1s"))

class TestSelectionTestCase(unittest.TestCase):
    def test_the_tasks_of_a_simulation_test_kind(self):
        with tempfile.TemporaryDirectory() as folder:
            for path, content in MAP_FILES.items():
                full_path = os.path.join(folder, path)
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "w") as f:
                    json.dump(content, f)
            test_map = TestMap(folder)
            kind = KindSelection("statistical", tests=None)
            kind.selected["statistical:examples/omnetpp.ini:Two:#0:1s"] = [Reason("R2", "src/b.cc", "", "A..C")]
            changes = types.SimpleNamespace(describe=lambda: "worktree")
            selection = TestSelection(test_map, changes, folder, [], [], {"statistical": kind})
            tasks = types.SimpleNamespace(name="statistical test", tasks=[make_simulation_test_task(config) for config in ["One", "Two", "New"]])
            self.assertEqual(get_test_kind(tasks), "statistical")
            self.assertEqual(get_test_key("statistical", tasks.tasks[0]), "statistical:examples/omnetpp.ini:One:#0:1s")
            select_test_tasks("statistical", tasks, selection)
            # Two is selected, New is not in the map, and One is not selected
            self.assertEqual([task.simulation_task.simulation_config.config for task in tasks.tasks], ["Two", "New"])

    def test_tests_outside_the_map_and_line_shifts(self):
        with tempfile.TemporaryDirectory() as folder:
            for path, content in MAP_FILES.items():
                full_path = os.path.join(folder, path)
                os.makedirs(os.path.dirname(full_path), exist_ok=True)
                with open(full_path, "w") as f:
                    json.dump(content, f)
            test_map = TestMap(folder)
            kind = KindSelection("fingerprint", tests=None)
            selection = TestSelection(test_map, None, folder, [], [], {"fingerprint": kind})
            self.assertTrue(selection.is_selected("fingerprint", "fingerprint:examples/new.ini:General:#0:1s:tplx"))
            self.assertFalse(selection.is_selected("fingerprint", "fingerprint:examples/omnetpp.ini:One:#0:1s:tplx"))
            self.assertTrue(selection.is_selected("smoke", "smoke:x"))
            # a kind without records: selected only if a rule selects all of its tests
            selection = TestSelection(test_map, None, folder, [], [], {"feature": KindSelection("feature", tests=None)})
            self.assertFalse(selection.is_selected("feature", "feature:enable:X"))
            self.assertEqual(test_map.get_abnormal_runs(), 1 << 2)

if __name__ == "__main__":
    unittest.main()
