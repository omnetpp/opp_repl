import logging
import math

from opp_repl.simulation import *
from opp_repl.test.simulation import *
from opp_repl.test.task import *
from opp_repl.test.speed.store import *

__sphinx_mock__ = True # ignore this module in documentation

_logger = logging.getLogger(__name__)

_speed_test_append_args = ["-s", "-S", "--measure-cpu-usage=true",
                           "--cmdenv-express-mode=true", "--cmdenv-performance-display=false", "--cmdenv-status-frequency=1000000s",
                           *no_result_files_append_args,
                           "--vector-recording=false", "--scalar-recording=false", "--bin-recording=false", "--param-recording=false"]

def _format_relative_error(relative_error):
    """Returns the relative error as a percentage with a sign, for example ``+1.13 %``."""
    # + 0.0 makes 0.0 of the -0.0 that a small negative value gives
    return f"{round(100 * relative_error, 2) + 0.0:+.2f} %"

class SpeedTestTaskResult(SimulationTestTaskResult):
    """Result of a speed test task.

    Stores the measured and expected instruction counts so the verdict
    can be recomputed with a different tolerance without re-running.

    Attributes:
        num_cpu_instructions (int): Measured CPU instruction count.
        expected_num_cpu_instructions (int): Baseline CPU instruction count.
        max_relative_error (float): The limit of the verdict.
    """

    # a failed simulation, a dry run or a cancel gives no measurement
    num_cpu_instructions = None
    expected_num_cpu_instructions = None
    max_relative_error = None

    @property
    def relative_error(self):
        """The signed difference from the baseline relative to the baseline, for example 0.05 for 5 % more instructions, or None without a measurement or a baseline."""
        if self.num_cpu_instructions is None or self.expected_num_cpu_instructions is None:
            return None
        return (self.num_cpu_instructions - self.expected_num_cpu_instructions) / self.expected_num_cpu_instructions

    def _compute_verdict(self, max_relative_error=0.1):
        """Compute result and reason from stored instruction counts."""
        self.max_relative_error = max_relative_error
        self.reason = f"CPU instructions {_format_relative_error(self.relative_error)}"
        if abs(self.relative_error) > max_relative_error:
            self.result = "FAIL"
            self.reason += f", limit {100 * max_relative_error:g} %: {self.num_cpu_instructions}, baseline {self.expected_num_cpu_instructions}"
        else:
            self.result = "PASS"
        self.expected = self.expected_result == self.result
        self.color = self.possible_result_colors[self.possible_results.index(self.result)]

    def recheck(self, max_relative_error=0.1, **kwargs):
        """Recompute the speed test verdict with a different tolerance.

        Args:
            max_relative_error (float): Maximum allowed relative difference
                between measured and expected instruction counts (default 0.1).

        Returns:
            SpeedTestTaskResult: A new result with the updated verdict.
        """
        import copy
        new_result = copy.copy(self)
        if self.num_cpu_instructions is None or self.expected_num_cpu_instructions is None:
            return new_result
        new_result._compute_verdict(max_relative_error)
        return new_result

    def to_dict(self):
        return dict(super().to_dict(), num_cpu_instructions=self.num_cpu_instructions, expected_num_cpu_instructions=self.expected_num_cpu_instructions,
                    relative_error=self.relative_error, max_relative_error=self.max_relative_error)

class MultipleSpeedTestTaskResults(MultipleTestTaskResults):
    """
    Results of multiple speed test tasks, with the relative error of the whole suite.

    The two numbers of the suite leave out the results that have no measurement or no baseline.
    """

    def get_measured_results(self):
        """Returns the results that have a measurement and a baseline."""
        return [result for result in self.results if result.relative_error is not None]

    @property
    def mean_relative_error(self):
        """The geometric mean of the ratios of the measured and the baseline instruction counts, minus 1; each test has the same weight. None if no test has a measurement."""
        measured_results = self.get_measured_results()
        if not measured_results:
            return None
        return math.exp(math.fsum(math.log1p(result.relative_error) for result in measured_results) / len(measured_results)) - 1

    @property
    def total_relative_error(self):
        """The relative error of the sum of the instruction counts; a long simulation has a large weight. None if no test has a measurement."""
        measured_results = self.get_measured_results()
        if not measured_results:
            return None
        return sum(result.num_cpu_instructions for result in measured_results) / sum(result.expected_num_cpu_instructions for result in measured_results) - 1

    def get_summary(self):
        summary = super().get_summary()
        num_measured_results = len(self.get_measured_results())
        # the summary of a single result is its description, which has the percentage
        if len(self.results) == 1 or num_measured_results == 0:
            return summary
        return summary + f", CPU instructions {_format_relative_error(self.mean_relative_error)} (geometric mean), {_format_relative_error(self.total_relative_error)} (total)" + \
               (f" of {num_measured_results} measured" if num_measured_results != len(self.results) else "")

    def to_dict(self):
        return dict(super().to_dict(), mean_relative_error=self.mean_relative_error, total_relative_error=self.total_relative_error)

