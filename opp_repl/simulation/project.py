"""
This module provides abstractions for simulation projects.

The main functions are:

- :py:func:`get_simulation_project`:
- :py:func:`get_default_simulation_project`:

In general, it's a good idea to use the default project, because it makes calling the various functions easier and in
most cases there's only one simulation project is worked on. The default simulation project is automatically set to the
one above the current working directory when the omnetpp.repl package is loaded, but it can be overridden by the user
later.
"""

import atexit
import builtins
import glob
import hashlib
import json
import logging
import multiprocessing
import os
import re
import shlex
import shutil
import socket
import subprocess
import textwrap
import time

try:
    from omnetpp.runtime.omnetpp import *
except:
    pass

try:
    import fcntl
except ImportError: # not a POSIX system
    fcntl = None

from opp_repl.common.util import *
from opp_repl.simulation.config import *

_logger = logging.getLogger(__name__)

class OmnetppProject:
    """
    Represents a specific OMNeT++ installation with all its options. Used to locate the OMNeT++ root directory,
    resolve executables like ``opp_run``, and determine library suffixes for different build modes.

    Optionally supports overlay builds via fuse-overlayfs.  When *overlay_name*
    is given, an :py:class:`OverlayMount` is created and all paths resolve to
    the overlay's merged directory instead of the original source tree.
    """

    def __init__(self, name=None, version=None, root_folder_environment_variable="__omnetpp_root_dir", root_folder=None,
                 overlay_name=None, overlay_build_root=None, opp_env_workspace=None, opp_env_project=None):
        """
        Initializes a new OMNeT++ project.

        Parameters:
            name (string or None):
                The human-readable name of the OMNeT++ project.  When the
                project is registered via :py:func:`define_omnetpp_project`
                or loaded from a ``.opp`` file, the workspace overrides this
                with the registration name.

            version (string or None):
                The version string.

            root_folder_environment_variable (string):
                The operating system environment variable specifying the root folder of the OMNeT++ installation.

            root_folder (string or None):
                The root folder of the OMNeT++ installation. If specified, it is used instead of the environment variable.

            overlay_name (str or None):
                If set, enables overlay mode.  An :py:class:`OverlayMount` is
                created with this name and all paths resolve to the overlay's
                merged directory.

            overlay_build_root (str or None):
                Override for the overlay build root directory.
        """
        self.name = name
        self.version = version
        self.root_folder_environment_variable = root_folder_environment_variable
        self.root_folder = root_folder
        self.opp_env_workspace = opp_env_workspace
        self.opp_env_project = opp_env_project
        self._overlay = None
        if overlay_name is not None:
            from opp_repl.simulation.overlay import OverlayMount
            self._overlay = OverlayMount(self.get_root_path(), overlay_name, overlay_build_root)
            self.root_folder = self._overlay.merged_path

    def __repr__(self):
        overlay = f", overlay={self._overlay.overlay_name!r}" if self._overlay else ""
        return f"OmnetppProject(root_folder_environment_variable={self.root_folder_environment_variable!r}, root_folder={self.root_folder!r}{overlay})"

    def has_root_path(self):
        """True if the project root can be resolved without raising."""
        if self.root_folder is not None:
            return True
        if self.root_folder_environment_variable is not None and self.root_folder_environment_variable in os.environ:
            return True
        return False

    def get_root_path(self):
        """Return the absolute project root. Raises RuntimeError when neither
        ``root_folder`` is set nor the named env var resolves — every operation
        that actually needs the project on disk (build, clean, run, list files)
        depends on this, so failing loud here gives a self-explanatory error
        instead of an opaque ``NoneType`` crash deeper in stdlib."""
        if self.root_folder is not None:
            return os.path.abspath(self.root_folder)
        if self.root_folder_environment_variable is not None and self.root_folder_environment_variable in os.environ:
            return os.path.abspath(os.environ[self.root_folder_environment_variable])
        env = self.root_folder_environment_variable
        hint = (f"set the '{env}' environment variable" if env
                else "pass root_folder=... when defining the project")
        raise RuntimeError(
            f"Cannot resolve root path of OMNeT++ project '{self.name}': "
            f"project root is not set ({hint}).")

    def get_full_path(self, path):
        return os.path.abspath(os.path.join(self.get_root_path(), path))

    def get_relative_path(self, path):
        return os.path.relpath(path, self.get_root_path())

    def get_library_suffix(self, mode="release"):
        """Return the binary suffix for *mode* (``"_release"``, ``"_dbg"``,
        ``"_sanitize"``, ``"_coverage"``, ``"_profile"``). See the
        :doc:`Building </building>` guide for what each mode produces."""
        if mode == "release":
            return "_release"
        elif mode == "debug":
            return "_dbg"
        elif mode == "sanitize":
            return "_sanitize"
        elif mode == "coverage":
            return "_coverage"
        elif mode == "profile":
            return "_profile"
        else:
            raise Exception(f"Unknown mode: {mode}")

    def get_executable(self, mode="release"):
        suffix = self.get_library_suffix(mode=mode)
        return os.path.abspath(os.path.join(self.get_root_path(), "bin/opp_run" + suffix))

    def ensure_configured(self, **kwargs):
        """Run ``./configure`` as a task if ``Makefile.inc`` does not yet exist.

        A fresh git worktree will not contain the generated ``Makefile.inc``.
        If ``configure.user`` is also missing, it is copied from the original
        source tree (falling back to ``configure.user.dist``).
        """
        from opp_repl.simulation.build_omnetpp import ConfigureOmnetppTask
        return ConfigureOmnetppTask(omnetpp_project=self).run(**kwargs)

    def get_env(self):
        env = os.environ.copy()
        if not self.has_root_path():
            return env
        root = self.get_root_path()
        bin_dir = os.path.join(root, "bin")
        lib_dir = os.path.join(root, "lib")
        if bin_dir not in env.get("PATH", "").split(os.pathsep):
            env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        if lib_dir not in env.get("LD_LIBRARY_PATH", "").split(os.pathsep):
            env["LD_LIBRARY_PATH"] = lib_dir + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        # CCACHE_BASEDIR: make paths relative so builds in different worktrees can share the cache
        env.setdefault("CCACHE_BASEDIR", root)
        # CCACHE_NOHASHDIR: don't hash the CWD so worktrees at different absolute paths still hit the cache
        env.setdefault("CCACHE_NOHASHDIR", "true")
        # CCACHE_SLOPPINESS: tolerate trivial cache-busters so makefile/task engines share entries
        env.setdefault("CCACHE_SLOPPINESS",
                       "time_macros,locale,include_file_mtime,include_file_ctime,system_headers,pch_defines")
        # CCACHE_COMPILERCHECK=content: hash the compiler binary by content rather than mtime/size
        env.setdefault("CCACHE_COMPILERCHECK", "content")
        return env

    def is_build_up_to_date(self, mode="release", target=None):
        if not self.has_root_path():
            return False
        root = self.get_root_path()
        if not os.path.isfile(os.path.join(root, "Makefile")):
            return False
        env = self.get_env()
        args = ["make", "-q", "MODE=" + mode] + ([target] if target else [])
        if self.opp_env_workspace:
            opp_env_project = self.opp_env_project or self.name
            shell_cmd = "cd " + shlex.quote(root) + " && " + shlex.join(args)
            args = ["opp_env", "-l", "WARN", "run", opp_env_project, "-w", self.opp_env_workspace, "-c", shell_cmd]
            result = subprocess.run(args, capture_output=True)
        else:
            result = subprocess.run(args, cwd=root, env=env, capture_output=True)
        return result.returncode == 0

    def build(self, mode="release", build_engine=None, **kwargs):
        """
        Build OMNeT++.

        Parameters:
            mode (str): build mode — one of ``"release"``, ``"debug"``,
                ``"sanitize"``, ``"coverage"``, ``"profile"``. See the
                :doc:`Building </building>` guide for details.
            build_engine (str): build engine — ``"makefile"`` to run ``make``,
                or ``"task"`` to drive the build via per-file
                :py:mod:`opp_repl <opp_repl>` tasks. If unspecified, the global
                default from :py:func:`get_default_build_engine` is used.
                Orthogonal to ``mode``.

        See :py:func:`build_omnetpp <opp_repl.simulation.build_omnetpp.build_omnetpp>`.
        """
        from opp_repl.simulation.build_omnetpp import build_omnetpp
        return build_omnetpp(omnetpp_project=self, mode=mode, build_engine=build_engine, **kwargs)

    def ensure_mounted(self):
        if self._overlay is not None:
            self._overlay.mount()

    def unmount(self):
        if self._overlay is not None:
            self._overlay.unmount()

    def is_mounted(self):
        if self._overlay is not None:
            return self._overlay.is_mounted()
        return False

    def get_makefile_inc_config(self, mode="release"):
        """
        Returns a :py:class:`MakefileIncConfig <opp_repl.simulation.makefile_vars.MakefileIncConfig>`
        with the evaluated Makefile.inc variables for the given build mode.

        Results are cached per mode.
        """
        if not hasattr(self, "_makefile_inc_configs"):
            self._makefile_inc_configs = {}
        if mode not in self._makefile_inc_configs:
            from opp_repl.simulation.makefile_vars import MakefileIncConfig
            self._makefile_inc_configs[mode] = MakefileIncConfig(self.get_root_path(), mode)
        return self._makefile_inc_configs[mode]

    def clean(self, mode="release", build_engine=None, **kwargs):
        """
        Clean OMNeT++.

        Parameters:
            mode (str): build mode to clean — one of ``"release"``, ``"debug"``,
                ``"sanitize"``, ``"coverage"``, ``"profile"``. See the
                :doc:`Building </building>` guide for details.
            build_engine (str): build engine — ``"makefile"`` to run ``make clean``,
                or ``"task"`` to remove generated sources/build artifacts
                directly. If unspecified, the global default from
                :py:func:`get_default_build_engine` is used.
                See :py:func:`clean_omnetpp <opp_repl.simulation.build_omnetpp.clean_omnetpp>`.
        """
        if self._overlay is not None:
            self._overlay.clean()
            return
        from opp_repl.simulation.build_omnetpp import clean_omnetpp
        return clean_omnetpp(omnetpp_project=self, mode=mode, build_engine=build_engine, **kwargs)

