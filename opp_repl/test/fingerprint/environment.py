"""
This module describes the environment in which a fingerprint was recorded, as one string that a store entry keeps in
its ``recorded_with`` field, for example ``omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39``.

The string has these parts, in this order, separated by ``; ``:

- ``omnetpp-<version>``;
- ``<name>-<version>`` of each project that the project uses, recursively, for example INET for Simu5G. The
  project's own version is not in it: its store is in its git repository, which gives the code of each value;
- the build mode, for example ``debug``;
- the compiler, for example ``clang-18.1.3``;
- the platform, for example ``linux-x86_64-glibc2.39``: glibc's math functions differ between its versions. It is
  the glibc that the simulation executable loads, which is not always the system's.

The version of a project is the ``git describe`` of its checkout, with the name of the project instead of the prefix
of its tags (``inet-4.7.0-2570-gc3f0cce368``), or ``inet-4.7.0`` at a release tag. Without git, it is the content of
the ``Version`` file of a release folder. It ends with ``-dirty`` if the checkout has changes that can change a
fingerprint: changes in the folders of its C++, msg and NED files.

The string is provenance, not a key: a test compares it with the environment of a run only to explain a mismatch.
"""

import logging
import os
import platform
import re
import shlex
import subprocess

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

ENVIRONMENT_SEPARATOR = "; "
BUILD_MODES = ["debug", "release", "sanitize", "coverage", "profile"]
# the folders of OMNeT++ that make its libraries
OMNETPP_BUILD_FOLDERS = ["src", "include"]
# an untracked file of these kinds in a build folder changes the binaries or the NED: opp_makemake --deep compiles
# every C++ file of the tree, tracked or not
BUILD_FILE_EXTENSIONS = [".cc", ".cpp", ".cxx", ".h", ".hpp", ".hxx", ".msg", ".ned"]

_PROJECT_PART_PATTERN = re.compile(r"(?P<name>.+?)-(?P<version>(\d|g[0-9a-f]{7,}|unknown).*)")
_RELEASE_WITH_COMMIT_PATTERN = re.compile(r"(\d+(?:\.\d+)*)-[0-9a-f]{7,40}")
_HASH_PATTERN = re.compile(r"[0-9a-f]{7,40}")

