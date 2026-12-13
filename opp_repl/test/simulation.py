"""
This module provides abstractions for simulation test tasks and their results.
"""

import datetime
import json
import logging
import time

from opp_repl.common import *
from opp_repl.simulation.task import *
from opp_repl.simulation.config import *
from opp_repl.test.task import *

_logger = logging.getLogger(__name__)

# A test that reads only the stdout and the stderr of its simulation needs no result file and no
# eventlog. With the first three options the simulation does not make the files, and the model
# runs as before. OMNeT++ has the two result file options from release 6.2.0.
#
# OMNeT++ removes an old file with the name of a result file at the start of each run, also when
# it makes no result file. The last two options give the two files a name that nobody uses, thus
# the test does not remove the result files of a manual run of the same config.
no_result_files_append_args = ["--record-scalar-results=false", "--record-vector-results=false", "--record-eventlog=false",
                               "--output-scalar-file=${resultdir}/.no-result-file.sca", "--output-vector-file=${resultdir}/.no-result-file.vec"]

def get_sim_time_limits_file(simulation_project, kind):
    """Returns the path of the store of the simulation-time limits of the tests of the *kind* (``test_parameters[kind]["sim_time_limits"]`` of the project), or None if the project has no such store."""
    store = simulation_project.test_parameters.get(kind, {}).get("sim_time_limits")
    return simulation_project.get_full_path(store) if store else None

def read_sim_time_limits(file_name):
    """Returns a store of simulation-time limits as ``{(working directory, ini file, config, run number): limit}``; a limit is a string such as ``"0.4s"`` or None."""
    with open(file_name) as f:
        return {(entry["working_directory"], entry["ini_file"], entry["config"], entry["run_number"]): entry["sim_time_limit"] for entry in json.load(f)}