# Aspects a project may declare per test kind in its `.opp` `test_parameters`.
# Each is optional and only the kinds that need it declare it (kinds are
# heterogeneous: some have a result store, some a baseline repo, some a runner).
#   defaults  — kwargs merged into run_<kind>_tests as if the caller passed them
#   store     — expected-values file in the project tree (fingerprint JSON or YAML, or a list of them; speed JSON)
#   baseline  — external repo to check out before the kind runs: {repository, ref or trailer, folder}
#   runner    — dotted "module:function" ref for a project-specific kind (validation)
#   sim_time_limits — file of the simulation-time limits of single configs (smoke, statistical)
#   report    — settings of the kind's report (coverage: exclude, areas, exclude_branches; see the Coverage guide)
#   recorded_with — True: an update writes the environment of each new value into the store (fingerprint)
RECOGNISED_TEST_ASPECTS = frozenset({"defaults", "store", "baseline", "runner", "report", "sim_time_limits", "test_selection", "recorded_with"})


def _validate_test_parameters(test_parameters, project_name):
    for kind, params in test_parameters.items():
        if not isinstance(params, dict):
            raise ValueError(f"test_parameters[{kind!r}] for project {project_name!r} must be a dict, "
                             f"got {type(params).__name__}")
        unknown = set(params) - RECOGNISED_TEST_ASPECTS
        if unknown:
            raise ValueError(f"test_parameters[{kind!r}] for project {project_name!r} has unknown "
                             f"aspect(s) {sorted(unknown)}; recognised: {sorted(RECOGNISED_TEST_ASPECTS)}")
        if "recorded_with" in params and not isinstance(params["recorded_with"], bool):
            raise ValueError(f"test_parameters[{kind!r}]['recorded_with'] for project {project_name!r} must be True or False, "
                             f"got {params['recorded_with']!r}")


def apply_project_test_defaults(kind, kwargs):
    """Merge a project's per-kind ``defaults`` (declared in its ``.opp``
    ``test_parameters``) into *kwargs* as if the caller had passed them; explicit
    kwargs win. Resolves and pins ``simulation_project`` so downstream code does
    not re-resolve it. Called at the top of each ``run_<kind>_tests``."""
    simulation_project = kwargs.get("simulation_project") or get_default_simulation_project()
    kwargs = {**kwargs, "simulation_project": simulation_project}
    defaults = simulation_project.test_parameters.get(kind, {}).get("defaults", {})
    return {**defaults, **kwargs}


