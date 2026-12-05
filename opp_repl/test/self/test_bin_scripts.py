"""
Self tests: the wrappers in ``bin/`` agree with the entry points of ``pyproject.toml``. The
``setenv`` of a source checkout puts ``bin/`` on the ``PATH``, and an installation makes the entry
points, so both must give the same commands. Before c2d2be5, seven test map commands had an entry
point but no wrapper.
"""

import os
import re
import tomllib
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_BIN = os.path.join(_ROOT, "bin")

# a wrapper has at most this number of lines of code; a longer script in bin/ is a command of its own
_MAX_WRAPPER_LINES = 6

def get_entry_points():
    """Returns the ``[project.scripts]`` of ``pyproject.toml``: ``{command: "module:function"}``."""
    with open(os.path.join(_ROOT, "pyproject.toml"), "rb") as f:
        return tomllib.load(f)["project"]["scripts"]

def get_code_lines(text):
    return [line.strip() for line in text.split("\n") if line.strip() and not line.strip().startswith("#")]

def calls_function(text, module, function):
    """True if the Python text imports *function* from *module* and calls it."""
    imports = re.search(rf"^from {re.escape(module)} import (\*|.*\b{re.escape(function)}\b)", text, re.M)
    return bool(imports) and bool(re.search(rf"\b{re.escape(function)}\(", text))

def is_python_wrapper(text):
    """True if the text is a short Python script that calls a function of opp_repl."""
    return text.startswith("#!") and "python" in text.split("\n", 1)[0] and len(get_code_lines(text)) <= _MAX_WRAPPER_LINES and \
           bool(re.search(r"^from opp_repl[.\w]* import ", text, re.M))

class BinScriptsTestCase(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(_BIN, name)) as f:
            return f.read()

    def test_each_entry_point_has_an_executable_wrapper_that_calls_its_function(self):
        for command, target in get_entry_points().items():
            with self.subTest(command=command):
                path = os.path.join(_BIN, command)
                self.assertTrue(os.path.isfile(path), f"bin/{command} is missing")
                self.assertTrue(os.access(path, os.X_OK), f"bin/{command} is not executable")
                module, function = target.split(":")
                self.assertTrue(calls_function(self.read(command), module, function), f"bin/{command} does not call {target}")

    def test_each_wrapper_is_an_entry_point(self):
        entry_points = get_entry_points()
        for name in sorted(os.listdir(_BIN)):
            path = os.path.join(_BIN, name)
            if not os.path.isfile(path):
                continue
            with self.subTest(command=name):
                if is_python_wrapper(self.read(name)):
                    self.assertTrue(name in entry_points, f"bin/{name} calls opp_repl, but pyproject.toml has no entry point for it")

    def test_the_wrapper_rules(self):
        self.assertTrue(calls_function("#!/usr/bin/env python3\n\nfrom opp_repl.main import *\n\nx_main()\n", "opp_repl.main", "x_main"))
        self.assertFalse(calls_function("#!/usr/bin/env python3\n\nfrom opp_repl.main import *\n\ny_main()\n", "opp_repl.main", "x_main"))
        self.assertTrue(calls_function("import sys\nfrom opp_repl.diffcharts import main\nsys.exit(main())\n", "opp_repl.diffcharts", "main"))
        self.assertTrue(is_python_wrapper("#!/usr/bin/env python3\n# a comment\nfrom opp_repl.main import *\n\nx_main()\n"))
        self.assertFalse(is_python_wrapper("#!/usr/bin/env bash\nopp_repl\n"))
        self.assertFalse(is_python_wrapper("#!/usr/bin/env python3\nfrom opp_repl.main import *\n" + "x = 1\n" * _MAX_WRAPPER_LINES))

if __name__ == "__main__":
    unittest.main()