class SimulationTestTaskResult(TestTaskResult):
    """
    Represents a simulation test task result that is collected when a simulation test task is run.

    Please note that undocumented features are not supposed to be called by the user.
    """

    def __init__(self, simulation_task_result=None, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.simulation_task_result = simulation_task_result

    def get_error_message(self, **kwargs):
        return (self.simulation_task_result.get_error_message(**kwargs) + ", " if self.simulation_task_result else "") + \
               super().get_error_message(**kwargs)

    def get_subprocess_result(self):
        return self.simulation_task_result.subprocess_result if self.simulation_task_result else None

    def get_test_results(self):
        return [self]

class MultipleSimulationTestTaskResults(MultipleTestTaskResults):
    def get_test_results(self):
        return self.results

    def filter(self, result_filter=None, exclude_result_filter=None, expected_result_filter=None, exclude_expected_result_filter=None, exclude_expected_test_result=False, exclude_error_message_filter=None, error_message_filter=None, full_match=True):
        def matches_test_result(test_result):
            return (not exclude_expected_test_result or test_result.expected_result != test_result.result) and \
                   matches_filter(test_result.result, result_filter, exclude_result_filter, full_match) and \
                   matches_filter(test_result.expected_result, expected_result_filter, exclude_expected_result_filter, full_match) and \
                   matches_filter(test_result.simulation_task_result.error_message if test_result.simulation_task_result else None, error_message_filter, exclude_error_message_filter, full_match)
        test_results = list(filter(matches_test_result, self.results))
        test_tasks = list(map(lambda test_result: test_result.test_task, test_results))
        simulation_tasks = list(map(lambda test_task: test_task.simulation_run, test_tasks))
        orignial_multiple_simulation_tasks = self.multiple_test_tasks.multiple_simulation_tasks
        multiple_simulation_tasks = MultipleSimulationTasks(simulation_project=orignial_multiple_simulation_tasks.simulation_project, tasks=simulation_tasks, concurrent=orignial_multiple_simulation_tasks.concurrent)
        multiple_test_tasks = self.multiple_test_tasks.__class__(multiple_simulation_tasks, test_tasks)
        return MultipleSimulationTestTaskResults(multiple_test_tasks, test_results)

class SimulationTestTask(TestTask):
    """
    Represents a simulation test task that can be run (and re-run) without providing additional parameters.

    Please note that undocumented features are not supposed to be called by the user.
    """

    def __init__(self, simulation_task=None, task_result_class=SimulationTestTaskResult, **kwargs):
        super().__init__(task_result_class=task_result_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.simulation_task = simulation_task

    def get_hash(self, **kwargs):
        return self.simulation_task.get_hash(**kwargs)

    def set_cancel(self, cancel):
        super().set_cancel(cancel)
        self.simulation_task.set_cancel(cancel)

    def get_parameters_string(self, **kwargs):
        return self.simulation_task.get_parameters_string(**kwargs)

    def run_protected(self, output_stream=sys.stdout, **kwargs):
        simulation_config = self.simulation_task.simulation_config
        if simulation_config.user_interface and simulation_config.user_interface != self.simulation_task.user_interface:
            return self.task_result_class(task=self, result="SKIP", expected_result="SKIP", reason="Requires different user interface")
        else:
            start_time = time.time()
            simulation_task_result = self.simulation_task.run_protected(output_stream=output_stream, **kwargs)
            end_time = time.time()
            simulation_task_result.elapsed_wall_time = end_time - start_time
            if simulation_task_result.result == "DONE":
                return self.check_simulation_task_result(simulation_task_result=simulation_task_result, **kwargs)
            else:
                return self.task_result_class(task=self, simulation_task_result=simulation_task_result, result=simulation_task_result.result, expected_result=simulation_task_result.expected_result, expected=simulation_task_result.expected, reason=simulation_task_result.reason, error_message="simulation exited with error")

    def check_simulation_task_result(self, simulation_task_result, **kwargs):
        result = "PASS" if simulation_task_result.result == "DONE" else simulation_task_result.result
        expected_result = "PASS" if simulation_task_result.expected_result == "DONE" else simulation_task_result.expected_result
        return self.task_result_class(task=self, simulation_task_result=simulation_task_result, result=result, expected_result=expected_result, reason=simulation_task_result.reason)

class MultipleSimulationTestTasks(MultipleTestTasks):
    def __init__(self, build=None, build_engine=None, mode="debug", simulation_project=None, **kwargs):
        super().__init__(simulation_project=simulation_project, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.build = build if build is not None else get_default_build_argument()
        self.build_engine = build_engine
        self.mode = mode
        self.simulation_project = simulation_project

    def get_description(self):
        return ((self.simulation_project.get_name() + " ") if self.simulation_project else "") + super().get_description()

    def build_before_run(self, **kwargs):
        build_simulation_project_before_run(self.simulation_project, self.mode, self.build_engine, dry_run=kwargs.get("dry_run", False), output_stream=kwargs.get("output_stream"))

    def run_protected(self, build=None, **kwargs):
        will_build = build if build is not None else self.build
        if will_build:
            self.build_before_run(**kwargs)
            kwargs["build"] = False
        return super().run_protected(**kwargs)

def get_simulation_test_tasks(simulation_test_task_class=SimulationTestTask, multiple_simulation_test_tasks_class=MultipleSimulationTestTasks, **kwargs):
    # Test wrappers default to debug (assertions on, better stack traces). Force the
    # same value down through get_simulation_tasks and the inner SimulationTask objects
    # so the build step and the launched executable can't disagree.
    kwargs.setdefault("mode", "debug")
    multiple_simulation_tasks = get_simulation_tasks(**kwargs)
    test_tasks = list(map(lambda simulation_task: simulation_test_task_class(simulation_task=simulation_task, **kwargs), multiple_simulation_tasks.tasks))
    return multiple_simulation_test_tasks_class(tasks=test_tasks, **dict(kwargs, simulation_project=multiple_simulation_tasks.simulation_project))
get_simulation_test_tasks.__signature__ = combine_signatures(get_simulation_test_tasks, get_simulation_tasks)

def run_simulation_tests(**kwargs):
    multiple_test_tasks = get_test_tasks(**kwargs)
    return multiple_test_tasks.run()

class SimulationUpdateTaskResult(UpdateTaskResult):
    def __init__(self, simulation_task_result=None, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.simulation_task_result = simulation_task_result

    def get_error_message(self, **kwargs):
        return (self.simulation_task_result.get_error_message(**kwargs) + ", " if self.simulation_task_result else "") + \
               super().get_error_message(**kwargs)

    def get_subprocess_result(self):
        return self.simulation_task_result.subprocess_result if self.simulation_task_result else None

    def get_scalars(self, **kwargs):
        return self.simulation_task_result.get_scalars(**kwargs)

    def get_vectors(self, **kwargs):
        return self.simulation_task_result.get_vectors(**kwargs)

    def get_histograms(self, **kwargs):
        return self.simulation_task_result.get_histograms(**kwargs)

class SimulationUpdateTask(UpdateTask):
    def __init__(self, simulation_task=None, task_result_class=SimulationUpdateTaskResult, **kwargs):
        super().__init__(task_result_class=task_result_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.simulation_task = simulation_task

    def get_hash(self, **kwargs):
        return self.simulation_task.get_hash(**kwargs)

    def set_cancel(self, cancel):
        super().set_cancel(cancel)
        self.simulation_task.set_cancel(cancel)

    def get_parameters_string(self, **kwargs):
        return self.simulation_task.get_parameters_string(**kwargs)

    def run_protected(self, output_stream=sys.stdout, **kwargs):
        simulation_config = self.simulation_task.simulation_config
        if simulation_config.user_interface and simulation_config.user_interface != self.simulation_task.user_interface:
            return self.task_result_class(task=self, result="SKIP", expected_result="SKIP", reason="Requires different user interface")
        else:
            start_time = time.time()
            simulation_task_result = self.simulation_task.run_protected(output_stream=output_stream, **kwargs)
            end_time = time.time()
            simulation_task_result.elapsed_wall_time = end_time - start_time
            if simulation_task_result.result == "DONE":
                return self.check_simulation_task_result(simulation_task_result=simulation_task_result, **kwargs)
            else:
                return self.task_result_class(task=self, simulation_task_result=simulation_task_result, result=simulation_task_result.result, expected_result=simulation_task_result.expected_result, expected=simulation_task_result.expected, reason=simulation_task_result.reason, error_message="simulation exited with error")

    def check_simulation_task_result(self, simulation_task_result, **kwargs):
        result = "KEEP" if simulation_task_result.result == "DONE" else simulation_task_result.result
        expected_result = "KEEP" if simulation_task_result.expected_result == "DONE" else simulation_task_result.expected_result
        return self.task_result_class(task=self, simulation_task_result=simulation_task_result, result=result, expected_result=expected_result, reason=simulation_task_result.reason)

class MultipleSimulationUpdateTaskResults(MultipleUpdateTaskResults):
    def get_scalars(self, **kwargs):
        import pandas as pd
        return pd.concat([r.get_scalars(**kwargs) for r in self.results if r.simulation_task_result and r.simulation_task_result.result == "DONE"], ignore_index=True)

    def get_vectors(self, **kwargs):
        import pandas as pd
        return pd.concat([r.get_vectors(**kwargs) for r in self.results if r.simulation_task_result and r.simulation_task_result.result == "DONE"], ignore_index=True)

    def get_histograms(self, **kwargs):
        import pandas as pd
        return pd.concat([r.get_histograms(**kwargs) for r in self.results if r.simulation_task_result and r.simulation_task_result.result == "DONE"], ignore_index=True)

class MultipleSimulationUpdateTasks(MultipleUpdateTasks):
    def __init__(self, build=None, build_engine=None, mode="debug", simulation_project=None, multiple_task_results_class=MultipleSimulationUpdateTaskResults, **kwargs):
        super().__init__(simulation_project=simulation_project, multiple_task_results_class=multiple_task_results_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.build = build if build is not None else get_default_build_argument()
        self.build_engine = build_engine
        self.mode = mode
        self.simulation_project = simulation_project

    def get_description(self):
        return ((self.simulation_project.get_name() + " ") if self.simulation_project else "") + super().get_description()

    def build_before_run(self, **kwargs):
        build_simulation_project_before_run(self.simulation_project, self.mode, self.build_engine, dry_run=kwargs.get("dry_run", False), output_stream=kwargs.get("output_stream"))

    def run_protected(self, build=None, **kwargs):
        will_build = build if build is not None else self.build
        if will_build:
            self.build_before_run(**kwargs)
            kwargs["build"] = False
        return super().run_protected(**kwargs)