class SimulationProject:
    """
    Represents a simulation project that usually comes with its own modules and their C++ implementation, and also with
    several example simulations.

    Please note that undocumented features are not supposed to be called by the user.
    """

    def __init__(self, name, version=None, git_hash=None, git_diff_hash=None, root_folder_environment_variable=None, root_folder=None, root_folder_environment_variable_relative_folder=".", omnetpp_project=None,
                 bin_folder=".", library_folder=".", executables=None, dynamic_libraries=None, static_libraries=None, build_types=["dynamic library"],
                 ned_folders=["."], ned_exclusions=[], ini_file_folders=["."], emulation_working_directory_filter=None, python_folders=["python"], image_folders=["."],
                 include_folders=["."], cpp_folders=["."], cpp_exclusions=[], cpp_defines=[], msg_folders=["."],
                 media_folder=".", module_image_baseline_folder="media/module_images", statistics_folder=".", fingerprint_store="fingerprint.json", speed_store="speed.json",
                 validation_test_runner=None, test_parameters=None,
                 used_projects=[], external_bin_folders=[], external_library_folders=[], external_libraries=[], external_include_folders=[],
                 dll_symbol=None, feature_libraries=None, pkg_config_libraries=None, opp_defines_file=None, precompiled_header=None, extra_cflags=[], extra_ldflags=[],
                 simulation_configs=None, overlay_name=None, overlay_build_root=None, opp_env_workspace=None, opp_env_project=None,
                 github_owner=None, github_repository=None, github_workflows=None, ci_files=None, test_map_repository=None, workspace=None, **kwargs):
        """
        Initializes a new simulation project.

        Parameters:
            name (string):
                The human readable name of the simulation project.

            version (string or None):
                The version string.

            git_hash (string or None):
                The git hash of the corresponding git repository for the specific version.

            git_diff_hash (string):
                The hash of the local modifications on top of the clean checkout of from the git repository.

            root_folder_environment_variable (string):
                The operating system environment variable specifying the root folder.

            root_folder (string or None):
                The root folder of the simulation project. If specified, it is used instead of the root_folder_environment_variable environment variable.

            omnetpp_project (:py:class:`OmnetppProject` or None):
                The OMNeT++ project representing the OMNeT++ installation to use.
                If unspecified, defaults to the global ``default_omnetpp_project``
                when an executable is needed (e.g. for running simulations).

            root_folder_environment_variable_relative_folder (string):
                The directory of the simulation project relative to the value of the root_folder_environment_variable environment variable.

            bin_folder (string):
                The directory of the binary output files relative to the root folder.

            library_folder (string):
                The directory of the library output files relative to the root folder.

            executables (List of strings):
                The list of executables that are built.

            dynamic_libraries (List of strings):
                The list of dynamic libraries that are built.

            static_libraries (List of strings):
                TODO

            build_types (List of strings):
                The list of build output types. Valid values are "executable", "dynamic library", "static library".

            ned_folders (List of strings):
                The list of root folder relative directories for NED files.

            ned_exclusions (List of strings):
                The list of excluded NED packages.

            ini_file_folders (List of strings):
                The list of root folder relative directories for INI files.

            emulation_working_directory_filter (string or None):
                A regular expression, searched in the working directory of each config relative to the root folder: a
                config whose working directory it matches is an emulation config, unless the INI file says
                ``# emulation = false`` for it. It applies to the configs without the directive, own or inherited.
                None (the default) means no such test, and only the directive marks emulation configs. For a project whose emulation configs lack the directive, for example
                ``r"(^|/)emulation(/|$)"``.

            python_folders (List of strings):
                The list of root folder relative directories for Python source files.

            image_folders (List of strings):
                The list of root folder relative directories for image files.

            include_folders (List of strings):
                The list of root folder relative directories for C++ include files.

            cpp_folders (List of strings):
                The list of root folder relative directories for C++ source files.

            cpp_exclusions (List of strings):
                Directories (relative to each ``cpp_folders`` / ``msg_folders``
                entry) whose ``.cc`` / ``.h`` / ``.msg`` files should be skipped.
                Mirrors ``opp_makemake -X<dir>`` — use this when the makefile build
                excludes a feature subtree (e.g. ``inet/applications/voipstream``)
                so the task-engine globber agrees with what ``make`` actually builds.

            cpp_defines (List of strings):
                The list of C++ macro definitions that are passed to the C++ compiler.

            msg_folders (List of strings):
                The list of root folder relative directories for MSG files.

            media_folder (String):
                The relative path of chart image files for chart tests.

            module_image_baseline_folder (String):
                The relative path of the baseline module-image folder
                for module-image tests (default ``"media/module_images"``).
                See :doc:`Module-image tests </module_image_tests>`.

            statistics_folder (String):
                The relative path of scalar statistic result files for statistical tests.

            fingerprint_store (String or list of strings):
                The relative path of the fingerprint store for fingerprint tests, a JSON or YAML file, or a list of
                such paths for a store of several files. See :doc:`Fingerprint tests </fingerprint_tests>`. The
                attribute of the same name can be set to use another store, for example to try a store before it
                replaces the one of the project; an absolute path is used as it is. The ``--store`` option of the
                fingerprint test and update commands sets it for one command.

            speed_store (String):
                The relative path of the JSON measurement store for speed tests.

            used_projects (List of strings):
                The list of used simulation project names.

            external_bin_folders (List of strings):
                The list of absolute directories that contains external binaries.

            external_library_folders (List of strings):
                The list of absolute directories that contains external libraries.

            external_libraries (List of strings):
                The list external library names.

            external_include_folders (List of strings):
                The list of absolute directories that contains external C++ include files.

            simulation_configs (List of :py:class:`SimulationConfig <opp_repl.simulation.config.SimulationConfig>`):
                The list of simulation configs available in this simulation project.

            overlay_name (str or None):
                If set, enables overlay mode.  An :py:class:`OverlayMount` is
                created with this name and all paths resolve to the overlay's
                merged directory.

            overlay_build_root (str or None):
                Override for the overlay build root directory.

            opp_env_workspace (str or None):
                If set, simulations are run inside an opp_env environment.
                The value is the path to the opp_env workspace directory.

            opp_env_project (str or None):
                The opp_env project identifier (e.g. ``"inet-4.6.0"``).
                Defaults to the project name if not specified.

            github_owner (str or None):
                GitHub owner or organization (e.g. ``"inet-framework"``).
                Used by :py:func:`dispatch_workflow <opp_repl.common.github.dispatch_workflow>`.

            github_repository (str or None):
                GitHub repository name (e.g. ``"inet"``).
                Used by :py:func:`dispatch_workflow <opp_repl.common.github.dispatch_workflow>`.

            dll_symbol (str or None):
                The DLL export/import symbol for the project (e.g. ``"INET"``).
                When set, ``-D<symbol>_EXPORT`` is passed to the C++ compiler
                and ``-P<symbol>_API`` is passed to the message compiler.

            feature_libraries (dict or None):
                Maps feature IDs to their library requirements. Libraries are
                only resolved and linked when the feature is enabled. Each value
                is a dict with one or more of:

                - ``"pkg_config"``: list of pkg-config package names.
                  Resolved via ``pkg-config --cflags`` / ``--libs``.
                - ``"defines"``: list of preprocessor defines (without ``-D``)
                  added to cflags when pkg-config detection succeeds.
                - ``"makefile_inc_libs"``: Makefile.inc variable name whose
                  value is added to ldflags (e.g. ``"OSG_LIBS"``).
                - ``"makefile_inc_flags"``: Makefile.inc variable name whose
                  value is added to both cflags and ldflags (e.g.
                  ``"OPENMP_FLAGS"``).

                Example::

                    feature_libraries={
                        "VoipStream": {"pkg_config": ["libavcodec", "libavformat", "libavutil", "libswresample"]},
                        "Z3GateSchedulingConfigurator": {"pkg_config": ["z3"]},
                        "VisualizationOsg": {"makefile_inc_libs": "OSG_LIBS"},
                        "OpenMP": {"makefile_inc_flags": "OPENMP_FLAGS"},
                    }

            precompiled_header (str or None):
                Relative path to the precompiled header file template.
                May contain ``{mode}`` placeholder (e.g.
                ``"inet/common/precompiled_{mode}.h"``).

            extra_cflags (list of str):
                Additional compiler flags (e.g. ``["-Wno-overloaded-virtual"]``).

            extra_ldflags (list of str):
                Additional linker flags.

            github_workflows (list of str or None):
                List of GitHub Actions workflow file names
                (e.g. ``["fingerprint-tests.yml"]``).  Used by
                :py:func:`dispatch_all_workflows <opp_repl.common.github.dispatch_all_workflows>`.

            ci_files (list of str or None):
                Regular expressions of the paths of the files that the CI jobs run, relative to the root,
                besides ``.github/workflows/`` (e.g. ``["^_scripts/github/", "^\\.github/actions/"]``). A
                kind names the files that start its own CI jobs in
                ``test_parameters[kind]["test_selection"]["ci_files"]``; then the change-based test
                selection selects all tests of each kind whose CI jobs use a changed CI file (rule H6),
                else all tests.

            test_map_repository (dict or None):
                The repository whose folder ``map/`` holds the test map of each weekly run, for
                example ``{"repository": "inet-framework/coverage", "branch": "master", "folder":
                "coverage-map"}``. ``opp_checkout_test_baselines`` checks it out at the head of the
                branch, and the change-based test selection takes the best map of its history.

            workspace (:py:class:`SimulationWorkspace` or None):
                The workspace this project belongs to.  Used for resolving
                ``used_projects`` references and the associated OMNeT++
                project.  If ``None``, the project falls back to the default
                workspace at access time (see :py:meth:`get_workspace`).
                Normally set automatically by
                :py:meth:`SimulationWorkspace.define_simulation_project`.

            kwargs (dict):
                Ignored.
        """
        self.name = name
        self.version = version
        self.root_folder_environment_variable = root_folder_environment_variable
        self.root_folder = root_folder
        self.root_folder_environment_variable_relative_folder = root_folder_environment_variable_relative_folder
        self.omnetpp_project = omnetpp_project
        # TODO this is commented out because it runs subprocesses, and it even does this from the IDE when some completely unrelated modules are loaded, sigh!
        # self.git_hash = git_hash or run_command_with_logging(["git", "rev-parse", "HEAD"], cwd=self.get_full_path(".")).stdout.strip()
        # if git_diff_hash:
        #     self.git_diff_hash = git_diff_hash
        # else:
        #     git_diff_hasher = hashlib.sha256()
        #     git_diff_hasher.update(run_command_with_logging(["git", "diff", "--quiet"], cwd=self.get_full_path(".")).stdout)
        #     self.git_diff_hash = git_diff_hasher.digest().hex()
        self.bin_folder = bin_folder
        self.library_folder = library_folder
        self.executables = [name] if executables is None else executables
        self.dynamic_libraries = [name] if dynamic_libraries is None else dynamic_libraries
        self.static_libraries = [name] if static_libraries is None else static_libraries
        self.build_types = build_types
        self.ned_folders = ned_folders
        self.ned_exclusions = ned_exclusions
        self.ini_file_folders = ini_file_folders
        self.emulation_working_directory_filter = emulation_working_directory_filter
        self.python_folders = python_folders
        self.image_folders = image_folders
        self.include_folders = include_folders
        self.cpp_folders = cpp_folders
        self.cpp_exclusions = cpp_exclusions
        self.cpp_defines = cpp_defines
        self.msg_folders = msg_folders
        # Per-kind test configuration declared in the project's `.opp`. A single
        # untyped dict keyed by test kind; see RECOGNISED_TEST_ASPECTS. The legacy
        # flat attributes below are derived from it, so existing call sites keep
        # working and everything stays in test_parameters.
        #
        # media_folder / statistics_folder are the in-tree paths the chart/statistical
        # tests READ baselines from. A baseline declares two folders: `folder` (where
        # opp_ci clones the repo) and `read_folder` (where the test reads). They
        # coincide for statistical ("statistics"), so it sets only `folder`; for chart
        # the repo clones into "media" but the test reads "doc/media" (the committed
        # per-showcase doc/media symlinks point back into it). `read_folder` defaults
        # to `folder` when omitted.
        test_parameters = test_parameters or {}
        _validate_test_parameters(test_parameters, name)
        self.test_parameters = test_parameters
        self.module_image_baseline_folder = module_image_baseline_folder
        _chart_baseline = test_parameters.get("chart", {}).get("baseline", {})
        _stat_baseline = test_parameters.get("statistical", {}).get("baseline", {})
        self.media_folder = _chart_baseline.get("read_folder", _chart_baseline.get("folder", media_folder))
        self.statistics_folder = _stat_baseline.get("read_folder", _stat_baseline.get("folder", statistics_folder))
        self.fingerprint_store = test_parameters.get("fingerprint", {}).get("store", fingerprint_store)
        self.speed_store = test_parameters.get("speed", {}).get("store", speed_store)
        # Dotted "module.path:function" reference to the project-specific
        # validation-test runner (validation tests compare results against
        # analytical models, so they live in the project, not opp_repl). The
        # generic opp_repl.test.validation.run_validation_tests resolves it.
        self.validation_test_runner = test_parameters.get("validation", {}).get("runner", validation_test_runner)
        self.used_projects = used_projects
        self.external_bin_folders = external_bin_folders
        self.external_library_folders = external_library_folders
        self.external_libraries = external_libraries
        self.external_include_folders = external_include_folders
        self.simulation_configs = simulation_configs
        self.opp_env_workspace = opp_env_workspace
        self.opp_env_project = opp_env_project or name
        self.dll_symbol = dll_symbol
        self.feature_libraries = feature_libraries or {}
        self.pkg_config_libraries = pkg_config_libraries  # deprecated, use feature_libraries
        self.opp_defines_file = opp_defines_file
        self.precompiled_header = precompiled_header
        self.extra_cflags = extra_cflags
        self.extra_ldflags = extra_ldflags
        self.github_owner = github_owner
        self.github_repository = github_repository
        self.github_workflows = github_workflows
        self.ci_files = ci_files or []
        self.test_map_repository = test_map_repository
        self._simulation_configs_freshness_key = None
        self.binary_simulation_distribution_file_paths = None
        self._overlay = None
        self.workspace = workspace
        if overlay_name is not None:
            from opp_repl.simulation.overlay import OverlayMount
            self._overlay = OverlayMount(self.get_root_path(), overlay_name, overlay_build_root)
            self.root_folder = self._overlay.merged_path
            self.simulation_configs = None

    def __repr__(self):
        return repr(self, ["name", "version", "git_hash", "git_diff_hash"])

    def get_name(self):
        return self.name

    def get_test_baseline(self, kind):
        """Return the ``{repository, ref or trailer, folder}`` baseline-repo declaration for a
        test kind (chart/statistical compare against an external baseline repo that
        must be checked out before the run), or ``None`` if the kind declares none.
        ``ref`` names the baseline commit; ``trailer`` names the key of the commit
        trailer that gives it (see :py:mod:`opp_repl.test.baseline`)."""
        return self.test_parameters.get(kind, {}).get("baseline")

    def get_test_mode(self, kind):
        """Return the build/run ``mode`` a test kind is pinned to in its
        ``defaults`` (e.g. the opp_test suites run ``debug`` to match their
        expected outputs), or ``None`` when the kind has no intrinsic mode and the
        mode is chosen by the caller / matrix. opp_ci forces this for both the
        build and run stages so they agree."""
        return self.test_parameters.get(kind, {}).get("defaults", {}).get("mode")

    def get_workspace(self):
        """Return the workspace this project belongs to, or the default workspace."""
        return self.workspace or get_default_simulation_workspace()

    def get_hash(self, binary=True, **kwargs):
        hasher = hashlib.sha256()
        if binary:
            for file_path in self.get_binary_simulation_distribution_file_paths():
                hasher.update(get_file_hash(file_path))
        else:
            raise Exception("Not implemented")
        return hasher.digest()

    def get_env(self, mode=None):
        env = os.environ.copy()
        opp = self.get_omnetpp_project()
        if opp is not None and opp.has_root_path():
            opp_root = opp.get_root_path()
            bin_dir = os.path.join(opp_root, "bin")
            lib_dir = os.path.join(opp_root, "lib")
            if bin_dir not in env.get("PATH", "").split(os.pathsep):
                env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
            if lib_dir not in env.get("LD_LIBRARY_PATH", "").split(os.pathsep):
                env["LD_LIBRARY_PATH"] = lib_dir + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        if self.has_root_path():
            root = self.get_root_path()
            # CCACHE_BASEDIR: make paths relative so builds in different worktrees can share the cache
            env.setdefault("CCACHE_BASEDIR", root)
            # CCACHE_NOHASHDIR: don't hash the CWD so worktrees at different absolute paths still hit the cache
            env.setdefault("CCACHE_NOHASHDIR", "true")
            # CCACHE_SLOPPINESS: tolerate trivial cache-busters so makefile/task engines share entries
            env.setdefault("CCACHE_SLOPPINESS",
                           "time_macros,locale,include_file_mtime,include_file_ctime,system_headers,pch_defines")
            # CCACHE_COMPILERCHECK=content: hash the compiler binary by content rather than mtime/size
            env.setdefault("CCACHE_COMPILERCHECK", "content")
        ws = self.get_workspace()
        for used_project_name in self.used_projects:
            used_project = ws.get_simulation_project(used_project_name, None)
            if used_project is None or not used_project.has_root_path():
                continue
            env_var = used_project.root_folder_environment_variable or (used_project_name.upper().replace("-", "_") + "_ROOT")
            env[env_var] = used_project.get_root_path()
            used_lib_dir = used_project.get_library_folder_full_path()
            if used_lib_dir and used_lib_dir not in env.get("LD_LIBRARY_PATH", "").split(os.pathsep):
                env["LD_LIBRARY_PATH"] = used_lib_dir + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        # A process of a coverage build adds its profile to the pool of the project when it ends.
        # %4m names the files after the instrumented binary and merges the profiles of all processes
        # into at most 4 files for each binary, so the disk use does not grow with the number of runs.
        if mode == "coverage" and "LLVM_PROFILE_FILE" not in env:
            profile_folder = self.get_coverage_profile_folder()
            os.makedirs(profile_folder, exist_ok=True)
            env["LLVM_PROFILE_FILE"] = os.path.join(profile_folder, "%4m.profraw")
        return env

    def get_coverage_profile_folder(self):
        """
        Returns the folder of the profile pool that the processes of a coverage build write: the folder
        of ``LLVM_PROFILE_FILE`` if the caller set it (to an absolute path), else ``coverage/profiles``
        in the project root. See the :doc:`Coverage </coverage>` guide.
        """
        if "LLVM_PROFILE_FILE" in os.environ:
            return os.path.dirname(os.path.abspath(os.environ["LLVM_PROFILE_FILE"]))
        return self.get_full_path("coverage/profiles")

    def get_environment_variable_relative_path(self, enviroment_variable, path):
        return os.path.abspath(os.path.join(os.environ[enviroment_variable], path)) if enviroment_variable in os.environ else None

    def has_root_path(self):
        """True if the project root can be resolved without raising."""
        if self.root_folder is not None:
            return True
        if self.root_folder_environment_variable is not None and self.root_folder_environment_variable in os.environ:
            return True
        return False

    def get_root_path(self):
        """Return the absolute project root. Raises RuntimeError when neither
        ``root_folder`` is set nor the named env var resolves — every operation
        that actually needs the project on disk (build, clean, run, list files)
        depends on this, so failing loud here gives a self-explanatory error
        instead of an opaque ``NoneType`` crash deeper in stdlib."""
        if self.root_folder is not None:
            return os.path.abspath(self.root_folder)
        if self.root_folder_environment_variable is not None and self.root_folder_environment_variable in os.environ:
            return os.path.abspath(os.environ[self.root_folder_environment_variable])
        env = self.root_folder_environment_variable
        hint = (f"set the '{env}' environment variable" if env
                else "pass root_folder=... when defining the project")
        raise RuntimeError(
            f"Cannot resolve root path of simulation project '{self.name}': "
            f"project root is not set ({hint}).")

    def get_full_path(self, path):
        base = os.path.join(self.get_root_path(), self.root_folder_environment_variable_relative_folder)
        return os.path.abspath(os.path.join(base, path))

    def get_relative_path(self, path):
        base = os.path.join(self.get_root_path(), self.root_folder_environment_variable_relative_folder)
        return os.path.relpath(path, base)

    def get_omnetpp_project(self):
        if isinstance(self.omnetpp_project, str):
            ws = self.get_workspace()
            try:
                self.omnetpp_project = ws.get_omnetpp_project(self.omnetpp_project)
            except KeyError:
                root = os.environ.get("__omnetpp_root_dir")
                if root:
                    self.omnetpp_project = ws.define_omnetpp_project(self.omnetpp_project, root_folder=root)
                else:
                    self.omnetpp_project = None
        ws = self.get_workspace()
        result = self.omnetpp_project or ws.get_default_omnetpp_project()
        if result is None:
            omnetpp_projects = ws.get_omnetpp_projects()
            if ("omnetpp", None) in omnetpp_projects:
                result = omnetpp_projects[("omnetpp", None)]
        return result

    def get_executable(self, mode="release"):
        dynamic_loading = self.build_types[0] == "dynamic library"
        if dynamic_loading:
            return self.get_omnetpp_project().get_executable(mode=mode)
        else:
            suffix = "" if mode == "release" else self.get_omnetpp_project().get_library_suffix(mode=mode)
            executable = os.path.join(self.root_folder_environment_variable_relative_folder, self.executables[0] + suffix)
            return os.path.abspath(os.path.join(self.get_root_path(), executable))

    def get_library_folder_full_path(self):
        return self.get_full_path(self.library_folder)

    def get_dynamic_libraries_for_running(self):
        result = []
        if self.build_types[0] == "dynamic library":
            for library in self.dynamic_libraries:
                result.append(os.path.join(self.library_folder, library))
            ws = self.get_workspace()
            for used_project in self.used_projects:
                simulation_project = ws.get_simulation_project(used_project, None)
                result = result + list(map(simulation_project.get_full_path, simulation_project.get_dynamic_libraries_for_running()))
        return result

    def get_ned_folders_for_running(self):
        result = self.ned_folders
        ws = self.get_workspace()
        for used_project in self.used_projects:
            simulation_project = ws.get_simulation_project(used_project, None)
            result = result + list(map(simulation_project.get_full_path, simulation_project.get_ned_folders_for_running()))
        return result

    def get_multiple_args(self, option, elements):
        args = []
        for element in elements:
            args.append(option)
            args.append(element)
        return args

    def get_full_path_args(self, option, paths):
        return self.get_multiple_args(option, map(self.get_full_path, paths))

    def get_default_args(self):
        return [*self.get_full_path_args("-l", self.get_dynamic_libraries_for_running()), *self.get_full_path_args("-n", self.get_ned_folders_for_running()), *self.get_multiple_args("-x", self.ned_exclusions or self.get_ned_exclusions()), *self.get_full_path_args("--image-path", self.image_folders)]

    def get_ned_exclusions(self):
        nedexclusions_path = self.get_full_path(".nedexclusions")
        return [s.strip() for s in open(nedexclusions_path).readlines()] if os.path.exists(nedexclusions_path) else []

    def get_direct_include_folders(self):
        return list(map(lambda include_folder: self.get_full_path(include_folder), self.include_folders))

    def get_effective_include_folders(self):
        ws = self.get_workspace()
        return self.get_direct_include_folders() + flatten(map(lambda used_project: ws.get_simulation_project(used_project, None).get_direct_include_folders(), self.used_projects))

    def get_direct_msg_folders(self):
        return list(map(lambda msg_folder: self.get_full_path(msg_folder), self.msg_folders))

    def get_effective_msg_folders(self):
        ws = self.get_workspace()
        return self.get_direct_msg_folders() + flatten(map(lambda used_project: ws.get_simulation_project(used_project, None).get_direct_msg_folders(), self.used_projects))

    def _is_excluded_by_cpp_exclusions(self, file_path, source_folder):
        """
        True if ``file_path`` (relative to project root) lies under any of
        ``self.cpp_exclusions`` (each given relative to ``source_folder``).
        Mirrors ``opp_makemake -X<dir>``.
        """
        if not self.cpp_exclusions:
            return False
        rel = os.path.relpath(file_path, source_folder)
        for excl in self.cpp_exclusions:
            if rel == excl or rel.startswith(excl.rstrip("/") + "/"):
                return True
        return False

    def get_cpp_files(self):
        cpp_files = []
        for cpp_folder in self.cpp_folders:
            file_paths = list(filter(lambda file_path: not re.search(r"_m\.cc", file_path), glob.glob(self.get_full_path(os.path.join(cpp_folder, "**/*.cc")), recursive=True)))
            for file_path in file_paths:
                rel = self.get_relative_path(file_path)
                if self._is_excluded_by_cpp_exclusions(rel, cpp_folder):
                    continue
                cpp_files.append(rel)
        return cpp_files

    def get_header_files(self):
        header_files = []
        for cpp_folder in self.cpp_folders:
            file_paths = list(filter(lambda file_path: not re.search(r"_m\.h", file_path), glob.glob(self.get_full_path(os.path.join(cpp_folder, "**/*.h")), recursive=True)))
            for file_path in file_paths:
                rel = self.get_relative_path(file_path)
                if self._is_excluded_by_cpp_exclusions(rel, cpp_folder):
                    continue
                header_files.append(rel)
        return header_files

    def get_msg_files(self):
        msg_files = []
        for msg_folder in self.msg_folders:
            file_paths = glob.glob(self.get_full_path(os.path.join(msg_folder, "**/*.msg")), recursive=True)
            for file_path in file_paths:
                rel = self.get_relative_path(file_path)
                if self._is_excluded_by_cpp_exclusions(rel, msg_folder):
                    continue
                msg_files.append(rel)
        return msg_files

    def build(self, mode="release", recursive=True, build_engine=None, **kwargs):
        self.ensure_mounted()
        if recursive:
            if self.used_projects:
                ws = self.get_workspace()
                for used_project_name in self.used_projects:
                    used_project = ws.get_simulation_project(used_project_name, None)
                    if used_project is not None:
                        used_project.build(mode=mode, recursive=recursive, build_engine=build_engine, **kwargs)
            else:
                opp = self.get_omnetpp_project()
                if opp is not None:
                    # a simulation project needs the libraries and opp_run of OMNeT++ (the make target base), and
                    # not its samples
                    opp.build(mode=mode, build_engine=build_engine, target="base")
        import opp_repl.simulation.build
        return opp_repl.simulation.build.build_project(simulation_project=self, mode=mode, build_engine=build_engine, **kwargs)

    def ensure_mounted(self):
        if self._overlay is not None:
            self._overlay.mount()

    def unmount(self):
        if self._overlay is not None:
            self._overlay.unmount()

    def is_mounted(self):
        if self._overlay is not None:
            return self._overlay.is_mounted()
        return False

    def clean(self, mode="release", recursive=True, build_engine=None, **kwargs):
        if recursive:
            if self.used_projects:
                ws = self.get_workspace()
                for used_project_name in self.used_projects:
                    used_project = ws.get_simulation_project(used_project_name, None)
                    if used_project is not None:
                        used_project.clean(mode=mode, recursive=recursive, build_engine=build_engine, **kwargs)
            else:
                opp = self.get_omnetpp_project()
                if opp is not None:
                    opp.clean(mode=mode, build_engine=build_engine)
        if self._overlay is not None:
            self._overlay.clean()
            return None
        import opp_repl.simulation.build
        return opp_repl.simulation.build.clean_project(simulation_project=self, mode=mode, build_engine=build_engine, **kwargs)

    def get_num_runs_in_config(self, ini_path, config, mode="release"):
        """
        Returns the number of runs of a config of an ini file, or None, after a warning, if it cannot be determined
        (see :py:meth:`get_num_runs_in_configs`).
        """
        return self.get_num_runs_in_configs(ini_path, [config], mode=mode)[config]

    def get_num_runs_in_configs(self, ini_path, configs, mode="release", errors=None):
        """
        Returns the number of runs of each of the configs of an ini file, as a dict ``{config: num_runs}``; a number
        is None, after a warning, if it cannot be determined. The dict ``errors``, if given, then receives the reason
        for that config, for example the error message of opp_run.

        A file without ``include``, ``repeat`` and ``${...}`` has one run in each config. Otherwise one ``opp_run -a``
        counts the runs of all configs of the file, without the libraries of the project, unless the file has a
        ``configuration-class``, which is in them. If that call fails, for example because one config of the file
        extends a config that does not exist, each config is counted on its own with ``-q numruns``, so that only the
        configs that cannot be counted are left out.
        """
        num_runs_fast_regex = re.compile(r"(?m).*^\s*(include\s+.*\.ini|repeat\s*=\s*[0-9]+|.*\$\{.*\})")
        inifile_text = read_file(ini_path)
        if not num_runs_fast_regex.search(inifile_text):
            return {config: 1 for config in configs}
        working_directory = os.path.dirname(ini_path)
        ini_file = os.path.basename(ini_path)
        configuration_class_regex = re.compile(r"\s*configuration-class\s*=\s*(\w+)")
        def fail(reason, failed_configs):
            _logger.warning("Cannot determine number of runs: " + reason + " in " + working_directory)
            if errors is not None:
                errors.update({config: reason for config in failed_configs})
            return {config: None for config in failed_configs}
        try:
            # The fast path: the configuration reader of OMNeT++ in this process. InifileContents went with the cffi
            # binding (69d8693), so this raises a NameError, and opp_run counts the runs, until a binding gives it again.
            inifile_contents = InifileContents(ini_path)
            return {config: inifile_contents.getNumRunsInConfig(config) for config in configs}
        except Exception as e:
            if configuration_class_regex.search(inifile_text):
                if self.opp_env_workspace:
                    return fail("an ini file with configuration-class in an opp_env workspace", configs)
                executable = self.get_executable(mode=mode)
                library_args = self.get_default_args()
            else:
                if self.opp_env_workspace:
                    omnetpp_project = self.get_omnetpp_project()
                    suffix = omnetpp_project.get_library_suffix(mode=mode) if omnetpp_project else "_release"
                    executable = shutil.which("opp_run" + suffix) or shutil.which("opp_run")
                else:
                    executable = self.get_omnetpp_project().get_executable(mode=mode)
                if executable is None or not os.path.exists(executable):
                    return fail("opp_run not found", configs)
                library_args = []
            result = run_command_with_logging([executable, *library_args, "-s", "-f", ini_file, "-a"], cwd=working_directory, env=self.get_env(mode=mode), command_line_logger=_logger)
            if result.returncode == 0:
                num_runs_in_ini_file = {match.group(1): int(match.group(2)) for match in re.finditer(r"(?m)^Config (.+): (\d+)$", result.stdout)}
            else:
                _logger.info("Counting the runs of each config on its own: " + result.stderr.strip() + " in " + working_directory)
                num_runs_in_ini_file = {}
            num_runs = dict()
            for config in configs:
                if config in num_runs_in_ini_file:
                    num_runs[config] = num_runs_in_ini_file[config]
                else:
                    result = run_command_with_logging([executable, *self.get_default_args(), "-s", "-f", ini_file, "-c", config, "-q", "numruns"], cwd=working_directory, env=self.get_env(mode=mode), command_line_logger=_logger)
                    if result.returncode == 0:
                        # KLUDGE: this was added to test source dependency based task result caching
                        num_runs[config] = int(re.sub(r"INI dependency: (.*)", "", result.stdout))
                    else:
                        num_runs.update(fail(result.stderr.strip() or f"opp_run exited with {result.returncode}", [config]))
            return num_runs

    # KLUDGE TODO replace this with a Python binding to the C++ configuration reader
    def collect_ini_file_simulation_configs(self, ini_path, mode="release"):
        def get_inherited(config_dicts, config, key):
            config_dict = config_dicts[config]
            if config_dict.get(key) is not None:
                return config_dict[key]
            if config_dict.get("extends") is not None:
                for base_config in config_dict["extends"].split(","):
                    if base_config in config_dicts:
                        value = get_inherited(config_dicts, base_config, key)
                        if value is not None:
                            return value
            return config_dicts["General"].get(key)
        def create_config_dict(config):
            # All keys default to None so the parse loop below can implement first-wins
            # uniformly (assign only while still None), matching OMNeT++'s ini resolution
            # for duplicate keys within a section. The real defaults (False / "DONE") are
            # applied at the consumption site further down.
            return {"config": config, "abstract": None, "emulation": None, "expected_result": None, "user_interface": None, "description": None, "network": None, "extends": None, "sim_time_limit": None, "cpu_time_limit": None, "real_time_limit": None, "bounded": None, "record_eventlog": None}
        def set_first(config_dict, line, key, value=r"(.*)", convert=lambda s: s, allow_comment=False):
            # Derive the ini key ("sim_time_limit" -> "sim-time-limit") from the dict key so
            # the two can never drift, and keep only the FIRST occurrence within a section
            # (first-wins, matching OMNeT++'s resolution). allow_comment=True also matches a
            # commented-out (#...) directive line.
            prefix = r"#? *" if allow_comment else r" *"
            match = re.match(prefix + key.replace("_", "-") + r" *= *" + value, line)
            if match and config_dict.get(key) is None:
                config_dict[key] = convert(match.group(1))
        def parse_true_or_false(key, value):
            # These directives decide which runs are tested, so a value that is neither true nor false (a typo, "yes",
            # "1", a quoted "true", "TRUE") stops the reading of the file, instead of quietly meaning false. As in
            # OMNeT++, the case of the letters matters.
            value = value.strip()
            if value not in ("true", "false"):
                raise ValueError(f"{ini_path}:{line_number}: the value of {key} must be true or false, not {value!r}")
            return value == "true"
        simulation_configs = []
        working_directory = os.path.dirname(ini_path)
        ini_file = os.path.basename(ini_path)
        file = open(ini_path, encoding="utf-8")
        config_dicts = {"General": create_config_dict("General")}
        config_dict = {}
        for line_number, line in enumerate(file, 1):
            match = re.match(r"\[(Config +)?(.*?)\]", line)
            if match:
                config = match.group(2) or match.group(3)
                config_dict = create_config_dict(config)
                config_dicts[config] = config_dict
            # the value is all of the line up to a comment
            set_first(config_dict, line, "abstract", r"([^#]*)", lambda s: parse_true_or_false("abstract", s), allow_comment=True)
            set_first(config_dict, line, "emulation", r"([^#]*)", lambda s: parse_true_or_false("emulation", s), allow_comment=True)
            set_first(config_dict, line, "expected_result", r"\"(\w+)\"", allow_comment=True)
            set_first(config_dict, line, "bounded", r"([^#]*)", lambda s: parse_true_or_false("bounded", s), allow_comment=True)
            # remove the comment, but not a '#' inside a quoted value: an even number of
            # quotes follows a '#' that starts a comment
            line = re.sub(r'#(?=(?:[^"]*"[^"]*")*[^"]*$).*', "", line).strip()
            set_first(config_dict, line, "extends", r"(\w+)")
            set_first(config_dict, line, "user_interface", r"\"*(\w+)\"")
            set_first(config_dict, line, "description", r"\"(.*)\"")
            set_first(config_dict, line, "network")
            set_first(config_dict, line, "sim_time_limit")
            set_first(config_dict, line, "cpu_time_limit")
            set_first(config_dict, line, "real_time_limit")
            set_first(config_dict, line, "record_eventlog")
        general_config_dict = config_dicts["General"]
        num_runs_errors = {}
        num_runs_in_configs = self.get_num_runs_in_configs(ini_path, list(config_dicts), mode=mode, errors=num_runs_errors)
        relative_working_directory = os.path.relpath(working_directory, self.get_full_path("."))
        # The directive "# emulation = true" or "# emulation = false" in its section, in a config that it extends or in
        # [General] decides whether a config is an emulation config. Only a config without the directive is decided by
        # its folder: a project whose emulation configs lack the directive names their folders in its .opp file, with
        # emulation_working_directory_filter (INET does). opp_repl itself assumes nothing about the names of a
        # project's folders.
        is_emulation_folder = self.emulation_working_directory_filter is not None and re.search(self.emulation_working_directory_filter, relative_working_directory) is not None
        for config, config_dict in config_dicts.items():
            config = config_dict["config"]
            num_runs = num_runs_in_configs[config]
            num_runs_error = None
            if num_runs is None:
                # A config whose runs cannot be counted stays, with one run, whose task gives ERROR with the reason: a
                # broken config is not left out of a test without a result.
                num_runs = 1
                num_runs_error = num_runs_errors.get(config, "the number of runs cannot be determined")
            sim_time_limit = get_inherited(config_dicts, config, "sim_time_limit")
            cpu_time_limit = get_inherited(config_dicts, config, "cpu_time_limit")
            real_time_limit = get_inherited(config_dicts, config, "real_time_limit")
            explicit_bounded = get_inherited(config_dicts, config, "bounded")
            if explicit_bounded is None:
                bounded = bool(sim_time_limit or cpu_time_limit or real_time_limit)
            else:
                bounded = explicit_bounded
            description = config_dict["description"]
            description_abstract = (re.search(r"\((a|A)bstract\)", description) is not None) if description else False
            abstract = (config_dict["network"] is None and config_dict["config"] == "General") or bool(config_dict["abstract"]) or description_abstract
            emulation = get_inherited(config_dicts, config, "emulation")
            if emulation is None:
                emulation = is_emulation_folder
            expected_result = config_dict["expected_result"] or "DONE"
            user_interface = config_dict["user_interface"] or general_config_dict["user_interface"]
            # any value but false, also an iteration variable, can turn on the eventlog
            record_eventlog = get_inherited(config_dicts, config, "record_eventlog")
            record_eventlog = record_eventlog is not None and record_eventlog.strip('" ').lower() != "false"
            simulation_config = SimulationConfig(self, relative_working_directory, ini_file=ini_file, config=config, sim_time_limit=sim_time_limit, cpu_time_limit=cpu_time_limit, real_time_limit=real_time_limit, bounded=bounded, num_runs=num_runs, abstract=abstract, emulation=emulation, expected_result=expected_result, user_interface=user_interface, description=description, record_eventlog=record_eventlog, num_runs_error=num_runs_error)
            simulation_configs.append(simulation_config)
        return simulation_configs

    def collect_all_simulation_configs(self, ini_path_globs, concurrent=True, build=None, mode="release", build_engine=None, **kwargs):
        def local_collect_ini_file_simulation_configs(ini_path):
            return self.collect_ini_file_simulation_configs(ini_path, mode=mode)
        _logger.info(f"Collecting {self.name} simulation configs started")
        ini_paths = [f for f in itertools.chain.from_iterable(map(lambda g: glob.glob(g, recursive=True), ini_path_globs)) if os.path.isfile(f)]
        if build is None:
            build = get_default_build_argument()
        # a dry run builds nothing: the tasks say what they would build
        if build and not kwargs.get("dry_run"):
            self.build(mode=mode, build_engine=build_engine)
        if concurrent:
            pool = multiprocessing.pool.ThreadPool(get_num_jobs())
            result = list(itertools.chain.from_iterable(pool.map(local_collect_ini_file_simulation_configs, ini_paths)))
        else:
            result = list(itertools.chain.from_iterable(map(local_collect_ini_file_simulation_configs, ini_paths)))
        result.sort(key=lambda element: (element.working_directory, element.ini_file, element.config))
        # Drop configs whose owning feature is disabled: their network's NED is
        # not built, so no simulation (fingerprint, statistical, chart, ...) can
        # run them -- they would only ERROR. Mirrors the build's feature-folder
        # exclusion, resolved through the NED folders so example/showcase configs
        # outside src/ are matched too.
        from opp_repl.simulation.features import get_disabled_feature_config_folders
        disabled_folders = get_disabled_feature_config_folders(self)
        if disabled_folders:
            def _in_disabled_folder(working_directory):
                return any(working_directory == d or working_directory.startswith(d + os.sep) for d in disabled_folders)
            kept = [c for c in result if not _in_disabled_folder(c.working_directory)]
            num_excluded = len(result) - len(kept)
            if num_excluded:
                _logger.info(f"Excluded {num_excluded} {self.name} simulation configs in disabled-feature folders: {disabled_folders}")
            result = kept
        _logger.info(f"Collecting {self.name} simulation configs ended")
        return result

    def get_all_simulation_configs(self, **kwargs):
        ini_path_globs = list(map(lambda ini_file_folder: self.get_full_path(os.path.join(ini_file_folder, "**/*.ini")), self.ini_file_folders))
        return self.collect_all_simulation_configs(ini_path_globs, **kwargs)

    def _compute_simulation_configs_freshness_key(self):
        ini_path_globs = [self.get_full_path(os.path.join(f, "**/*.ini")) for f in self.ini_file_folders]
        ini_paths = sorted(p for g in ini_path_globs for p in glob.glob(g, recursive=True) if os.path.isfile(p))
        mtimes = tuple(os.path.getmtime(p) for p in ini_paths)
        # Feature state decides which configs are collected (disabled-feature
        # folders are dropped), so a change to it must invalidate the cache.
        feature_files = tuple(
            (fp, os.path.getmtime(fp))
            for fp in (self.get_full_path(".oppfeatures"), self.get_full_path(".oppfeaturestate"))
            if os.path.exists(fp))
        return (tuple(ini_paths), mtimes, feature_files)

    def get_simulation_configs(self, **kwargs):
        freshness_key = self._compute_simulation_configs_freshness_key()
        if self.simulation_configs is None or freshness_key != self._simulation_configs_freshness_key:
            self.ensure_mounted()
            self.simulation_configs = self.get_all_simulation_configs(**kwargs)
            self._simulation_configs_freshness_key = freshness_key
        return list(builtins.filter(lambda simulation_config: simulation_config.matches_filter(**kwargs), self.simulation_configs))

    def select_simulation_configs(self, simulation_configs, **kwargs):
        """Returns this project's own simulation configs corresponding to the given ones.

        A simulation config belongs to the project it was collected from, and a simulation task
        takes its executable, working directory and result paths from that project alone. So a
        config list collected elsewhere cannot be used as is; it only names which configs are
        wanted, and this project answers with its own.
        """
        keys = {simulation_config.get_key() for simulation_config in simulation_configs}
        return [c for c in self.get_simulation_configs(**kwargs) if c.get_key() in keys]

    def get_binary_simulation_distribution_file_paths(self):
        if self.binary_simulation_distribution_file_paths is None:
            self.binary_simulation_distribution_file_paths = self.collect_binary_simulation_distribution_file_paths()
        return self.binary_simulation_distribution_file_paths

    def get_analysis_files(self, filter=".*", exclude_filter=None, full_match=False, **kwargs):
        def _is_anf_v2(filename):
            return 'version="2"' in open(filename, "rt").read()
        simulation_project_path = self.get_full_path(".")
        analysis_file_names = map(lambda path: os.path.relpath(path, simulation_project_path), glob.glob(simulation_project_path + "/**/*.anf", recursive = True))
        return builtins.filter(lambda analysis_file_name: _is_anf_v2(simulation_project_path + "/" + analysis_file_name) and matches_filter(analysis_file_name, filter, exclude_filter, full_match), analysis_file_names)