class SpeedTestTask(SimulationTestTask):
    def __init__(self, expected_num_cpu_instructions=None, max_relative_error=0.1, task_result_class=SpeedTestTaskResult, **kwargs):
        super().__init__(task_result_class=task_result_class, **kwargs)
        self.expected_num_cpu_instructions = expected_num_cpu_instructions
        self.max_relative_error = max_relative_error

    def check_simulation_task_result(self, simulation_task_result, **kwargs):
        if self.expected_num_cpu_instructions is None:
            task_result = self.task_result_class(task=self, simulation_task_result=simulation_task_result, result="ERROR", reason="Stored speed measurement is not found")
            task_result.num_cpu_instructions = simulation_task_result.num_cpu_instructions
        else:
            task_result = self.task_result_class(task=self, simulation_task_result=simulation_task_result, expected_result="PASS")
            task_result.num_cpu_instructions = simulation_task_result.num_cpu_instructions
            task_result.expected_num_cpu_instructions = self.expected_num_cpu_instructions
            task_result._compute_verdict(self.max_relative_error)
        return task_result

    def run_protected(self, **kwargs):
        return super().run_protected(nice=-10, append_args=_speed_test_append_args, **kwargs)

def get_speed_test_tasks(mode="profile", run_number=None, baseline_simulation_project=None, **kwargs):
    multiple_simulation_tasks = get_simulation_tasks(name="speed test", mode=mode, run_number=run_number, **kwargs)
    simulation_project = multiple_simulation_tasks.simulation_project
    baseline_project = baseline_simulation_project or simulation_project
    speed_measurement_store = get_speed_measurement_store(baseline_project)
    tasks = []
    for simulation_task in multiple_simulation_tasks.tasks:
        simulation_config = simulation_task.simulation_config
        expected_num_cpu_instructions = speed_measurement_store.find_num_cpu_instructions(working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=simulation_task.run_number)
        tasks.append(SpeedTestTask(simulation_task=simulation_task, expected_num_cpu_instructions=expected_num_cpu_instructions, **dict(kwargs, simulation_project=simulation_project, mode=mode)))
    return MultipleSimulationTestTasks(tasks=tasks, multiple_task_results_class=MultipleSpeedTestTaskResults, **dict(kwargs, simulation_project=simulation_project, mode=mode))
get_speed_test_tasks.__signature__ = combine_signatures(get_speed_test_tasks, get_simulation_tasks)

def run_speed_tests(**kwargs):
    kwargs = apply_project_test_defaults("speed", kwargs)
    multiple_test_tasks = get_speed_test_tasks(**kwargs)
    return multiple_test_tasks.run(**kwargs)
run_speed_tests.__signature__ = combine_signatures(run_speed_tests, get_speed_test_tasks)

