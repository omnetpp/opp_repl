"""
The slow outlier runs of the test maps, and a comparison of the functions of new runs with a map. The plan of
the shorter outlier runs of INET (``plan/pending/test-run-outliers.md``, step 1) uses both.

:py:func:`get_test_map_outliers` reads the maps of some kinds of tests. An outlier run takes at least
*min_seconds* and at least *factor* times the median run of its kind. The time of a run is its ``elapsed`` time
in the map, in coverage mode. An entry is a config (an ini file and a config) or an opp test file, over all kinds
(see :py:func:`get_run_entry`). For each entry with an outlier run, the result also gives the functions that only
the runs of the entry ran, over all maps.

:py:func:`compare_test_map_runs` compares the records of new runs, for example with a shorter simulation time
limit or with fewer run numbers, with the runs of the same entries in the map of their kind. It gives the
functions that the old runs ran and the new runs do not, and of these, the functions that no other run of the map
runs. The build tables of the map convert the mangled names of a record, so the C++ code of the new runs must be
the code of the map commit; the result counts the names that the build tables do not have.
"""

import collections
import csv
import io
import json
import os
import statistics

from opp_repl.test.test_map.build import read_test_map_build_tables
from opp_repl.test.test_map.select import TestMap
from opp_repl.test.test_map.writer import TEST_MAP_BUILD_TABLES_FILE, TEST_MAP_TOP_LEVEL_FILES, _get_record_functions, read_test_map_records

def get_run_entry(run):
    """
    Returns the entry of a run of a map or of a record: the test file of an opp test, for example
    ``tests/protocol/arp/Arp.test``, else ``<ini file> [<config>]`` with the path of the ini file from the project
    root, for example ``examples/mrp/omnetpp.ini [LargeNetwork]``.
    """
    path = run["key"].split(":", 1)[1].split(":", 1)[0]
    if path.endswith(".test") or not run.get("config"):
        return path
    ini_path = os.path.normpath(os.path.join(run.get("working_directory") or ".", run.get("ini_file") or "omnetpp.ini"))
    return f"{ini_path} [{run['config']}]"

def _iter_map_functions(test_map):
    # (file, first line, last line, name, bits of the runs) of each function of the map that a run ran
    for folder, _, file_names in os.walk(test_map.folder):
        relative_folder = os.path.relpath(folder, test_map.folder)
        relative_folder = "" if relative_folder == "." else relative_folder
        for file_name in sorted(file_names):
            if not file_name.endswith(".json") or file_name == "index.json" or (not relative_folder and file_name in TEST_MAP_TOP_LEVEL_FILES):
                continue
            path = os.path.join(relative_folder, file_name[:-len(".json")])
            for function in (test_map.get(path) or {}).get("functions", []):
                bits = test_map.bits(function.get("runs"))
                if bits:
                    yield path, function["lines"][0], function["lines"][1], function["name"], bits

def _get_entry_masks(test_map, with_kind=False):
    # the bits of the runs of each entry of the map, with the kind in the key if *with_kind*
    masks = collections.defaultdict(int)
    for index, run_id in enumerate(test_map.run_ids):
        run = test_map.runs[run_id]
        masks[(run["kind"], get_run_entry(run)) if with_kind else get_run_entry(run)] |= 1 << index
    return masks

def _get_unique_functions(maps):
    # the functions that only the runs of one entry ran, over all maps: entry -> [(file, name)]
    owners = {}
    for test_map in maps:
        masks = _get_entry_masks(test_map)
        entry_of_index = [get_run_entry(test_map.runs[run_id]) for run_id in test_map.run_ids]
        for path, _, _, name, bits in _iter_map_functions(test_map):
            entry = entry_of_index[(bits & -bits).bit_length() - 1]
            owner = entry if bits & ~masks[entry] == 0 else None
            key = (path, name)
            if key in owners and owners[key] != owner:
                owner = None
            owners[key] = owner
    unique = collections.defaultdict(list)
    for key, owner in owners.items():
        if owner is not None:
            unique[owner].append(key)
    return unique

def _get_quantile(sorted_values, fraction):
    return sorted_values[min(len(sorted_values) - 1, int(fraction * len(sorted_values)))]