from opp_repl.simulation.workspace import *  # noqa: F401,F403 — re-export workspace API


# -- Git worktree helpers -------------------------------------------------

def _get_git_root(path, optional=False):
    """Return the absolute path of the git repository root containing *path*.

    If *optional* is true, return ``None`` when *path* is not inside a git
    repository (without logging git's stderr).
    """
    if optional:
        probe = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=path, capture_output=True, text=True,
        )
        return os.path.abspath(probe.stdout.strip()) if probe.returncode == 0 else None
    result = run_command_with_logging(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=path, error_message="Failed to determine git root",
        command_line_logger=_logger,
    )
    return os.path.abspath(result.stdout.strip())

# The marker file of a worktree that opp_repl made. It is in the administration directory of the
# worktree (.git/worktrees/<name>), thus it is not a file of the checkout. It records the commit
# that opp_repl checked out, its time is the time of the last use, and each process that uses
# the worktree holds a shared lock on it.
_WORKTREE_MARKER_FILE_NAME = "opp_repl"

# worktree path -> the open marker file on which this process holds the shared lock
_worktree_locks = {}

def get_unused_worktree_max_age_days():
    """Return the number of days after which opp_repl removes a worktree that it made and that
    nobody uses (see :py:func:`remove_unused_worktrees`), or ``None`` when opp_repl removes no
    worktree by its age.

    The environment variable ``OPP_WORKTREE_MAX_AGE_DAYS`` gives the number, 14 by default. The
    value ``none`` turns the removal off.
    """
    value = os.environ.get("OPP_WORKTREE_MAX_AGE_DAYS", "14")
    return None if value.strip().lower() == "none" else float(value)

