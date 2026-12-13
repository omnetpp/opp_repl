"""
This module provides functionality for fingerprint testing of multiple simulations.

The main function is :py:func:`run_fingerprint_tests`. It allows running multiple fingerprint tests matching the provided
filter criteria. Fingerprint tests check for regressions in the simulation execution trajectory.
"""

import hashlib
import json
import logging
import re

from opp_repl.simulation.task import *

from opp_repl.common.ide import *
from opp_repl.simulation.project import *
from opp_repl.simulation.features import get_disabled_feature_by_config_folder, get_disabled_feature_of_working_directory
from opp_repl.test.fingerprint.environment import get_fingerprint_environment, get_environment_differences, describe_environment_differences, describe_failure_environments
from opp_repl.test.fingerprint.store import *
from opp_repl.test.simulation import *

_logger = logging.getLogger(__name__)
all_fingerprint_ingredients = ["tplx", "~tNl", "~tND", "tyf"]
all_fingerprint_ingredients_append_args = {
    "~tNl": {},
    "~tND": {"--**.checksumMode=\"computed\"",
             "--**.crcMode=\"computed\"",
             "--**.fcsMode=\"computed\""},
    # the values of INET's former fingerprinttest, which recorded INET's tyf fingerprints
    "tyf" : {"--cmdenv-fake-gui=true",
             "--cmdenv-fake-gui-before-event-probability=0.001",
             "--cmdenv-fake-gui-after-event-probability=0.001",
             "--cmdenv-fake-gui-on-hold-probability=0.001",
             "--cmdenv-fake-gui-on-hold-numsteps=3",
             "--cmdenv-fake-gui-on-simtime-probability=0.001",
             "--cmdenv-fake-gui-on-simtime-numsteps=3",
             "--**.fadeOutMode=\"animationTime\"",
             "--**.signalAnimationSpeedChangeTimeMode=\"animationTime\""}}

# Unless a run checks results (see get_result_files_append_args()), the result files are off, so no result reaches
# the fingerprint: Envir gives a result to the fingerprint calculator only when it records the result. The statistics
# only use CPU time, for example about half of the time of a release run of examples/mrp LargeNetworkWithTraffic.
no_statistics_append_args = ["--**.statistic-recording=false"]

def checks_scalar_results(ingredients):
    """
    Tells if fingerprint ingredients check scalar results: OMNeT++'s letters ``s`` (scalars) and ``z`` (statistics,
    which OMNeT++ records as scalars).
    """
    return "s" in ingredients or "z" in ingredients

def checks_vector_results(ingredients):
    """Tells if fingerprint ingredients check vector results: OMNeT++'s letter ``v``."""
    return "v" in ingredients

def get_fingerprint_result_folder(simulation_task, sim_time_limit):
    """
    Returns the folder of the result files of a fingerprint run that checks results: ``results/<store file>/<run>``
    next to the file of the store that holds the run (the first file for a run that it does not hold), as Simu5G's
    fingerprint runner has it. ``<run>`` is made of the working directory, the ini file, the config, the run and the
    limit, each character that is not a letter, a digit or ``_`` replaced, as the runner does.
    """
    simulation_config = simulation_task.simulation_config
    correct_fingerprint_store = get_correct_fingerprint_store(simulation_config.simulation_project)
    entries = correct_fingerprint_store.filter_entries(ingredients=None, working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file,
                                                       config=simulation_config.config, run_number=simulation_task.run_number)
    store_file_path = correct_fingerprint_store.get_entry_file(entries[0]).path if entries else correct_fingerprint_store.file_names[0]
    # the limit is part of the name: two limits of a run are two simulations, which may run at the same time
    run_name = f"{simulation_config.working_directory} -f {simulation_config.ini_file} -c {simulation_config.config} -r {simulation_task.run_number} --sim-time-limit={sim_time_limit}"
    run_name = re.sub(r"[\W]+", "_", run_name.replace("/", "_"))
    return os.path.join(os.path.dirname(store_file_path), "results", os.path.basename(store_file_path), run_name)

def get_result_files_append_args(simulation_task, ingredients_list, sim_time_limit):
    """
    Returns the opp_run arguments of the result files of a fingerprint run. A run that checks no result, that is,
    whose ingredients have none of OMNeT++'s letters ``s`` (scalars), ``z`` (statistics) and ``v`` (vectors), records
    no result file (:py:data:`no_result_files_append_args`). Otherwise ``s`` or ``z`` turns the scalar file on and
    ``v`` the vector file, with the main switches ``record-scalar-results`` and ``record-vector-results``, so that the
    results reach the fingerprint. The files go into the folder of the run (:py:func:`get_fingerprint_result_folder`)
    and stay there after the run, as with Simu5G's fingerprint runner.
    """
    scalars = any(checks_scalar_results(ingredients) for ingredients in ingredients_list)
    vectors = any(checks_vector_results(ingredients) for ingredients in ingredients_list)
    if not scalars and not vectors:
        return no_result_files_append_args
    return [f"--record-scalar-results={str(scalars).lower()}", f"--record-vector-results={str(vectors).lower()}", "--record-eventlog=false",
            "--result-dir=" + get_fingerprint_result_folder(simulation_task, sim_time_limit)]

def get_ingredients_append_args(ingredients):
    global all_fingerprint_ingredients_append_args
    # Single =-joined token (not two list items): these ingredient args are
    # deduplicated through a set() by the caller, which would otherwise split the
    # option from its value and reorder them, leaving "inet::FingerprintCalculator"
    # as a bare positional that opp_run treats as an ini file ("Cannot open ini
    # file"). Matches OMNeT++'s own opp_fingerprinttest and the =-joined form of
    # every other entry in all_fingerprint_ingredients_append_args.
    append_args = ["--fingerprintcalculator-class=inet::FingerprintCalculator"] if "~" in ingredients else []
    # an ingredient without extra arguments (for example ~tNlb) still needs the calculator
    return append_args + list(all_fingerprint_ingredients_append_args.get(ingredients, []))