class SpeedUpdateTask(SimulationUpdateTask):
    def __init__(self, max_relative_error=0.1, action="Updating speed", **kwargs):
        super().__init__(action=action, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.max_relative_error = max_relative_error

    def run_protected(self, **kwargs):
        return super().run_protected(nice=-10, append_args=_speed_test_append_args, **kwargs)

    def check_simulation_task_result(self, simulation_task_result, **kwargs):
        simulation_config = self.simulation_task.simulation_config
        speed_measurement_store = get_speed_measurement_store(simulation_config.simulation_project)
        expected_num_cpu_instructions = speed_measurement_store.find_num_cpu_instructions(working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=self.simulation_task.run_number)
        return SpeedUpdateTaskResult(task=self, simulation_task_result=simulation_task_result, expected_num_cpu_instructions=expected_num_cpu_instructions, num_cpu_instructions=simulation_task_result.num_cpu_instructions, max_relative_error=self.max_relative_error)

class MultipleSpeedUpdateTasks(MultipleSimulationUpdateTasks):
    def __init__(self, multiple_simulation_tasks=None, name="update speed", **kwargs):
        super().__init__(name=name, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_simulation_tasks = multiple_simulation_tasks

    def run(self, **kwargs):
        multiple_speed_update_results = super().run(**kwargs)
        speed_measurement_store = get_speed_measurement_store(self.simulation_project)
        for speed_update_result in multiple_speed_update_results.results:
            simulation_task_result = speed_update_result.simulation_task_result
            speed_update_task = speed_update_result.task
            simulation_task = speed_update_task.simulation_task
            simulation_config = simulation_task.simulation_config
            # KEEP keeps the entry; a failed simulation, a dry run, a cancel or an exception gives no measurement
            if speed_update_result.result in ("INSERT", "UPDATE"):
                run = dict(working_directory=simulation_config.working_directory, ini_file=simulation_config.ini_file, config=simulation_config.config, run_number=simulation_task.run_number)
                # a run has one entry, also when its sim_time_limit changes
                speed_measurement_store.remove_entries(**run)
                speed_measurement_store.insert_entry(elapsed_wall_time=simulation_task_result.elapsed_wall_time, elapsed_cpu_time=simulation_task_result.elapsed_cpu_time, num_cpu_cycles=simulation_task_result.num_cpu_cycles, num_cpu_instructions=simulation_task_result.num_cpu_instructions,
                                                     test_result="PASS", sim_time_limit=simulation_task.sim_time_limit, **run)
        speed_measurement_store.write()
        return multiple_speed_update_results

class SpeedUpdateTaskResult(SimulationUpdateTaskResult):
    def __init__(self, expected_num_cpu_instructions=None, num_cpu_instructions=None, reason=None, max_relative_error=0.1, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        if expected_num_cpu_instructions is None:
            self.result = "INSERT"
            self.reason = None
            self.color = COLOR_YELLOW
        elif abs(expected_num_cpu_instructions - num_cpu_instructions) / expected_num_cpu_instructions > max_relative_error:
            self.result = "UPDATE"
            self.reason = None
            self.color = COLOR_YELLOW
        else:
            self.result = "KEEP"
            self.reason = None
            self.color = COLOR_GREEN
        self.expected = self.result == self.expected_result

    def get_description(self, complete_error_message=True, include_parameters=False, **kwargs):
        return (self.task.simulation_task.get_parameters_string() + " " if include_parameters else "") + \
               self.color + self.result + COLOR_RESET + \
               ((" " + self.simulation_task_result.get_error_message(complete_error_message=complete_error_message)) if self.simulation_task_result and self.simulation_task_result.result == "ERROR" else "") + \
               (" (" + self.reason + ")" if self.reason else "")

    def __repr__(self):
        return "Speed update result: " + self.get_description(include_parameters=True)

    def print_result(self, complete_error_message=True, output_stream=sys.stdout, **kwargs):
        print(self.get_description(complete_error_message=complete_error_message), file=output_stream)

def get_update_speed_results_tasks(mode="profile", run_number=0, **kwargs):
    update_tasks = []
    multiple_simulation_tasks = get_simulation_tasks(mode=mode, run_number=run_number, **kwargs)
    for simulation_task in multiple_simulation_tasks.tasks:
        update_task = SpeedUpdateTask(simulation_task=simulation_task, **kwargs)
        update_tasks.append(update_task)
    return MultipleSpeedUpdateTasks(multiple_simulation_tasks, tasks=update_tasks, **dict(kwargs, simulation_project=multiple_simulation_tasks.simulation_project, mode=mode))
get_update_speed_results_tasks.__signature__ = combine_signatures(get_update_speed_results_tasks, get_simulation_tasks)

def update_speed_test_results(**kwargs):
    kwargs = apply_project_test_defaults("speed", kwargs)
    multiple_speed_update_tasks = get_update_speed_results_tasks(**kwargs)
    return multiple_speed_update_tasks.run(**kwargs)
update_speed_test_results.__signature__ = combine_signatures(update_speed_test_results, get_update_speed_results_tasks)