def _run_git(args, cwd):
    """Run a git query in *cwd*. Return its output, or ``None`` when git gives an error."""
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None

def _resolve_git_commit(git_root, git_hash):
    """Return the full hash of the commit that *git_hash* names: a hash, a tag or a branch name."""
    commit = _run_git(["rev-parse", "--verify", "--quiet", git_hash + "^{commit}"], git_root)
    if not commit:
        raise RuntimeError(f"Cannot find the git commit {git_hash!r} in {git_root}")
    return commit

def _get_worktree_git_dir(worktree_path):
    """Return the administration directory (.git/worktrees/<name>) of the linked worktree at
    *worktree_path*, or ``None`` when the folder is not the top folder of a linked worktree."""
    if not os.path.isdir(worktree_path):
        return None
    top_level = _run_git(["rev-parse", "--show-toplevel"], worktree_path)
    git_dir = _run_git(["rev-parse", "--absolute-git-dir"], worktree_path)
    common_dir = _run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], worktree_path)
    if not top_level or os.path.realpath(top_level) != os.path.realpath(worktree_path) or not git_dir or git_dir == common_dir:
        return None
    return git_dir

def _get_worktree_marker_path(worktree_path):
    """Return the path of the marker file of the linked worktree at *worktree_path*, or ``None``
    when the folder is not the top folder of a linked worktree."""
    git_dir = _get_worktree_git_dir(worktree_path)
    return os.path.join(git_dir, _WORKTREE_MARKER_FILE_NAME) if git_dir else None