def get_test_map_outliers(map_folders, min_seconds=30, factor=10):
    """
    Returns the outliers of the maps in *map_folders*, as a dict:

    - ``kinds``: for each kind, the number of runs, their seconds, the median, p90, p99 and maximum of a run,
      and the number and the seconds of the outlier runs;
    - ``entries``: the entries with an outlier run, the entry with the most seconds first; each has its seconds and
      runs in all kinds, its outlier runs, its slowest outlier run, and the functions that only its runs ran;
    - ``seconds``: the seconds of all runs of all maps.

    A run without a time does not count.
    """
    maps = [TestMap(folder) for folder in map_folders]
    runs = [run for test_map in maps for run in test_map.runs.values() if run.get("elapsed") is not None]
    times = collections.defaultdict(list)
    for run in runs:
        times[run["kind"]].append(run["elapsed"])
    medians = {kind: statistics.median(values) for kind, values in times.items()}
    kinds = {}
    for kind, values in sorted(times.items()):
        values = sorted(values)
        outliers = [value for value in values if value >= min_seconds and value >= factor * medians[kind]]
        kinds[kind] = {"runs": len(values), "seconds": round(sum(values), 1), "median": medians[kind],
                       "p90": _get_quantile(values, 0.9), "p99": _get_quantile(values, 0.99), "max": values[-1],
                       "outlier_runs": len(outliers), "outlier_seconds": round(sum(outliers), 1)}
    entries = {}
    for run in runs:
        name = get_run_entry(run)
        entry = entries.setdefault(name, {"entry": name, "seconds": 0.0, "runs": collections.Counter(), "outlier_runs": 0, "slowest": None})
        entry["seconds"] += run["elapsed"]
        entry["runs"][run["kind"]] += 1
        if run["elapsed"] >= min_seconds and run["elapsed"] >= factor * medians[run["kind"]]:
            entry["outlier_runs"] += 1
            if entry["slowest"] is None or run["elapsed"] > entry["slowest"]["elapsed"]:
                entry["slowest"] = run
    unique = _get_unique_functions(maps)
    result = []
    for entry in sorted((e for e in entries.values() if e["outlier_runs"]), key=lambda e: (-e["seconds"], e["entry"])):
        slowest = entry["slowest"]
        end = slowest.get("end") or {}
        events = end.get("event")
        names = sorted(unique.get(entry["entry"], []))
        result.append({"entry": entry["entry"], "seconds": round(entry["seconds"], 1), "runs": dict(sorted(entry["runs"].items())),
                       "outlier_runs": entry["outlier_runs"],
                       "slowest": {"kind": slowest["kind"], "key": slowest["key"], "seconds": slowest["elapsed"],
                                   "factor": round(slowest["elapsed"] / medians[slowest["kind"]], 1), "sim_time_limit": slowest.get("sim_time_limit"),
                                   "events": events, "events_per_second": round(events / slowest["elapsed"]) if events and slowest["elapsed"] else None,
                                   "end": (end.get("text") or "").split(" -- ")[0]},
                       "unique_functions": len(names), "unique_examples": [name for _, name in names[:3]]})
    return {"kinds": kinds, "entries": result, "seconds": round(sum(run["elapsed"] for run in runs), 1)}

def format_test_map_outliers(outliers, output_format="markdown", top=None):
    """Returns *outliers* (see :py:func:`get_test_map_outliers`) as ``markdown``, ``csv`` or ``json`` text, with the first *top* entries."""
    entries = outliers["entries"][:top] if top else outliers["entries"]
    if output_format == "json":
        return json.dumps(dict(outliers, entries=entries), indent=1) + "\n"
    if output_format == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["entry", "minutes", "runs", "outlier_runs", "slowest_kind", "slowest_seconds", "factor", "sim_time_limit",
                         "events", "events_per_second", "end", "unique_functions", "unique_examples"])
        for e in entries:
            s = e["slowest"]
            writer.writerow([e["entry"], round(e["seconds"] / 60, 1), " ".join(f"{k}:{n}" for k, n in e["runs"].items()), e["outlier_runs"],
                             s["kind"], round(s["seconds"]), s["factor"], s["sim_time_limit"] or "", s["events"] or "", s["events_per_second"] or "",
                             s["end"], e["unique_functions"], "; ".join(e["unique_examples"])])
        return output.getvalue()
    lines = ["| Kind | Runs | Total min | Median s | p90 s | p99 s | Max s | Outlier runs | Their share |", "|---|---|---|---|---|---|---|---|---|"]
    for kind, k in outliers["kinds"].items():
        share = k["outlier_seconds"] / k["seconds"] * 100 if k["seconds"] else 0
        lines.append(f"| {kind} | {k['runs']} | {k['seconds'] / 60:.1f} | {k['median']:.2f} | {k['p90']:.1f} | {k['p99']:.1f} | {k['max']:.1f} | "
                     f"{k['outlier_runs']} | {share:.1f} % |")
    entry_seconds = sum(e["seconds"] for e in outliers["entries"])
    lines += ["", f"{len(outliers['entries'])} entries have outlier runs: {entry_seconds / 60:.0f} of the {outliers['seconds'] / 60:.0f} min of all runs.", "",
              "| # | Entry | Min | Runs by kind | Slowest run | Limit | Events (k/s) | Unique functions |", "|---|---|---|---|---|---|---|---|"]
    for index, e in enumerate(entries, 1):
        s = e["slowest"]
        events = f"{s['events']:,} ({s['events_per_second'] / 1000:.1f})" if s["events"] and s["events_per_second"] is not None else "-"
        lines.append(f"| {index} | `{e['entry']}` | {e['seconds'] / 60:.1f} | {', '.join(f'{k}:{n}' for k, n in e['runs'].items())} | "
                     f"{s['seconds']:.0f} s ({s['factor']:.0f}×), {s['kind']} | {s['sim_time_limit'] or '-'} | {events} | {e['unique_functions']} |")
    return "\n".join(lines) + "\n"