class FingerprintTestTaskResult(SimulationTestTaskResult):
    def __init__(self, expected_fingerprint=None, calculated_fingerprint=None, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.expected_fingerprint = expected_fingerprint
        self.calculated_fingerprint = calculated_fingerprint
        # a run without a calculated fingerprint (an ERROR, SKIP or CANCEL result) has no mismatch
        self.fingerprint_mismatch = calculated_fingerprint is not None and expected_fingerprint != calculated_fingerprint

    def __repr__(self):
        return "Fingerprint test result: " + self.get_description()

    def get_description(self, **kwargs):
        return super().get_description(**kwargs) + (" calculated " + str(self.calculated_fingerprint) + " (correct " + str(self.expected_fingerprint) + ")" if self.fingerprint_mismatch else "")

    def print_result(self, test_result_filter=None, exclude_test_result_filter="SKIP", complete_error_message=True, output_stream=sys.stdout, **kwargs):
        if matches_filter(self.result, test_result_filter, exclude_test_result_filter, True):
            print(self.get_description(complete_error_message=complete_error_message), file=output_stream)

    def run_baseline_fingerprint_test(self, baseline_simulation_project=None, **kwargs):
        simulation_task = self.simulation_result.simulation_task
        simulation_config = self.simulation_result.simulation_task.simulation_config
        multiple_test_tasks = get_fingerprint_test_tasks(simulation_project=baseline_simulation_project, ingredients_list=[self.task.ingredients], full_match=True,
                                                         working_directory_filter=simulation_config.working_directory, ini_file_filter=simulation_config.ini_file, config_filter=simulation_config.config, run_number=simulation_task.run_number,
                                                         **kwargs)
        assert(len(multiple_test_tasks.tasks) == 1)
        multiple_test_results = multiple_test_tasks.run(**kwargs)
        return multiple_test_results.results[0]

class MultipleFingerprintTestTaskResults(MultipleTestTaskResults):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs

class FingerprintTestTask(SimulationTestTask):
    def get_test_map_key(self):
        """Returns the key of the test in the test map (see :py:mod:`opp_repl.test.test_map`)."""
        # lazy: the test map imports the coverage module, which imports the simulation modules
        from opp_repl.test.test_map.select import get_test_key
        return get_test_key("fingerprint", self)

    def __init__(self, sim_time_limit=None, ingredients="tplx", fingerprint=None, test_result=None, run_append_args=[], tags=[], recorded_with=None, fingerprint_environment=None, name="fingerprint test", action="Checking fingerprint", task_result_class=FingerprintTestTaskResult, **kwargs):
        super().__init__(name=name, action=action, task_result_class=task_result_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.sim_time_limit = sim_time_limit
        self.ingredients = ingredients
        self.fingerprint = fingerprint
        self.test_result = test_result
        # the extra opp_run arguments of the run, and its tags, from its entry of the store
        self.run_append_args = list(run_append_args)
        self.tags = list(tags)
        # the environment in which the value was recorded, from its entry, and the environment of this run: they
        # explain a FAIL, and never change the verdict
        self.recorded_with = recorded_with
        self.fingerprint_environment = fingerprint_environment

    def get_recorded_environment_differences(self):
        """
        Returns the parts in which the environment of this run differs from the one in which the value was recorded
        (see :py:func:`get_environment_differences`), or None if either is not known.
        """
        if self.recorded_with is None or self.fingerprint_environment is None:
            return None
        return get_environment_differences(self.recorded_with, self.fingerprint_environment)

    def __repr__(self):
        return repr(self)

    def get_hash(self, **kwargs):
        hasher = hashlib.sha256()
        digest = super().get_hash(**kwargs)
        if digest:
            hasher.update(digest)
        else:
            return None
        hasher.update(self.ingredients.encode("utf-8"))
        if self.run_append_args:
            # the arguments change the simulation; a run without them keeps its hash
            hasher.update(json.dumps(self.run_append_args).encode("utf-8"))
        return hasher.digest()

    def run(self, test_result_filter=None, exclude_test_result_filter="SKIP", append_args=[], output_stream=sys.stdout, **kwargs):
        if self.fingerprint and self.sim_time_limit is None:
            # a stored fingerprint without its limit cannot be reproduced: report the
            # store defect instead of running an unbounded simulation or dropping it
            if matches_filter("ERROR", test_result_filter, exclude_test_result_filter, True):
                print("Running " + self.simulation_task.get_parameters_string(**kwargs), end=" ", file=output_stream)
            return FingerprintTestTaskResult(task=self, result="ERROR", expected_result="PASS", reason="No sim-time-limit in the fingerprint store")
        elif self.fingerprint and matches_filter(self.test_result, test_result_filter, exclude_test_result_filter, True):
            simulation_project = self.simulation_task.simulation_config.simulation_project
            return super().run(append_args=self.get_append_args(simulation_project, str(self.fingerprint)) + get_ingredients_append_args(self.ingredients) + self.run_append_args + append_args, output_stream=output_stream, **kwargs)
        else:
            if matches_filter("SKIP", test_result_filter, exclude_test_result_filter, True):
                print("Running " + self.simulation_task.get_parameters_string(**kwargs), end=" ", file=output_stream)
            return FingerprintTestTaskResult(task=self, result="SKIP", expected_result=self.test_result, reason="Correct fingerprint not found")

    def run_protected(self, **kwargs):
        # The base class gives a simulation that did not end with DONE the expected result of the simulation. The run of
        # a group of ingredients checks each of its tasks with check_simulation_task_result, whose expected result is the
        # result of the store, for example ERROR for a run that stops in its initialization; a group of one ingredient,
        # for example after a selection, runs its task here, so the task checks such a run in the same way.
        result = super().run_protected(**kwargs)
        simulation_task_result = getattr(result, "simulation_task_result", None)
        if simulation_task_result is not None and simulation_task_result.result != "DONE":
            return self.check_simulation_task_result(simulation_task_result, **kwargs)
        return result

    def check_simulation_task_result(self, simulation_task_result, **kwargs):
        expected_fingerprint = self.fingerprint
        expected_result = self.test_result
        error_message = None
        if simulation_task_result.result == "CANCEL":
            result = "CANCEL"
            reason = "Cancel by user"
            calculated_fingerprint = None
        elif simulation_task_result.result == "SKIP":
            # a dry run or an up-to-date simulation has no output to check
            result = "SKIP"
            expected_result = simulation_task_result.expected_result
            reason = simulation_task_result.reason
            calculated_fingerprint = None
        elif get_time_limit_error_reason(simulation_task_result):
            result = "ERROR"
            reason = get_time_limit_error_reason(simulation_task_result)
            error_message = "the run stopped before its sim-time-limit " + str(self.sim_time_limit)
            calculated_fingerprint = None
        elif simulation_task_result.subprocess_result is None:
            # the simulation did not run, for example because an exception stopped it before it started: it has no
            # output to check, and its result tells why
            result = "ERROR"
            reason = simulation_task_result.reason
            error_message = simulation_task_result.error_message
            calculated_fingerprint = None
        else:
            calculated_fingerprint = get_calculated_fingerprint(simulation_task_result, self.fingerprint.ingredients)
            if calculated_fingerprint is None:
                result = "ERROR"
                reason = "Calculated fingerprint not found"
            elif expected_fingerprint != calculated_fingerprint:
                result = "FAIL"
                reason = "Fingerprint mismatch"
                differences = self.get_recorded_environment_differences()
                if differences:
                    reason += f" ({describe_environment_differences(differences)})"
            else:
                result = "PASS"
                reason = None
        return FingerprintTestTaskResult(task=self, simulation_task_result=simulation_task_result, expected_fingerprint=expected_fingerprint, calculated_fingerprint=calculated_fingerprint, result=result, expected_result=expected_result, reason=reason, error_message=error_message)

    def get_append_args(self, simulation_project, fingerprint_arg):
        # the fingerprint argument names the ingredients of the run: of this task, or of each task of a group
        ingredients_list = [fingerprint.split("/", 1)[1] for fingerprint in fingerprint_arg.split(",")]
        result_files_append_args = no_result_files_append_args if self is None else get_result_files_append_args(self.simulation_task, ingredients_list, self.sim_time_limit)
        return ["--fingerprint", fingerprint_arg, *result_files_append_args, *no_statistics_append_args]

class FingerprintTestGroupTask(MultipleTestTasks):
    def __init__(self, sim_time_limit=None, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        for fingerprint_test_task in self.tasks:
            assert fingerprint_test_task.sim_time_limit == sim_time_limit
        self.sim_time_limit = sim_time_limit

    def __repr__(self):
        return repr(self)

    def count_progress_steps(self):
        # When a group has a single task, or no sim_time_limit, run() runs each
        # task by itself and does not fire its own ▶/◉ events, so don't count an
        # extra step.
        if len(self.tasks) == 1 or self.sim_time_limit is None:
            return sum(t.count_progress_steps() for t in self.tasks)
        # A multi-ingredient group runs ONE simulation for all checked
        # (fingerprint-present) ingredients — not one per ingredient — plus one
        # run per skipped (fingerprint-None) task. Summing every ingredient task
        # (super()) inflated the progress denominator ~Nx.
        skipped = [t for t in self.tasks if t.fingerprint is None]
        checked = [t for t in self.tasks if t.fingerprint]
        return sum(t.count_progress_steps() for t in skipped) + (checked[0].count_progress_steps() if checked else 0)

    def run(self, output_stream=sys.stdout, sim_time_limit=None, append_args=[], **kwargs):
        if len(self.tasks) == 1:
            return self.tasks[0].run(output_stream=output_stream, append_args=append_args, **kwargs)
        elif self.sim_time_limit is None:
            # each task reports the absent limit itself, see FingerprintTestTask.run
            return MultipleTestTaskResults(self, [task.run(output_stream=output_stream, append_args=append_args, **kwargs) for task in self.tasks])
        else:
            fingerprint_test_results = []
            skipped_fingerprint_test_tasks = list(filter(lambda fingerprint_test_task: fingerprint_test_task.fingerprint is None, self.tasks))
            for skipped_fingerprint_test_task in skipped_fingerprint_test_tasks:
                fingerprint_test_results.append(skipped_fingerprint_test_task.run(**kwargs))
            checked_fingerprint_test_tasks = list(filter(lambda fingerprint_test_task: fingerprint_test_task.fingerprint, self.tasks))
            if checked_fingerprint_test_tasks:
                simulation_task = checked_fingerprint_test_tasks[0].simulation_task
                simulation_project = simulation_task.simulation_config.simulation_project
                fingerprint_arg = ",".join(map(lambda e: str(e.fingerprint), checked_fingerprint_test_tasks))
                fingerprint_append_args = checked_fingerprint_test_tasks[0].get_append_args(simulation_project, fingerprint_arg)
                ingredients_append_args = set()
                for checked_fingerprint_test_task in checked_fingerprint_test_tasks:
                    ingredients_append_args = ingredients_append_args.union(get_ingredients_append_args(checked_fingerprint_test_task.ingredients))
                # the ingredients of a run and limit have the same arguments in the store, which checks it
                run_append_args = checked_fingerprint_test_tasks[0].run_append_args
                simulation_result = simulation_task.run(print_end=" ", sim_time_limit=sim_time_limit or self.sim_time_limit, output_stream=output_stream, append_args=fingerprint_append_args + list(ingredients_append_args) + run_append_args + append_args, **kwargs)
                fingerprint_test_group_results = check_fingerprint_test_group(simulation_result, self, **kwargs)
                fingerprint_test_results += fingerprint_test_group_results.results
            return MultipleTestTaskResults(self, fingerprint_test_results)

class MultipleFingerprintTestTasks(MultipleSimulationTestTasks):
    def __init__(self, multiple_simulation_tasks=None, name="fingerprint test", **kwargs):
        super().__init__(name=name, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_simulation_tasks = multiple_simulation_tasks

class FingerprintTrajectoryTestTask(TestTask):
    def __init__(self, simulation_task, sim_time_limit, ingredients, **kwargs):
        super().__init__(simulation_task, **kwargs)
        self.sim_time_limit = sim_time_limit
        self.ingredients = ingredients
        # TODO

class FingerprintTrajectoryTestTaskResult(TestTaskResult):
    def __init__(self):
        # TODO
        pass

def find_calculated_fingerprint(output, ingredients):
    """
    Returns the fingerprint with the given ingredients that Cmdenv reports in its output at the end of a run, after
    finish() ("Fingerprint successfully verified: ..." or "Fingerprint mismatch! calculated: ..."), or None.
    """
    # the whole ingredient string: ~tNl must not match the value of ~tNlb in the same run
    ingredients_pattern = re.escape(ingredients) + r"(?![\w~])"
    match = (re.search(r"Fingerprint successfully verified:.*? ([0-9a-f]{4}-[0-9a-f]{4})/" + ingredients_pattern, output)
             or re.search(r"Fingerprint mismatch! calculated:.*? ([0-9a-f]{4}-[0-9a-f]{4})/" + ingredients_pattern + ".*expected", output))
    return Fingerprint(match.group(1), ingredients) if match else None

def get_calculated_fingerprint(simulation_result, ingredients):
    return (find_calculated_fingerprint(simulation_result.subprocess_result.stdout, ingredients)
            or find_calculated_fingerprint(simulation_result.subprocess_result.stderr, ingredients))

def get_time_limit_error_reason(simulation_result):
    """
    Returns the reason of an ERROR result if a CPU time or real time limit stopped the simulation, else None. The
    speed of the machine decides where such a limit stops the run, so its fingerprint is not the fingerprint of the
    sim_time_limit of the store: a test does not compare it and an update does not store it.
    """
    if simulation_result.time_limit_reached in ["CPU time limit reached", "Realtime limit reached"]:
        return simulation_result.time_limit_reached + " at t=" + simulation_result.last_simulation_time
    return None

def check_fingerprint_test_group(simulation_result, fingerprint_test_group, **kwargs):
    fingerprint_test_results = []
    for fingerprint_test_task in fingerprint_test_group.tasks:
        if fingerprint_test_task.fingerprint:
            fingerprint_test_result = fingerprint_test_task.check_simulation_task_result(simulation_result, **kwargs)
            fingerprint_test_results.append(fingerprint_test_result)
    return MultipleTestTaskResults(fingerprint_test_group, fingerprint_test_results)

def select_fingerprint_by_sim_time_limit(fingerprint_entries, largest):
    # an entry without a limit is selected only if no entry has one; it reports ERROR
    fingerprint_entries = [e for e in fingerprint_entries if e["sim_time_limit"] is not None] or fingerprint_entries
    sim_time_limits = list(map(lambda fingerprint_entry: fingerprint_entry["sim_time_limit"], fingerprint_entries))
    sim_time_limits.sort(reverse=largest, key=lambda sim_time_limit: convert_to_seconds(sim_time_limit) if sim_time_limit is not None else 0)
    smallest_sim_time_limit = sim_time_limits[0]
    sorted_fingerprint_entries = list(filter(lambda fingerprint_entry: fingerprint_entry["sim_time_limit"] == smallest_sim_time_limit, fingerprint_entries))
    # a store without timestamps holds one entry of a limit, and the newest entry wins in a store with them
    sorted_fingerprint_entries.sort(reverse=True, key=lambda fingerprint_entry: fingerprint_entry.get("timestamp", 0))
    return sorted_fingerprint_entries[0]

def select_fingerprint_with_smallest_sim_time_limit(fingerprint_entries):
    return select_fingerprint_by_sim_time_limit(fingerprint_entries, False)

def select_fingerprint_with_largest_sim_time_limit(fingerprint_entries):
    return select_fingerprint_by_sim_time_limit(fingerprint_entries, True)

select_fingerprint_aliases = {
    "shortest": select_fingerprint_with_smallest_sim_time_limit,
    "longest": select_fingerprint_with_largest_sim_time_limit,
}

def get_fingerprint_test_task(simulation_task, ingredients="tplx", sim_time_limit=None, select_fingerprint=None, baseline_simulation_project=None, fingerprint_environment=None, **kwargs):
    if isinstance(select_fingerprint, str):
        if select_fingerprint not in select_fingerprint_aliases:
            raise ValueError(f"unknown select_fingerprint alias {select_fingerprint!r}; expected one of {sorted(select_fingerprint_aliases)}")
        select_fingerprint = select_fingerprint_aliases[select_fingerprint]
    simulation_config = simulation_task.simulation_config
    baseline_project = baseline_simulation_project or simulation_config.simulation_project
    correct_fingerprint_store = get_correct_fingerprint_store(baseline_project)
    # When the caller provides a selector, search across all stored sim_time_limits
    # and let the selector pick one. Otherwise filter by the explicit sim_time_limit
    # (defaulting to the one from the simulation task / INI).
    if select_fingerprint is None:
        if sim_time_limit is None:
            sim_time_limit = simulation_task.sim_time_limit
        filter_sim_time_limit = sim_time_limit
        effective_select = select_fingerprint_with_smallest_sim_time_limit
    else:
        filter_sim_time_limit = None
        effective_select = select_fingerprint
    entry_filter = dict(ingredients=ingredients, working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=simulation_task.run_number)
    stored_fingerprint_entries = correct_fingerprint_store.filter_entries(sim_time_limit=filter_sim_time_limit, **entry_filter)
    if not stored_fingerprint_entries:
        # an entry without a limit matches no limit filter, but it must not vanish
        stored_fingerprint_entries = [e for e in correct_fingerprint_store.filter_entries(sim_time_limit=None, **entry_filter) if e["sim_time_limit"] is None]
    selected_fingerprint_entry = effective_select(stored_fingerprint_entries) if stored_fingerprint_entries else None
    if selected_fingerprint_entry:
        sim_time_limit = selected_fingerprint_entry["sim_time_limit"]
        fingerprint = selected_fingerprint_entry["fingerprint"]
        test_result = selected_fingerprint_entry["test_result"]
        if sim_time_limit is not None:
            simulation_task.sim_time_limit = sim_time_limit
        return FingerprintTestTask(simulation_task=simulation_task, sim_time_limit=sim_time_limit, ingredients=ingredients, fingerprint=Fingerprint(fingerprint, ingredients), test_result=test_result,
                                   run_append_args=selected_fingerprint_entry.get("append_args", []), tags=selected_fingerprint_entry.get("tags", []),
                                   recorded_with=selected_fingerprint_entry.get(RECORDED_WITH_FIELD), fingerprint_environment=fingerprint_environment)
    else:
        if sim_time_limit is None:
            sim_time_limit = simulation_task.sim_time_limit
        simulation_task.sim_time_limit = sim_time_limit
        fingerprint_test_task = FingerprintTestTask(simulation_task=simulation_task, sim_time_limit=sim_time_limit, ingredients=ingredients, test_result=None)
    return fingerprint_test_task

def collect_fingerprint_test_groups(simulation_task, ingredients_list=None, sim_time_limit=None, stored_only=False, **kwargs):
    if ingredients_list is None:
        # No explicit list → consider every known ingredient.
        ingredients_list = all_fingerprint_ingredients
    fingerprint_test_tasks = []
    for ingredients in ingredients_list:
        fingerprint_test_task = get_fingerprint_test_task(simulation_task, ingredients=ingredients, sim_time_limit=sim_time_limit, **kwargs)
        # An unstored task without a limit cannot run bounded, so it is dropped. A
        # stored task without a limit stays, and reports ERROR when it runs.
        if fingerprint_test_task and (fingerprint_test_task.fingerprint or fingerprint_test_task.sim_time_limit):
            # get_fingerprint_test_task returns a fingerprint=None (SKIP) task when
            # this (config, run, ingredient) has no stored fingerprint. Under
            # stored_only, drop those so we run exactly the stored fingerprints
            # instead of emitting a SKIP row for every unstored ingredient.
            if stored_only and not fingerprint_test_task.fingerprint:
                continue
            fingerprint_test_tasks.append(fingerprint_test_task)
    def get_sim_time_limit(element):
        return element.sim_time_limit
    def get_fingerprint_test_group_task(fingerprint_test_tasks):
        return FingerprintTestGroupTask(sim_time_limit=fingerprint_test_tasks[0].sim_time_limit, tasks=list(fingerprint_test_tasks))
    sorted_fingerprint_test_tasks = sorted(fingerprint_test_tasks, key=lambda element: (element.sim_time_limit is not None, element.sim_time_limit or ""))
    grouped_fingerprint_test_tasks = [list(it) for k, it in itertools.groupby(sorted_fingerprint_test_tasks, get_sim_time_limit)]
    return list(map(get_fingerprint_test_group_task, grouped_fingerprint_test_tasks))

def copy_simulation_task(simulation_task, **kwargs):
    return SimulationTask(**{**dict(simulation_config=simulation_task.simulation_config, run_number=simulation_task.run_number,
                                    mode=simulation_task.mode, build=simulation_task.build, debug=simulation_task.debug,
                                    sim_time_limit=simulation_task.sim_time_limit, cpu_time_limit=simulation_task.cpu_time_limit,
                                    user_interface=simulation_task.user_interface), **kwargs})

def get_stored_simulation_tasks(correct_fingerprint_store, simulation_project=None, simulation_configs=None, mode=None, debug=None, run_number=None, run_number_filter=None, exclude_run_number_filter=None,
                                sim_time_limit=None, cpu_time_limit=None, expected_num_tasks=None, concurrent=True, simulation_task_class=SimulationTask, multiple_simulation_tasks_class=MultipleSimulationTasks, **kwargs):
    """
    Returns the simulation tasks of the runs that the fingerprint store holds: one task for each
    ``(working_directory, ini_file, config, run_number)`` of its entries, iteration-variable run filters too, in the
    order of these keys. The simulation configs of the project are not collected: the store names the runs, so a run
    of the store is never left out because the collection does not find its config. A run whose config is gone, or
    whose ini file cannot be read, reports ERROR when it runs.

    A simulation config made from a key only names the run: it is not abstract, not an emulation, has no
    ``sim_time_limit`` (the store gives the limit of each test and update) and its user interface is ``Cmdenv``. A run
    whose working directory is in the folder of a disabled feature gets the feature in ``disabled_feature``, and
    its simulation is SKIPped, as expected.

    Parameters:
        correct_fingerprint_store (:py:class:`FingerprintStore`):
            The store whose runs are returned.

        simulation_configs (List of :py:class:`SimulationConfig <opp_repl.simulation.config.SimulationConfig>` or None):
            If given, only the stored runs of these configs.

        run_number (int, string or None):
            Only the stored runs with this run number or iteration-variable run filter.

        run_number_filter (string or None):
            Only the stored runs whose run number, or iteration-variable run filter, this regular expression matches
            completely.

        exclude_run_number_filter (string or None):
            Not the stored runs whose run number this regular expression matches completely.

        kwargs (dict):
            The filters of :py:meth:`SimulationConfig.matches_filter
            <opp_repl.simulation.config.SimulationConfig.matches_filter>` select the configs, and the other parameters
            are those of :py:func:`get_simulation_tasks <opp_repl.simulation.task.get_simulation_tasks>`.
    """
    if debug is None:
        debug = True if kwargs.get("break_at_event_number") or kwargs.get("break_at_matching_event") else False
    if mode is None:
        mode = "debug" if debug else "release"
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    selected_config_keys = None if simulation_configs is None else {simulation_config.get_key() for simulation_config in simulation_configs}
    disabled_feature_by_folder = get_disabled_feature_by_config_folder(simulation_project)
    stored_runs = {(entry["working_directory"], entry["ini_file"], entry["config"], entry["run_number"]) for entry in correct_fingerprint_store.get_entries()}
    # sorted, because the order of a set changes between processes, and a split of the task list must give the same
    # slices in each process; the integer runs of a config come before its iteration-variable run filters
    def get_sort_key(stored_run):
        working_directory, ini_file, config, stored_run_number = stored_run
        return (working_directory, ini_file, config, isinstance(stored_run_number, str), stored_run_number)
    simulation_config_by_key = {}
    simulation_tasks = []
    for working_directory, ini_file, config, stored_run_number in sorted(stored_runs, key=get_sort_key):
        key = (working_directory, ini_file, config)
        if selected_config_keys is not None and key not in selected_config_keys:
            continue
        if run_number is not None and stored_run_number != run_number:
            continue
        if not matches_filter(str(stored_run_number), run_number_filter, exclude_run_number_filter, True):
            continue
        if key not in simulation_config_by_key:
            simulation_config_by_key[key] = SimulationConfig(simulation_project, working_directory, ini_file=ini_file, config=config,
                                                             disabled_feature=get_disabled_feature_of_working_directory(working_directory, disabled_feature_by_folder))
        simulation_config = simulation_config_by_key[key]
        if simulation_config.matches_filter(**kwargs):
            # the task of get_simulation_tasks for this run, whose config has no sim_time_limit
            task_sim_time_limit = sim_time_limit(simulation_config, stored_run_number) if callable(sim_time_limit) else sim_time_limit
            simulation_tasks.append(simulation_task_class(simulation_config=simulation_config, run_number=stored_run_number, mode=mode, debug=debug,
                                                          sim_time_limit=task_sim_time_limit, cpu_time_limit=cpu_time_limit, **kwargs))
    if expected_num_tasks is not None and len(simulation_tasks) != expected_num_tasks:
        raise Exception("Number of found and expected simulation tasks mismatch")
    return multiple_simulation_tasks_class(tasks=simulation_tasks, simulation_project=simulation_project, mode=mode, concurrent=concurrent, **kwargs)

def get_fingerprint_test_group_tags(fingerprint_test_group):
    """Returns the tags of a group of fingerprint tests: the tags of the stored entries of its ingredients."""
    return list(dict.fromkeys(tag for fingerprint_test_task in fingerprint_test_group.tasks for tag in fingerprint_test_task.tags))

def matches_tag_filter(tags, tag_filter=None, exclude_tag_filter=None):
    """
    Returns True if the tags of a run match the tag filters: regular expressions that search the tags, separated by
    spaces. A run without tags matches no tag filter.
    """
    return matches_filter(" ".join(tags), tag_filter, exclude_tag_filter, False)

def get_fingerprint_test_tasks(stored_only=False, tag_filter=None, exclude_tag_filter=None, **kwargs):
    """
    Returns multiple fingerprint test tasks matching the provided filter criteria. The returned tasks can be run by
    calling the :py:meth:`run <opp_repl.common.task.MultipleTasks.run>` method.

    Parameters:
        tag_filter (string or None):
            Only the runs whose tags in the store match this regular expression, which searches the tags of a run
            separated by spaces, for example ``nofading``. A run without stored fingerprints has no tags.

        exclude_tag_filter (string or None):
            Not the runs whose tags match this regular expression.

        stored_only (bool):
            When True, test the runs that the store holds, and only them (see
            :py:func:`get_stored_simulation_tasks`): the simulation configs of the
            project are not collected, so a stored run whose config is gone, is
            abstract, is an emulation or belongs to a disabled feature still runs,
            and reports its result. When False, every run (``0..num_runs-1``) of
            every collected config is tested, and the runs without a stored value
            are SKIPped. Projects declare this in their ``.opp``
            ``test_parameters["fingerprint"]``.

        kwargs (dict):
            The filter criteria parameters are inherited from the :py:meth:`get_simulation_tasks <opp_repl.simulation.task.get_simulation_tasks>` method.

    Returns (:py:class:`MultipleFingerprintTestTasks`):
        an object that contains a list of :py:class:`FingerprintTestTask` objects matching the provided filter criteria.
        The result can be run (and re-run) without providing additional parameters.
    """
    kwargs.setdefault("mode", "debug")
    def get_tasks(**kwargs):
        kwargs["simulation_project"] = kwargs.get("simulation_project") or get_default_simulation_project()
        correct_fingerprint_store = get_correct_fingerprint_store(kwargs.get("baseline_simulation_project") or kwargs["simulation_project"])
        if stored_only:
            # the test runs the runs of the store: a file of the store that is not there would leave its runs out
            # without a word, for example after a wrong path in the .opp file (an update creates a missing file)
            missing_file_names = [file_name for file_name in correct_fingerprint_store.file_names if not os.path.exists(file_name)]
            if missing_file_names:
                raise FingerprintStoreError("Fingerprint store file not found: " + ", ".join(missing_file_names))
        # the runs of the store, or the runs of the configs that the collection finds
        multiple_simulation_tasks = get_stored_simulation_tasks(correct_fingerprint_store, **kwargs) if stored_only else get_simulation_tasks(**kwargs)
        simulation_tasks = multiple_simulation_tasks.tasks
        # the environment of this run explains a FAIL whose value was recorded in another one: computed once, and only
        # for a store that holds the environments of its values
        if kwargs.get("fingerprint_environment") is None and any(RECORDED_WITH_FIELD in entry for entry in correct_fingerprint_store.get_entries()):
            kwargs["fingerprint_environment"] = get_fingerprint_environment(multiple_simulation_tasks.simulation_project, kwargs["mode"])
        fingerprint_test_groups = []
        for simulation_task in simulation_tasks:
            fingerprint_test_groups += [fingerprint_test_group for fingerprint_test_group in collect_fingerprint_test_groups(simulation_task, stored_only=stored_only, **dict(kwargs, pass_keyboard_interrupt=True))
                                        if matches_tag_filter(get_fingerprint_test_group_tags(fingerprint_test_group), tag_filter, exclude_tag_filter)]
        return MultipleFingerprintTestTasks(multiple_simulation_tasks=multiple_simulation_tasks, tasks=fingerprint_test_groups, **dict(kwargs, simulation_project=multiple_simulation_tasks.simulation_project))
    return get_tasks(**kwargs)
get_fingerprint_test_tasks.__signature__ = combine_signatures(get_fingerprint_test_tasks, collect_fingerprint_test_groups, get_fingerprint_test_task, get_simulation_tasks)

def run_fingerprint_tests(test_map_records=None, changes=None, test_map=None, ignore_environment=False, sample=None, **kwargs):
    """
    Runs one or more fingerprint tests that match the provided filter criteria.

    Parameters:
        test_map_records (string or None):
            A folder for the records of the test map (see :py:mod:`opp_repl.test.test_map`). Each run
            writes its record into this folder, and its profile into the profile pool. Needs the
            coverage build (``mode="coverage"``).

        changes (string or None):
            Run only the tests whose outcome this change can change, from the test map (see
            :py:func:`opp_repl.test.test_map.select.select_tests`): ``worktree``, a commit, a range
            ``rev1..rev2`` or ``rev1...rev2``, or a patch file.

        test_map (string or None):
            The folder of the test map for *changes*. Default: ``coverage/test-map/map`` in the
            project root.

        ignore_environment (bool):
            With *changes*: a difference between the environment of the map and this one gives a
            warning instead of selecting all tests.

        sample (float or None):
            With *changes*: also run this part of the tests that the selection does not give, chosen
            at random with the target commit as the seed (check V5 of an update of the map, see
            :py:func:`opp_repl.test.test_map.select.select_tests`).

        kwargs (dict):
            The filter criteria parameters are inherited from the :py:func:`get_fingerprint_test_tasks` function.

    Returns (:py:class:`MultipleFingerprintTestTaskResults`):
        an object that contains a list of :py:class:`FingerprintTestTaskResult` objects. Each object describes the result of running one test task.
    """
    kwargs = apply_project_test_defaults("fingerprint", kwargs)
    multiple_fingerprint_test_tasks = get_fingerprint_test_tasks(**kwargs)
    if changes or test_map_records or test_map:
        # lazy: the test map imports the coverage module, which imports the simulation modules
        from opp_repl.test.test_map.select import apply_test_map_options
        kwargs = apply_test_map_options("fingerprint", multiple_fingerprint_test_tasks, kwargs, test_map_records=test_map_records, changes=changes, test_map=test_map, ignore_environment=ignore_environment, sample=sample)
    multiple_fingerprint_test_results = multiple_fingerprint_test_tasks.run(**kwargs)
    summary = get_failure_environment_summary(multiple_fingerprint_test_results)
    if summary:
        print(summary, file=kwargs.get("output_stream") or sys.stdout)
    return multiple_fingerprint_test_results
run_fingerprint_tests.__signature__ = combine_signatures(run_fingerprint_tests, get_fingerprint_test_tasks)

def get_fingerprint_test_results(multiple_test_task_results):
    """Returns the results of the single fingerprint tests of a run, also those in the results of a group."""
    for result in multiple_test_task_results.results:
        if isinstance(result, MultipleTaskResults):
            yield from get_fingerprint_test_results(result)
        else:
            yield result

def get_failure_environment_summary(multiple_test_task_results):
    """
    Returns the line that ends a run of fingerprint tests with unexpected FAILs: how many of them were recorded in
    another environment, by part (see :py:func:`describe_failure_environments`); None if no FAIL has a recorded
    environment.
    """
    failure_differences = [result.task.get_recorded_environment_differences() for result in get_fingerprint_test_results(multiple_test_task_results)
                           if result.result == "FAIL" and not getattr(result, "expected", True) and isinstance(getattr(result, "task", None), FingerprintTestTask)]
    return describe_failure_environments(failure_differences) if failure_differences else None

def print_correct_fingerprints(**kwargs):
    multiple_test_tasks = get_fingerprint_test_tasks(**kwargs)
    for test_task in multiple_test_tasks.tasks:
        print(test_task.simulation_task.get_parameters_string(**kwargs) + " " + COLOR_GREEN + str(test_task.fingerprint) + COLOR_RESET)
print_correct_fingerprints.__signature__ = combine_signatures(print_correct_fingerprints, get_fingerprint_test_tasks)

def print_missing_correct_fingerprints(simulation_project=None, ingredients="tplx", num_runs=1, build=None, mode="release", build_engine=None):
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    # is_interactive() runs the project executable to probe for interactive
    # prompts, so the project must already be built. Build once up front and
    # construct each SimulationTask with build=False so per-task probing
    # doesn't trigger redundant make invocations.
    if build is None:
        build = get_default_build_argument()
    if build:
        simulation_project.build(mode=mode, build_engine=build_engine)
    correct_fingerprint_store = get_correct_fingerprint_store(simulation_project)
    for simulation_config in simulation_project.get_all_simulation_configs(build=False, mode=mode):
        if not simulation_config.abstract and not simulation_config.emulation:
            for run_number in range(0, num_runs or simulation_config.num_runs):
                simulation_task = SimulationTask(simulation_config=simulation_config, run_number=run_number, mode=mode, build=False)
                if not simulation_task.is_interactive():
                    stored_fingerprint_entries = correct_fingerprint_store.filter_entries(ingredients=ingredients, working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=run_number)
                    if len(stored_fingerprint_entries) == 0:
                        print(simulation_task.get_parameters_string())

def insert_missing_correct_fingerprints(source_ingredients, target_ingredients, simulation_project=None, **kwargs):
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    correct_fingerprint_store = get_correct_fingerprint_store(simulation_project)
    multiple_simulation_tasks = get_simulation_tasks(**kwargs)
    for simulation_task in multiple_simulation_tasks.tasks:
        simulation_config = simulation_task.simulation_config
        simulation_project = simulation_config.simulation_project
        working_directory = simulation_config.working_directory
        ini_file = simulation_config.ini_file
        config = simulation_config.config
        run_number = simulation_task.run_number
        for source_entry in correct_fingerprint_store.filter_entries(ingredients=source_ingredients, working_directory=working_directory, ini_file=ini_file, config=config, run_number=run_number):
            sim_time_limit = source_entry["sim_time_limit"]
            target_entries = correct_fingerprint_store.filter_entries(ingredients=target_ingredients, working_directory=working_directory, ini_file=ini_file, config=config, run_number=run_number, sim_time_limit=sim_time_limit)
            if len(target_entries) == 0:
                correct_fingerprint_store.insert_fingerprint("0000-0000/" + target_ingredients, ingredients=target_ingredients, working_directory=working_directory, ini_file=ini_file, config=config, run_number=run_number, sim_time_limit=sim_time_limit, test_result=source_entry["test_result"])

class FingerprintUpdateTask(SimulationUpdateTask):
    """
    Records the fingerprints of one run at one sim_time_limit with one simulation: the simulation_task carries the
    run and the limit, and ingredients_list names the ingredients to record.
    """
    def __init__(self, ingredients_list=["tplx"], expected_error=False, run_append_args=[], action="Updating fingerprint", **kwargs):
        super().__init__(action=action, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.ingredients_list = ingredients_list
        self.expected_error = expected_error
        # the extra opp_run arguments of the run, from the store
        self.run_append_args = list(run_append_args)

    def get_stored_fingerprint_entry(self, ingredients):
        simulation_config = self.simulation_task.simulation_config
        correct_fingerprint_store = get_correct_fingerprint_store(simulation_config.simulation_project)
        return correct_fingerprint_store.find_entry(ingredients=ingredients, sim_time_limit=self.simulation_task.sim_time_limit,
                                                    working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=self.simulation_task.run_number)

    def run_protected(self, append_args=[], output_stream=sys.stdout, **kwargs):
        expected_result = "ERROR" if self.expected_error else "KEEP"
        if self.simulation_task.sim_time_limit is None:
            return FingerprintUpdateTaskResult(task=self, result="ERROR", expected_result=expected_result, reason="No sim-time-limit in the fingerprint store or in the ini file")
        fingerprint_arg = ",".join(map(lambda ingredients: "0000-0000/" + ingredients, self.ingredients_list))
        ingredients_append_args = set()
        for ingredients in self.ingredients_list:
            ingredients_append_args = ingredients_append_args.union(get_ingredients_append_args(ingredients))
        result_files_append_args = get_result_files_append_args(self.simulation_task, self.ingredients_list, self.simulation_task.sim_time_limit)
        fingerprint_append_args = ["--fingerprint", fingerprint_arg, *result_files_append_args, *no_statistics_append_args] + sorted(ingredients_append_args)
        simulation_task_result = self.simulation_task.run_protected(output_stream=output_stream, append_args=fingerprint_append_args + self.run_append_args + append_args, **kwargs)
        if simulation_task_result.result == "SKIP":
            # the simulation did not run, for example because its feature is disabled: nothing to record
            return FingerprintUpdateTaskResult(task=self, simulation_task_result=simulation_task_result, result="SKIP", expected_result="SKIP", reason=simulation_task_result.reason)
        if simulation_task_result.subprocess_result is None:
            # the simulation did not run, for example because the runs of its config cannot be counted: no value to record
            return FingerprintUpdateTaskResult(task=self, simulation_task_result=simulation_task_result, result=simulation_task_result.result, expected_result=expected_result,
                                               reason=simulation_task_result.reason, error_message=simulation_task_result.error_message)
        if get_time_limit_error_reason(simulation_task_result):
            return FingerprintUpdateTaskResult(task=self, simulation_task_result=simulation_task_result, result="ERROR", expected_result=expected_result, reason=get_time_limit_error_reason(simulation_task_result),
                                               error_message="the run stopped before its sim-time-limit " + str(self.simulation_task.sim_time_limit))
        ingredient_updates = []
        for ingredients in self.ingredients_list:
            stored_fingerprint_entry = self.get_stored_fingerprint_entry(ingredients)
            ingredient_updates.append((ingredients, stored_fingerprint_entry, get_calculated_fingerprint(simulation_task_result, ingredients)))
        return FingerprintUpdateTaskResult(task=self, simulation_task_result=simulation_task_result, ingredient_updates=ingredient_updates, expected_result=expected_result)

class MultipleFingerprintUpdateTasks(MultipleSimulationUpdateTasks):
    def __init__(self, multiple_simulation_tasks=None, name="update fingerprint", **kwargs):
        # Inherit simulation_project / mode / build_engine / concurrent from the inner
        # MultipleSimulationTasks so build_before_run has what it needs.
        if multiple_simulation_tasks is not None:
            kwargs.setdefault("simulation_project", multiple_simulation_tasks.simulation_project)
            kwargs.setdefault("mode", multiple_simulation_tasks.mode)
            kwargs.setdefault("build_engine", multiple_simulation_tasks.build_engine)
            kwargs.setdefault("concurrent", multiple_simulation_tasks.concurrent)
        super().__init__(name=name, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_simulation_tasks = multiple_simulation_tasks

    def run(self, **kwargs):
        # MultipleSimulationUpdateTasks.run_protected handles the optional build via
        # self.build / self.mode / self.build_engine; no need to duplicate that here.
        simulation_project = self.simulation_project or self.multiple_simulation_tasks.simulation_project
        correct_fingerprint_store = get_correct_fingerprint_store(simulation_project)
        # the environment of the binaries that the update builds and runs, all of one mode: computed once, before the
        # simulations, so that a project that cannot be described stops the update before it runs them
        recorded_with = get_fingerprint_environment(simulation_project, self.mode) if correct_fingerprint_store.records_environment() else None
        multiple_fingerprint_update_results = super().run(**kwargs)
        for fingerprint_update_result in multiple_fingerprint_update_results.results:
            # An ERROR result changes nothing. Skipped tasks and exception-wrapped results
            # (plain SimulationUpdateTaskResult from the generic ERROR path) have no updates.
            if fingerprint_update_result.result == "ERROR":
                continue
            for ingredients, _, calculated_fingerprint in getattr(fingerprint_update_result, "ingredient_updates", []):
                # look the entry up by its key: a result from another process carries a copy
                simulation_task = fingerprint_update_result.task.simulation_task
                simulation_config = simulation_task.simulation_config
                key = dict(ingredients=ingredients, sim_time_limit=simulation_task.sim_time_limit, working_directory=simulation_config.working_directory,
                           ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=simulation_task.run_number)
                stored_fingerprint_entry = correct_fingerprint_store.find_entry(**key)
                if stored_fingerprint_entry is None:
                    correct_fingerprint_store.insert_fingerprint(calculated_fingerprint.fingerprint, test_result="PASS", recorded_with=recorded_with, **key)
                else:
                    if stored_fingerprint_entry["test_result"] != "PASS":
                        # the simulation finished, so an entry that expected another result now expects PASS: a new
                        # meaning of the entry in this environment, even if its value stays
                        stored_fingerprint_entry["test_result"] = "PASS"
                        correct_fingerprint_store.record_environment(stored_fingerprint_entry, recorded_with)
                    correct_fingerprint_store.update_fingerprint(calculated_fingerprint.fingerprint, recorded_with=recorded_with, **key)
        correct_fingerprint_store.write()
        return multiple_fingerprint_update_results

class FingerprintUpdateTaskResult(SimulationUpdateTaskResult):
    """
    The result of one FingerprintUpdateTask. ingredient_updates holds an (ingredients, stored entry or None,
    calculated Fingerprint or None) tuple for each recorded ingredient. The result is ERROR if a value was not
    calculated, else UPDATE if a stored value or expected result changes, else INSERT if a value is new, else KEEP.
    """
    def __init__(self, ingredient_updates=[], result=None, reason=None, **kwargs):
        if result is None:
            if not ingredient_updates or any(calculated_fingerprint is None for _, _, calculated_fingerprint in ingredient_updates):
                result = "ERROR"
                reason = reason or "Calculated fingerprint not found"
            elif any(entry is not None and (entry["fingerprint"] != calculated_fingerprint.fingerprint or entry["test_result"] != "PASS") for _, entry, calculated_fingerprint in ingredient_updates):
                result = "UPDATE"
            elif any(entry is None for _, entry, _ in ingredient_updates):
                result = "INSERT"
            else:
                result = "KEEP"
        super().__init__(result=result, reason=reason, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.ingredient_updates = ingredient_updates

    def get_description(self, complete_error_message=True, include_parameters=False, **kwargs):
        changes = []
        for ingredients, entry, calculated_fingerprint in self.ingredient_updates:
            if calculated_fingerprint is not None and (entry is None or entry["fingerprint"] != calculated_fingerprint.fingerprint):
                changes.append(str(calculated_fingerprint) + ("" if entry is None else " (was " + entry["fingerprint"] + ")"))
        return super().get_description(complete_error_message=complete_error_message, include_parameters=include_parameters, **kwargs) + \
               ("" if not changes else " " + ", ".join(changes))

    def __repr__(self):
        return "Fingerprint update result: " + self.get_description(include_parameters=True)

    def print_result(self, complete_error_message=True, output_stream=sys.stdout, **kwargs):
        print(self.get_description(complete_error_message=complete_error_message), file=output_stream)

class MultipleFingerprintUpdateTaskResults(MultipleUpdateTaskResults):
    def __init__(self, multiple_fingerprint_update_tasks, fingerprint_update_results, elapsed_wall_time=None, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_fingerprint_update_tasks = multiple_fingerprint_update_tasks
        self.fingerprint_update_results = fingerprint_update_results
        self.elapsed_wall_time = elapsed_wall_time
        self.num_different_results = 0
        self.num_keep = self.count_results("KEEP")
        self.num_insert = self.count_results("INSERT")
        self.num_update = self.count_results("UPDATE")
        self.num_error = self.count_results("ERROR")

    def __repr__(self):
        if len(self.fingerprint_update_results) == 1:
            return self.fingerprint_update_results[0].__repr__()
        else:
            details = self.get_details(exclude_result_filter="KEEP", include_parameters=True)
            return ("" if details.strip() == "" else "\nDetails:\n" + details + "\n\n") + \
                    "Fingerprint update summary: " + self.get_summary()

    def count_results(self, result):
        num = sum(e.result == result for e in self.fingerprint_update_results)
        if num != 0:
            self.num_different_results += 1
        return num

    def get_result_class_texts(self, result, color, num):
        texts = []
        if num != 0:
            texts += [(color + str(num) + " " + result + COLOR_RESET if num != 0 else "")]
        return texts

    def get_summary(self):
        if len(self.fingerprint_update_results) == 1:
            return self.fingerprint_update_results[0].get_description()
        else:
            texts = []
            if self.num_different_results != 1:
                texts.append(str(len(self.fingerprint_update_results)) + " TOTAL")
            texts += self.get_result_class_texts("KEEP", COLOR_GREEN, self.num_keep)
            texts += self.get_result_class_texts("INSERT", COLOR_YELLOW, self.num_insert)
            texts += self.get_result_class_texts("UPDATE", COLOR_YELLOW, self.num_update)
            texts += self.get_result_class_texts("ERROR", COLOR_RED, self.num_error)
            return ", ".join(texts) + (" in " + str(datetime.timedelta(seconds=self.elapsed_wall_time)) if self.elapsed_wall_time else "")

    def get_details(self, separator="\n  ", result_filter=None, exclude_result_filter=None, **kwargs):
        texts = []
        def matches_simulation_result(simulation_result, result):
            return simulation_result and simulation_result.result == result and \
                   matches_filter(result, result_filter, exclude_result_filter, True)
        for simulation_result in filter(lambda simulation_result: matches_simulation_result(simulation_result, "KEEP"), self.fingerprint_update_results):
            texts.append(simulation_result.get_description(**kwargs))
        for simulation_result in filter(lambda simulation_result: matches_simulation_result(simulation_result, "INSERT"), self.fingerprint_update_results):
            texts.append(simulation_result.get_description(**kwargs))
        for simulation_result in filter(lambda simulation_result: matches_simulation_result(simulation_result, "UPDATE"), self.fingerprint_update_results):
            texts.append(simulation_result.get_description(**kwargs))
        for simulation_result in filter(lambda simulation_result: matches_simulation_result(simulation_result, "ERROR"), self.fingerprint_update_results):
            texts.append(simulation_result.get_description(**kwargs))
        return "  " + separator.join(texts)

def get_update_correct_fingerprint_tasks(ingredients_list=None, sim_time_limit=None, stored_only=False, tag_filter=None, exclude_tag_filter=None, **kwargs):
    """
    Returns multiple fingerprint update tasks matching the provided filter criteria. The returned tasks can be run by
    calling the :py:meth:`run <opp_repl.common.task.MultipleTasks.run>` method. Each task records the ingredients
    of one run at one sim_time_limit with one simulation.

    Parameters:
        ingredients_list (List of string or None):
            The ingredients to record. None means every known ingredient.

        sim_time_limit (string or None):
            Record at this limit only. None means the stored limits of each run, or the limit of the ini file for
            a run without a stored fingerprint.

        stored_only (bool):
            When True, record only what the store holds: each stored run (iteration-variable run filters too) at
            each of its stored limits, for the ingredients that the store holds at that limit. The runs come from
            the store, without collecting the simulation configs (see :py:func:`get_stored_simulation_tasks`). When
            False, record every ingredient for every run of the collected configs, and insert the values that the
            store does not hold yet.

        tag_filter (string or None):
            Only the runs whose tags in the store match this regular expression (see :py:func:`get_fingerprint_test_tasks`).

        exclude_tag_filter (string or None):
            Not the runs whose tags match this regular expression.

        kwargs (dict):
            The filter criteria parameters are inherited from the :py:meth:`get_simulation_tasks <opp_repl.simulation.task.get_simulation_tasks>` method.

    Returns (:py:class:`MultipleFingerprintUpdateTasks`):
        an object that contains a list of :py:class:`FingerprintUpdateTask` objects matching the provided filter criteria.
        The result can be run (and re-run) without providing additional parameters.
    """
    kwargs.setdefault("mode", "debug")
    if ingredients_list is None:
        ingredients_list = all_fingerprint_ingredients
    kwargs["simulation_project"] = kwargs.get("simulation_project") or get_default_simulation_project()
    correct_fingerprint_store = get_correct_fingerprint_store(kwargs["simulation_project"])
    # the runs of the store, or the runs of the configs that the collection finds
    multiple_simulation_tasks = get_stored_simulation_tasks(correct_fingerprint_store, **kwargs) if stored_only else get_simulation_tasks(**kwargs)
    simulation_tasks = multiple_simulation_tasks.tasks
    fingerprint_update_tasks = []
    for simulation_task in simulation_tasks:
        simulation_config = simulation_task.simulation_config
        run_entries = correct_fingerprint_store.filter_entries(ingredients=None, working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file,
                                                               config=simulation_config.config, run_number=simulation_task.run_number)
        entries = [entry for entry in run_entries if entry["ingredients"] in ingredients_list]
        if sim_time_limit is not None:
            sim_time_limits = [sim_time_limit]
        elif entries:
            sim_time_limits = sorted({entry["sim_time_limit"] for entry in entries}, key=lambda limit: (limit is not None, limit or ""))
        else:
            sim_time_limits = [simulation_task.sim_time_limit]
        for task_sim_time_limit in sim_time_limits:
            limit_entries = [entry for entry in entries if entry["sim_time_limit"] == task_sim_time_limit]
            task_ingredients_list = [ingredients for ingredients in ingredients_list if not stored_only or any(entry["ingredients"] == ingredients for entry in limit_entries)]
            # the arguments and the tags of the run at this limit, else of the run at another limit, as a new entry gets them
            limit_run_entries = [entry for entry in run_entries if entry["sim_time_limit"] == task_sim_time_limit]
            run_entry = limit_run_entries[0] if limit_run_entries else run_entries[-1] if run_entries else {}
            tags = list(dict.fromkeys(tag for entry in limit_run_entries or run_entries[-1:] for tag in entry.get("tags", [])))
            if task_ingredients_list and matches_tag_filter(tags, tag_filter, exclude_tag_filter):
                expected_error = bool(limit_entries) and all(entry["test_result"] == "ERROR" for entry in limit_entries)
                fingerprint_update_tasks.append(FingerprintUpdateTask(simulation_task=copy_simulation_task(simulation_task, sim_time_limit=task_sim_time_limit),
                                                                      ingredients_list=task_ingredients_list, expected_error=expected_error,
                                                                      run_append_args=run_entry.get("append_args", [])))
    return MultipleFingerprintUpdateTasks(multiple_simulation_tasks, tasks=fingerprint_update_tasks, **kwargs)
get_update_correct_fingerprint_tasks.__signature__ = combine_signatures(get_update_correct_fingerprint_tasks, get_simulation_tasks)

def update_fingerprint_test_results(**kwargs):
    """
    Updates the stored correct fingerprints in the database for one or more fingerprint tests that match the provided
    filter criteria.

    Parameters:
        kwargs (dict):
            The filter criteria parameters are inherited from the :py:func:`get_update_correct_fingerprint_tasks` function.

    Returns (:py:class:`MultipleFingerprintUpdateTaskResults`):
        an object that contains a list of :py:class:`FingerprintUpdateTaskResult` objects. Each object describes the result of running one update task.
    """
    kwargs = apply_project_test_defaults("fingerprint", kwargs)
    multiple_fingerprint_update_tasks = get_update_correct_fingerprint_tasks(**kwargs)
    return multiple_fingerprint_update_tasks.run(**kwargs)
update_fingerprint_test_results.__signature__ = combine_signatures(update_fingerprint_test_results, get_update_correct_fingerprint_tasks)

def remove_correct_fingerprint(simulation_task, ingredients=None, **kwargs):
    simulation_config = simulation_task.simulation_config
    correct_fingerprint_store = get_correct_fingerprint_store(simulation_config.simulation_project)
    correct_fingerprint_store.remove_fingerprints(ingredients=ingredients, sim_time_limit=simulation_task.sim_time_limit,
                                                  working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=simulation_task.run_number)

def remove_correct_fingerprints(**kwargs):
    _logger.info("Removing correct fingerprints")
    multiple_simulation_tasks = get_simulation_tasks(**kwargs)
    for simulation_task in multiple_simulation_tasks.tasks:
        remove_correct_fingerprint(simulation_task)
remove_correct_fingerprints.__signature__ = combine_signatures(remove_correct_fingerprints, get_simulation_tasks)

def remove_extra_correct_fingerprints(simulation_project=None, **kwargs):
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    correct_fingerprint_store = get_correct_fingerprint_store(simulation_project)
    for entry in correct_fingerprint_store.get_entries():
        found = False
        for simulation_config in get_all_simulation_configs(simulation_project):
            if simulation_config.working_directory == entry["working_directory"] and \
               simulation_config.ini_file == entry["ini_file"] and \
               simulation_config.config == entry["config"]:
                found = True
        if not found:
            correct_fingerprint_store.remove_entry(entry)