def _lock_worktree(worktree_path):
    """Record that this process uses a worktree that opp_repl made: hold a shared lock on its marker
    file until the process ends or removes the worktree, and set the time of the last use."""
    marker_path = _get_worktree_marker_path(worktree_path)
    if marker_path is None or not os.path.exists(marker_path):
        return
    if worktree_path not in _worktree_locks and fcntl is not None:
        marker_file = open(marker_path)
        fcntl.flock(marker_file, fcntl.LOCK_SH)
        _worktree_locks[worktree_path] = marker_file
    os.utime(marker_path)

def _unlock_worktree(worktree_path):
    """Record that this process does not use the worktree any more: set the time of the last use
    and release the lock."""
    marker_file = _worktree_locks.pop(worktree_path, None)
    if marker_file is not None:
        try:
            os.utime(marker_file.name)
        except OSError:
            pass # the worktree is gone
        marker_file.close()

@atexit.register
def _unlock_worktrees():
    # The time of the marker file is then later than each file that this process made in the
    # worktree. A process that stops without this step leaves newer files, and the worktree stays.
    for worktree_path in list(_worktree_locks):
        _unlock_worktree(worktree_path)

def _find_process_in_folder(folder):
    """Return a description of a process of the user that has its working directory, an open file
    or a mapped file in *folder*, or ``None`` when there is no such process. Raise ``OSError``
    when the processes cannot be examined, as on a system without /proc.

    The processes of other users are not examined: their data is not readable.
    """
    folder = os.path.realpath(folder)
    prefix = folder + os.sep
    user_id = os.getuid()
    for process_id in os.listdir("/proc"):
        if not process_id.isdigit():
            continue
        process_folder = os.path.join("/proc", process_id)
        try:
            if os.stat(process_folder).st_uid != user_id:
                continue
            links = [os.path.join(process_folder, "cwd")] + [os.path.join(process_folder, "fd", name) for name in os.listdir(os.path.join(process_folder, "fd"))]
            paths = []
            for link in links:
                try:
                    paths.append(os.readlink(link))
                except OSError:
                    pass
            with open(os.path.join(process_folder, "maps")) as maps_file:
                for line in maps_file:
                    fields = line.split(None, 5) # the sixth field is the path of a mapped file
                    if len(fields) == 6:
                        paths.append(fields[5].rstrip("\n"))
            if any(path == folder or path.startswith(prefix) for path in paths):
                with open(os.path.join(process_folder, "comm")) as comm_file:
                    return f"process {process_id} ({comm_file.read().strip()})"
        except OSError:
            continue # the process ended in the meantime
    return None