def compare_test_map_runs(map_folder, records_folders):
    """
    Compares the records of new runs in *records_folders* with the runs of the same entries (see
    :py:func:`get_run_entry`) and kinds in the map of *map_folder*. Returns a list with a dict for each entry and
    kind of the records: ``old_runs`` and ``new_runs``, ``old_seconds`` and ``new_seconds``, ``old_functions`` and
    ``new_functions`` (the numbers of functions), ``lost`` (the functions that the old runs ran and the new runs do
    not), ``uncovered`` (the part of ``lost`` that no other run of the map runs), ``gained`` (the number of
    functions that only the new runs ran) and ``unknown`` (the number of names of the records that the build tables
    of the map do not have: the C++ code differs from the map commit). A function is ``<file>:<first line>
    <name>``.
    """
    test_map = TestMap(map_folder)
    build_tables = read_test_map_build_tables(os.path.join(map_folder, TEST_MAP_BUILD_TABLES_FILE))
    function_keys = {name: (file_name, first_line, last_line) for name, file_name, first_line, last_line in build_tables["functions"]}
    function_bits, function_names = {}, {}
    for path, first_line, last_line, name, bits in _iter_map_functions(test_map):
        function_bits[(path, first_line, last_line)] = bits
        function_names[(path, first_line, last_line)] = name
    masks = _get_entry_masks(test_map, with_kind=True)
    groups = collections.defaultdict(list)
    for record in read_test_map_records(records_folders):
        groups[(record["kind"], get_run_entry(record))].append(record)
    def describe(key):
        return f"{key[0]}:{key[1]} {function_names.get(key, '')}".rstrip()
    results = []
    for (kind, entry), records in sorted(groups.items()):
        mask = masks.get((kind, entry), 0)
        old = {key for key, bits in function_bits.items() if bits & mask}
        new, unknown = set(), set()
        for record in records:
            for name in _get_record_functions(record):
                key = function_keys.get(name)
                if key is None:
                    unknown.add(name)
                else:
                    new.add(key)
        lost = old - new
        old_runs = [test_map.runs[run_id] for index, run_id in enumerate(test_map.run_ids) if mask >> index & 1]
        results.append({"kind": kind, "entry": entry, "old_runs": len(old_runs), "new_runs": len(records),
                        "old_seconds": round(sum(run.get("elapsed") or 0 for run in old_runs), 1),
                        "new_seconds": round(sum(record.get("elapsed_wall_time") or 0 for record in records), 1),
                        "old_functions": len(old), "new_functions": len(new), "gained": len(new - old),
                        "lost": sorted(describe(key) for key in lost),
                        "uncovered": sorted(describe(key) for key in lost if function_bits[key] & ~mask == 0),
                        "unknown": len(unknown)})
    return results

def format_test_map_run_comparison(results):
    """Returns the comparison of :py:func:`compare_test_map_runs` as text, with each function that no other run runs."""
    lines = []
    for r in results:
        lines.append(f"{r['kind']} {r['entry']}: {r['old_runs']} -> {r['new_runs']} runs, {r['old_seconds']} -> {r['new_seconds']} s, "
                     f"{r['old_functions']} -> {r['new_functions']} functions, {len(r['lost'])} lost, {len(r['uncovered'])} that no other run runs, "
                     f"{r['gained']} gained" + (f", {r['unknown']} names that the map does not have" if r["unknown"] else ""))
        lines += [f"  no other run: {name}" for name in r["uncovered"]]
    return "\n".join(lines) + "\n"