def _run(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        _logger.debug(f"Cannot run {args[0]}: {e}")
        return None
    return result.stdout.strip() if result.returncode == 0 else None

def _git(folder, *args):
    return _run(["git", "-C", folder, *args])

def _strip_tag_prefix(name, text):
    # the tags of OMNeT++ are omnetpp-X.Y.Z, those of INET and Simu5G vX.Y.Z
    if text.lower().startswith(name.lower() + "-"):
        return text[len(name) + 1:]
    if re.match(r"v\d", text):
        return text[1:]
    return text

def _has_build_changes(root_folder, build_folders):
    status = _git(root_folder, "status", "--porcelain", "--untracked-files=all", "--", *build_folders)
    for line in (status or "").splitlines():
        code, path = line[:2], line[3:]
        if code != "??" or os.path.splitext(path)[1] in BUILD_FILE_EXTENSIONS:
            return True
    return False

def get_project_version(name, root_folder, build_folders):
    """
    Returns the part of the environment string of a project: its name and its version, for example
    ``inet-4.7.0-2570-gc3f0cce368-dirty``, from ``git describe`` if *root_folder* is the top folder of a git checkout,
    else from its ``Version`` file, else ``<name>-unknown``. *build_folders* are the folders, relative to the root,
    whose changes make the version dirty: a change of a tracked file, or an untracked C++, msg or NED file.
    """
    version = None
    top_folder = _git(root_folder, "rev-parse", "--show-toplevel")
    # a project in a subfolder of another checkout, such as a sample of OMNeT++, has no tags of its own
    if top_folder is not None and os.path.realpath(top_folder) == os.path.realpath(root_folder):
        description = _git(root_folder, "describe", "--tags", "--always")
        if description:
            # without a tag, git describe gives the bare commit; the g of the other forms tells that it is one
            version = "g" + description if _HASH_PATTERN.fullmatch(description) else _strip_tag_prefix(name, description)
            if _has_build_changes(root_folder, build_folders or ["."]):
                version += "-dirty"
    if version is None:
        version_file = os.path.join(root_folder, "Version")
        if os.path.isfile(version_file):
            with open(version_file) as file:
                text = file.read().strip()
            if text:
                version = _strip_tag_prefix(name, text)
                match = _RELEASE_WITH_COMMIT_PATTERN.fullmatch(version)
                if match:
                    # a release folder of INET names its commit: inet-4.7.0-dfe270b21f is the release 4.7.0, the same
                    # as a checkout at its tag
                    version = match.group(1)
    return f"{name}-{version or 'unknown'}"

def parse_compiler_version(program, first_line):
    """Returns the compiler part of the environment string from the first line of ``<program> --version``, for example ``clang-18.1.3``."""
    name = os.path.basename(program).lower()
    if "clang" in first_line.lower() or "clang" in name:
        kind = "appleclang" if first_line.startswith("Apple") else "clang"
        match = re.search(r"clang version (\d+(?:\.\d+)*)", first_line)
    elif "g++" in name or "gcc" in name or "c++" == name:
        # g++ (Ubuntu 13.3.0-6ubuntu2~24.04) 13.3.0, or g++ (GCC) 14.2.1 20240910
        kind = "gcc"
        match = re.search(r"\) (\d+(?:\.\d+)+)", first_line)
    else:
        kind = re.sub(r"[^a-z0-9]+", "", name) or "compiler"
        match = re.search(r"(\d+(?:\.\d+)+)", first_line)
    return f"{kind}-{match.group(1) if match else 'unknown'}"

def get_compiler_version(cxx):
    """Returns the compiler part of the environment string of the ``CXX`` of OMNeT++'s ``Makefile.inc``."""
    words = [word for word in shlex.split(cxx or "") if os.path.basename(word) != "ccache"]
    if not words:
        return "compiler-unknown"
    output = _run([words[0], "--version"])
    return parse_compiler_version(words[0], output.splitlines()[0] if output else "")

def get_libc_version(executable=None):
    """
    Returns the C library that an executable loads, for example ``glibc2.39``, or None if it is not known. The C
    library of the Python interpreter is not the right one where the simulations run with another one: an OMNeT++
    built in a Nix shell loads the glibc of Nix, whatever the system's glibc. So the function asks ``ldd`` which
    ``libc.so.6`` the executable loads, and runs that, which prints its version. It falls back to the C library of
    the Python interpreter if it cannot, for example before the executable is built, or on a platform without ``ldd``.
    """
    if executable and os.path.isfile(executable) and platform.system() == "Linux":
        libraries = _run(["ldd", executable])
        match = re.search(r"^\s*libc\.so\.\d+ => (/\S+)", libraries or "", re.MULTILINE)
        if match:
            # glibc's libc.so.6 is executable: GNU C Library (GNU libc) stable release version 2.39.
            match = re.search(r"release version (\d+(?:\.\d+)+)", _run([match.group(1)]) or "")
            if match:
                return "glibc" + match.group(1)
    libc, version = platform.libc_ver()
    return libc + version if libc and version else None

def get_platform(executable=None):
    """Returns the platform part of the environment string of the runs of an executable, for example ``linux-x86_64-glibc2.39``."""
    text = f"{platform.system().lower() or 'platform'}-{platform.machine().lower() or 'unknown'}"
    libc_version = get_libc_version(executable)
    return f"{text}-{libc_version}" if libc_version else text

def get_used_projects(simulation_project):
    """Returns the projects that a project uses, recursively, in the order of their ``used_projects``."""
    used_projects = []
    def add_used_projects(project):
        for name in project.used_projects:
            used_project = project.get_workspace().get_simulation_project(name, None)
            if used_project is None:
                raise Exception(f"the project {project.get_name()} uses the project {name}, which is not loaded")
            if used_project not in used_projects:
                used_projects.append(used_project)
                add_used_projects(used_project)
    add_used_projects(simulation_project)
    return used_projects

def _get_simulation_project_part(project):
    if not project.has_root_path():
        return f"{project.get_name()}-unknown"
    build_folders = list(dict.fromkeys(project.cpp_folders + project.msg_folders + project.ned_folders))
    return get_project_version(project.get_name(), project.get_root_path(), build_folders)

def get_fingerprint_environment(simulation_project, mode):
    """
    Returns the environment string of the runs of a project in a build mode, for example
    ``omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39`` for Simu5G.
    """
    omnetpp_project = simulation_project.get_omnetpp_project()
    has_omnetpp = omnetpp_project is not None and omnetpp_project.has_root_path()
    parts = [get_project_version("omnetpp", omnetpp_project.get_root_path(), OMNETPP_BUILD_FOLDERS) if has_omnetpp else "omnetpp-unknown"]
    parts += [_get_simulation_project_part(used_project) for used_project in get_used_projects(simulation_project)]
    parts.append(mode)
    try:
        parts.append(get_compiler_version(omnetpp_project.get_makefile_inc_config(mode=mode).cxx) if has_omnetpp else "compiler-unknown")
    except Exception as e:
        _logger.debug(f"Cannot find the compiler: {e}")
        parts.append("compiler-unknown")
    try:
        executable = simulation_project.get_executable(mode=mode)
    except Exception as e:
        _logger.debug(f"Cannot find the executable: {e}")
        executable = None
    parts.append(get_platform(executable))
    return ENVIRONMENT_SEPARATOR.join(parts)

def _get_project_key(part):
    match = _PROJECT_PART_PATTERN.fullmatch(part)
    return match.group("name") if match else part

def get_environment_parts(environment):
    """
    Returns the parts of an environment string by their kind: ``{"omnetpp": "omnetpp-6.5.0", "inet": "inet-4.7.0",
    "mode": "debug", "compiler": "clang-18.1.3", "platform": "linux-x86_64-glibc2.39"}``. The kind of the last three
    parts is their position after the build mode, not a list of compiler and platform names, which could never be
    complete. The parts before them are projects, by their names.
    """
    parts = environment.split(ENVIRONMENT_SEPARATOR)
    # a string written by hand may lack the build mode: then each part is its own kind, and a difference names it
    tail_keys = ["mode", "compiler", "platform"] if len(parts) >= 3 and parts[-3] in BUILD_MODES else []
    keys = [_get_project_key(part) for part in parts[:len(parts) - len(tail_keys)]] + tail_keys
    return dict(zip(keys, parts))

def check_environment_string(environment):
    """Raises a ValueError if a text is not an environment string, for example a string given to the converter."""
    example = "omnetpp-6.5.0; inet-4.7.0; debug; clang-18.1.3; linux-x86_64-glibc2.39"
    if not isinstance(environment, str):
        raise ValueError(f"an environment string must be a string such as {example!r}, not {environment!r}")
    parts = environment.split(ENVIRONMENT_SEPARATOR)
    project_keys = [_get_project_key(part) for part in parts[:-3]]
    if len(parts) < 4 or any(not part or re.search(r"\s|;", part) for part in parts) or parts[-3] not in BUILD_MODES or \
       not all(_PROJECT_PART_PATTERN.fullmatch(part) for part in parts[:-3]) or project_keys[0] != "omnetpp" or len(set(project_keys)) != len(project_keys):
        raise ValueError(f"{environment!r} is not an environment string: it has the parts omnetpp-<version>, the <name>-<version> of each used project, "
                         f"the build mode ({', '.join(BUILD_MODES)}), the compiler and the platform, separated by '; ', for example {example!r}")

def get_environment_differences(recorded_with, environment):
    """
    Returns the parts in which the environment of a recorded fingerprint differs from the current one: a list of
    ``(kind, recorded part, current part)``, where a part is None if its string has no part of that kind.
    """
    recorded_parts = get_environment_parts(recorded_with)
    current_parts = get_environment_parts(environment)
    return [(key, recorded_parts.get(key), current_parts.get(key)) for key in dict.fromkeys(list(current_parts) + list(recorded_parts))
            if recorded_parts.get(key) != current_parts.get(key)]

def describe_environment_differences(differences):
    """Returns the differences as text, for example ``recorded with inet-4.6.0, running with inet-4.7.0``."""
    def describe(index):
        return " and ".join(difference[index] or f"no {difference[0]}" for difference in differences)
    return f"recorded with {describe(1)}, running with {describe(2)}"

def describe_failure_environments(failure_differences):
    """
    Returns the line that ends a run of fingerprint tests with FAILs, for example ``12 of 14 FAILs were recorded in
    another environment: 12 with another inet (inet-4.6.0), 3 with another compiler (gcc-13.3.0)``, from the
    differences of each FAIL: a list of :py:func:`get_environment_differences`, or None for a FAIL whose value has no
    recorded environment. Returns None if no FAIL has one: the line would tell nothing. A FAIL whose environment is
    the recorded one is counted too: then the model changed, not the environment.
    """
    known_differences = [differences for differences in failure_differences if differences is not None]
    if not known_differences:
        return None
    other_environment_differences = [differences for differences in known_differences if differences]
    kinds = dict() # kind -> (count, the recorded parts)
    for differences in other_environment_differences:
        for kind, recorded_part, _ in differences:
            count, recorded_parts = kinds.get(kind, (0, []))
            recorded_part = recorded_part or f"no {kind}"
            kinds[kind] = (count + 1, recorded_parts + ([recorded_part] if recorded_part not in recorded_parts else []))
    text = f"{len(other_environment_differences)} of {len(failure_differences)} FAILs were recorded in another environment"
    if kinds:
        text += ": " + ", ".join(f"{count} with another {kind} ({', '.join(recorded_parts[:3])}{', ...' if len(recorded_parts) > 3 else ''})"
                                 for kind, (count, recorded_parts) in kinds.items())
    unknown_count = len(failure_differences) - len(known_differences)
    if unknown_count:
        text += f"; {unknown_count} {'has' if unknown_count == 1 else 'have'} no recorded environment"
    return text