def _remove_git_worktree(worktree_path, max_age_days=None):
    """Remove a worktree that opp_repl made, but only with the proof that nobody uses it. Return
    ``None`` when the worktree is removed, and the reason as a text when it stays.

    The proof has five checks:

    1. opp_repl made the worktree: it has the marker file.
    2. No opp_repl process uses it: nobody holds the lock on the marker file.
    3. Nobody worked in it after the last use of opp_repl:

       - its HEAD is detached at the commit that opp_repl checked out, and it never moved;
       - ``git status`` shows no changed and no new file;
       - it has no other git repository in it;
       - no file or folder in it is newer than the marker file, whose time is the end of the
         last use. This part also covers the files that git ignores: the build output and the
         result files of opp_repl are older than the marker, and a file that somebody wrote
         later is newer.

    4. No process of the user has its working directory, an open file or a mapped file in it.
    5. A branch, a remote branch or a tag contains its commit. The HEAD of a worktree keeps
       its commit, thus the removal of the worktree must not be the loss of the commit.

    With *max_age_days*, the worktree also stays when its last use is not that old. git removes
    the worktree without ``--force``, thus it does the ``git status`` part of check 3 again.
    """
    marker_path = _get_worktree_marker_path(worktree_path)
    if marker_path is None or not os.path.exists(marker_path):
        return "opp_repl did not make it"
    if fcntl is None:
        return "this system has no file locks, thus opp_repl cannot know if a process uses it"
    if worktree_path in _worktree_locks:
        return "this process uses it"
    with open(marker_path) as marker_file:
        try:
            fcntl.flock(marker_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "another opp_repl process uses it"
        if max_age_days is not None:
            age_days = (time.time() - os.stat(marker_path).st_mtime) / 86400
            if age_days < max_age_days:
                return f"its last use was {age_days:.1f} days ago"
        commit = json.load(marker_file).get("commit")
        if _run_git(["rev-parse", "HEAD"], worktree_path) != commit or _run_git(["symbolic-ref", "-q", "HEAD"], worktree_path):
            return "its HEAD is not the detached commit that opp_repl checked out"
        head_log_path = os.path.join(os.path.dirname(marker_path), "logs", "HEAD")
        if os.path.exists(head_log_path):
            with open(head_log_path) as head_log_file:
                if len(head_log_file.readlines()) > 1:
                    return "its HEAD moved after opp_repl made it"
        # the options make the answer independent of the git settings of the user
        if _run_git(["status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none"], worktree_path) != "":
            return "it has changed or new files"
        for description, find_args in [("it has another git repository in it", ["-mindepth", "2", "-name", ".git"]),
                                       ("somebody wrote into it after the last use of opp_repl", ["-newer", marker_path])]:
            result = subprocess.run(["find", worktree_path, *find_args, "-print", "-quit"], capture_output=True, text=True)
            if result.returncode != 0:
                return "opp_repl cannot examine its files"
            if result.stdout.strip():
                return f"{description}: {result.stdout.strip()}"
        if not _run_git(["for-each-ref", "--count=1", "--contains", commit, "refs/heads", "refs/remotes", "refs/tags"], worktree_path):
            return "no branch and no tag contains its commit, thus its removal can be the loss of the commit"
        try:
            process = _find_process_in_folder(worktree_path)
        except OSError:
            return "opp_repl cannot examine the processes on this system"
        if process:
            return f"{process} has its working directory or a file in it"
        common_dir = _run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], worktree_path)
        result = subprocess.run(["git", "--git-dir", common_dir, "worktree", "remove", worktree_path], cwd=os.path.dirname(worktree_path), capture_output=True, text=True)
        if result.returncode != 0:
            return "git did not remove it: " + result.stderr.strip()
    return None

def _remove_unused_git_worktrees(git_root, max_age_days):
    """Try to remove each worktree of the repository at *git_root* that opp_repl made. Return a
    dictionary from the path of each such worktree to ``None`` (removed) or to the reason why it
    stays."""
    reasons = {}
    for line in (_run_git(["worktree", "list", "--porcelain"], git_root) or "").splitlines():
        if line.startswith("worktree "):
            worktree_path = line[len("worktree "):]
            marker_path = _get_worktree_marker_path(worktree_path)
            if marker_path is not None and os.path.exists(marker_path):
                reasons[worktree_path] = _remove_git_worktree(worktree_path, max_age_days)
                if reasons[worktree_path] is None:
                    _logger.info(f"Removed the unused git worktree {worktree_path}")
                else:
                    _logger.debug(f"The git worktree {worktree_path} stays: {reasons[worktree_path]}")
    return reasons

def remove_unused_worktrees(simulation_project=None, max_age_days=0):
    """Remove the git worktrees that opp_repl made for the repository of *simulation_project*
    (see :py:func:`make_worktree_simulation_project`) and that nobody uses.

    opp_repl removes a worktree only with the proof that nobody uses it and that the removal
    loses nothing; the five checks are in :py:func:`_remove_git_worktree`. opp_repl never touches a worktree that it did not make.
    opp_repl calls this function itself before it makes a worktree, with the age of
    :py:func:`get_unused_worktree_max_age_days`.

    Parameters:
        simulation_project (:py:class:`SimulationProject`):
            A project in the repository. If ``None``, the default simulation project is used.
        max_age_days (number):
            A worktree stays when its last use is not this old. The default 0 removes each
            worktree that nobody uses.

    Returns (dict):
        The path of each worktree that opp_repl made, with ``None`` when the worktree is removed
        and with the reason as a text when it stays.
    """
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    return _remove_unused_git_worktrees(_get_git_root(os.path.abspath(simulation_project.get_root_path())), max_age_days)

def _make_git_worktree(git_root, git_hash):
    """Ensure a worktree of *git_root* at the commit of *git_hash* exists and return its path.

    The worktree is placed next to *git_root*, named ``<basename>-<short_hash>`` after the
    commit that *git_hash* names. A hash, a tag and a branch name of one commit thus give one
    worktree, and a branch that moved gives another worktree. If the worktree exists, it is
    used again.

    opp_repl puts a marker file into each worktree that it makes (see
    :py:func:`_remove_git_worktree`). A folder with the name of the worktree and without the
    marker is used only when its HEAD is the commit; opp_repl puts no marker into it and never
    removes it.
    """
    commit = _resolve_git_commit(git_root, git_hash)
    worktree_path = os.path.join(os.path.dirname(git_root), os.path.basename(git_root) + "-" + commit[:10])
    if not os.path.isdir(worktree_path):
        max_age_days = get_unused_worktree_max_age_days()
        if max_age_days is not None:
            _remove_unused_git_worktrees(git_root, max_age_days)
        run_command_with_logging(
            ["git", "worktree", "prune"],
            cwd=git_root,
            command_line_logger=_logger,
        )
        run_command_with_logging(
            ["git", "worktree", "add", "--detach", "-q", worktree_path, commit],
            cwd=git_root, error_message="Failed to create git worktree",
            command_line_logger=_logger,
        )
        with open(_get_worktree_marker_path(worktree_path), "w") as marker_file:
            json.dump({"commit": commit, "ref": git_hash}, marker_file)
    else:
        head = _run_git(["rev-parse", "HEAD"], worktree_path) if _get_worktree_git_dir(worktree_path) else None
        if head != commit:
            state = f"its HEAD is the commit {head[:10]}" if head else "it is not a git worktree"
            raise RuntimeError(f"Cannot use the folder {worktree_path} for the git commit {commit[:10]} ({git_hash!r}): {state}")
    _lock_worktree(worktree_path)
    _logger.info(f"Using the git worktree {worktree_path} for the commit {commit[:10]} ({git_hash!r})")
    return worktree_path

def make_worktree_simulation_project(simulation_project, git_hash):
    """Create a git worktree at *git_hash* and return a new :py:class:`SimulationProject` for it.

    The worktree is placed next to the git repository root, named
    ``<basename>-<short_hash>`` after the commit that *git_hash* names.  If the
    worktree already exists, it is reused.  The process holds a lock on the
    worktree until it ends, thus no other opp_repl process removes it.

    Sub-projects whose root folder is a subdirectory of the git repository
    (e.g. ``samples/histograms`` inside *omnetpp*) are handled automatically:
    the worktree is created at the repository level and the returned project
    points to the matching subdirectory within it.  If the project's
    :py:class:`OmnetppProject` lives in the same repository, it is similarly
    redirected to the worktree.

    The returned project is registered in the source project's workspace
    under key ``(name, commit)``, where *commit* is the full hash of the
    commit, so repeated calls for the same commit return the cached project
    (preserving lazily-populated state such as ``simulation_configs``).
    :py:func:`remove_worktree_simulation_project` unregisters it again.

    Parameters:
        simulation_project (:py:class:`SimulationProject`):
            The source project whose repository is checked out.
        git_hash (str):
            A git commit-ish (hash, tag, branch name, etc.).

    Returns:
        :py:class:`SimulationProject`: A new project rooted at the worktree.
    """
    src_root = os.path.abspath(simulation_project.get_root_path())

    git_root = _get_git_root(src_root, optional=True)
    if git_root is None:
        raise RuntimeError(
            f"Cannot compare across commits: simulation project {simulation_project.name!r} "
            f"at {src_root} is not in a git repository. This operation requires the project "
            f"to be a git checkout."
        )
    # the key is the commit and not the text of the ref: a branch name can move to another commit
    commit = _resolve_git_commit(git_root, git_hash)
    workspace = simulation_project.get_workspace()
    cached = workspace.get_simulation_projects().get((simulation_project.name, commit))
    if cached is not None:
        return cached

    worktree_path = _make_git_worktree(git_root, git_hash)

    import copy
    project = copy.copy(simulation_project)
    project.version = commit
    rel_path = os.path.relpath(src_root, git_root)
    project.root_folder = worktree_path if rel_path == "." else os.path.join(worktree_path, rel_path)
    project.simulation_configs = None
    project._overlay = None

    # If the OMNeT++ installation lives in the same git repo, redirect it
    # into the worktree so that builds use the matching OMNeT++ version.
    # OMNeT++ may be installed outside of git (release tarball, package),
    # in which case we skip the redirect.
    omnetpp_project = simulation_project.get_omnetpp_project()
    if omnetpp_project is not None and omnetpp_project.has_root_path():
        omnetpp_root = os.path.abspath(omnetpp_project.get_root_path())
        omnetpp_git_root = _get_git_root(omnetpp_root, optional=True)
        if omnetpp_git_root == git_root:
                omnetpp_project_copy = copy.copy(omnetpp_project)
                omnetpp_rel = os.path.relpath(omnetpp_root, git_root)
                omnetpp_project_copy.root_folder = worktree_path if omnetpp_rel == "." else os.path.join(worktree_path, omnetpp_rel)
                project.omnetpp_project = omnetpp_project_copy

    workspace.set_simulation_project(simulation_project.name, commit, project)
    return project

def remove_worktree_simulation_project(simulation_project):
    """Remove the git worktree backing *simulation_project*.

    Counterpart to :py:func:`make_worktree_simulation_project`.  The worktree
    is located by asking ``git rev-parse --show-toplevel`` from the project's
    root folder (so sub-directory projects are handled correctly).  It is
    removed only with the proof that nobody uses it (see
    :py:func:`_remove_git_worktree`) and without ``--force``; a worktree that
    stays gives a warning with the reason.  If the path no longer exists, the
    worktree removal is skipped.  The project is unregistered from its
    workspace in each case.

    Parameters:
        simulation_project (:py:class:`SimulationProject`):
            A project returned by :py:func:`make_worktree_simulation_project`.
    """
    root = simulation_project.get_root_path()
    if root and os.path.isdir(root):
        result = run_command_with_logging(
            ["git", "rev-parse", "--show-toplevel"], cwd=root,
            error_message="Failed to locate worktree top",
            command_line_logger=_logger)
        worktree_top = os.path.abspath(result.stdout.strip())
        # this process does not use the worktree any more
        _unlock_worktree(worktree_top)
        reason = _remove_git_worktree(worktree_top)
        if reason is not None:
            _logger.warning(f"The git worktree {worktree_top} stays: {reason}")
    workspace = simulation_project.get_workspace()
    workspace.get_simulation_projects().pop(
        (simulation_project.name, simulation_project.version), None)

def create_project(name, path=None, template="executable", namespace=False, omnetpp_project="omnetpp"):
    """
    Creates a new simulation project directory with boilerplate files.

    The generated files are sufficient to immediately build and run the project
    using :py:func:`build_project <opp_repl.simulation.build.build_project>` and
    :py:func:`run_simulations <opp_repl.simulation.task.run_simulations>` after
    adding NED network definitions and C++ simple module implementations.

    Parameters:
        name (string):
            The project name.  Used for the directory name, the ``.opp`` file,
            and the executable output name.

        path (string or None):
            The parent directory where the project folder will be created.
            If ``None``, defaults to the current working directory.

        template (string):
            The project template to use.  Currently only ``"executable"`` is
            supported, which creates a standalone simulation executable.

        namespace (bool):
            If ``True``, the generated ``package.ned`` will contain an
            ``@namespace(<name>)`` directive, and C++ code must wrap
            ``Define_Module()`` calls in a matching ``namespace <name> { ... }``
            block.  If ``False`` (the default), no namespace is used and
            both NED types and C++ class registrations live in the global
            namespace.  Mismatched namespaces cause *"Class not found"*
            errors at runtime.

        omnetpp_project (string):
            The name of the OMNeT++ project to reference in the ``.opp`` file.

    Returns (:py:class:`SimulationProject`):
        The newly created and registered simulation project.
    """
    from opp_repl.simulation.workspace import load_opp_file
    if path is None:
        path = os.getcwd()
    project_dir = os.path.join(path, name)
    if os.path.isdir(project_dir) and os.listdir(project_dir):
        raise Exception(f"Directory '{project_dir}' already exists and is not empty")
    os.makedirs(project_dir, exist_ok=True)
    _logger.info(f"Creating project '{name}' in {project_dir}")

    _write_project_file(project_dir, f"{name}.opp", textwrap.dedent(f"""\
        SimulationProject(
            name="{name}",
            root_folder=".",
            omnetpp_project="{omnetpp_project}",
            build_types=["executable"],
            ned_folders=["."],
            ini_file_folders=["."],
        )
    """))

    _write_project_file(project_dir, ".oppbuildspec", textwrap.dedent("""\
        <?xml version="1.0" encoding="UTF-8" standalone="no"?>
        <buildspec version="4.0">
            <dir makemake-options="--deep --meta:recurse --meta:export-library --meta:use-exported-libs --meta:feature-cflags --meta:feature-ldflags" path="." type="makemake"/>
        </buildspec>
    """))

    _write_project_file(project_dir, ".nedfolders", ".\n")

    if namespace:
        _write_project_file(project_dir, "package.ned", f"@namespace({name});\n")
    else:
        _write_project_file(project_dir, "package.ned", "")

    _write_project_file(project_dir, "omnetpp.ini", textwrap.dedent("""\
        [General]
    """))

    opp_file = os.path.join(project_dir, f"{name}.opp")
    _logger.info(f"Creating project '{name}' done")
    return load_opp_file(os.path.abspath(opp_file))

def _write_project_file(directory, filename, content):
    filepath = os.path.join(directory, filename)
    if os.path.exists(filepath):
        _logger.debug(f"Skipping existing file {filepath}")
        return
    with open(filepath, "w") as f:
        f.write(content)
    _logger.debug(f"Created {filepath}")

