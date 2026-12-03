"""
This module provides functionality for chart testing of multiple simulations.

The main function is :py:func:`run_chart_tests`. It allows running multiple chart tests matching the
provided filter criteria. Chart tests check if charts of the result analysis are the same as the saved
baseline charts. The baseline charts can be found in the media folder of the simulation project.
"""

import filecmp
import io
import json
import logging
import matplotlib
import matplotlib.image
import numpy

try:
    import omnetpp
    import omnetpp.scave
    import omnetpp.scave.analysis
except ImportError:
    pass

from opp_repl.common import *
from opp_repl.test.baseline import check_test_baseline
from opp_repl.test.statistical import *
from opp_repl.test.task import *
from opp_repl.common.task import get_group_split

_logger = logging.getLogger(__name__)


def sewar_rmse(a, b):
    assert a.shape == b.shape, "Supplied images have different sizes " + \
    str(a.shape) + " and " + str(b.shape)
    if len(a.shape) == 2:
        a = a[:,:,numpy.newaxis]
        b = b[:,:,numpy.newaxis]
    a = a.astype(numpy.float64)
    b = b.astype(numpy.float64)
    return numpy.sqrt(numpy.mean((a.astype(numpy.float64)-b.astype(numpy.float64))**2))

def pad_to_size_centered(img, height, width):
    """Pad image to (height, width) centered."""
    h, w = img.shape[:2]

    dh = height - h
    dw = width - w
    if dh < 0 or dw < 0:
        raise ValueError("Target size must be >= image size")

    top = dh // 2
    bottom = dh - top
    left = dw // 2
    right = dw - left

    pad_width = (
        (top, bottom),
        (left, right),
        (0, 0),
    )

    return numpy.pad(img, pad_width, mode="constant", constant_values=0)

def compute_chart_image_diff(old_file_name, new_file_name, diff_file_name=None):
    """Compute the RMSE metric between two chart PNGs and optionally write a diff image.

    The two images are padded to a common size (centered) before being compared.
    If *diff_file_name* is given and the metric is non-zero, a per-pixel absolute
    difference image is written to that path.

    Parameters:
        old_file_name (str): Path to the "old" / baseline PNG.
        new_file_name (str): Path to the "new" / current PNG.
        diff_file_name (str | None): Where to save the diff PNG. ``None`` skips writing.

    Returns:
        float | None: The RMSE metric, or ``None`` if the images have different
        shapes after padding (which shouldn't happen, but is guarded for safety).
    """
    new_image = matplotlib.image.imread(new_file_name)
    old_image = matplotlib.image.imread(old_file_name)
    target_h = max(old_image.shape[0], new_image.shape[0])
    target_w = max(old_image.shape[1], new_image.shape[1])
    old_image = pad_to_size_centered(old_image, target_h, target_w)
    new_image = pad_to_size_centered(new_image, target_h, target_w)
    if old_image.shape != new_image.shape:
        return None
    metric = sewar_rmse(old_image, new_image)
    if diff_file_name and metric > 0:
        image_diff = numpy.abs(new_image - old_image)
        matplotlib.image.imsave(diff_file_name, image_diff[:, :, :3])
    return metric

class ChartTestTaskResult(TestTaskResult):
    """Result of a chart test task.

    Stores the computed image metric so the verdict can be recomputed
    with a different threshold without re-rendering the chart.

    Attributes:
        metric (float or None): RMSE metric between the baseline and current chart.
    """

    def _compute_verdict(self, metric_threshold=0):
        """Compute result and reason from stored metric."""
        if self.metric <= metric_threshold:
            self.result = "PASS"
            self.reason = None if self.metric == 0 else f"Metric {self.metric} within threshold {metric_threshold}"
        else:
            self.result = "FAIL"
            self.reason = "Metric: " + str(self.metric)
        self.expected = self.expected_result == self.result
        self.color = self.possible_result_colors[self.possible_results.index(self.result)]

    def recheck(self, metric_threshold=0, **kwargs):
        """Recompute the chart test verdict with a different metric threshold.

        Args:
            metric_threshold (float): Maximum allowed RMSE metric value
                for the test to pass (default 0, i.e. exact match).

        Returns:
            ChartTestTaskResult: A new result with the updated verdict.
        """
        import copy
        new_result = copy.copy(self)
        if not hasattr(self, 'metric') or self.metric is None:
            return new_result
        new_result._compute_verdict(metric_threshold)
        return new_result

class ChartTestTask(TestTask):
    def __init__(self, analysis_file_name, id, chart_name, simulation_project=None, baseline_simulation_project=None, simulation_folders=None, name="chart test", task_result_class=ChartTestTaskResult, **kwargs):
        super().__init__(name=name, task_result_class=task_result_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.analysis_file_name = analysis_file_name
        self.id = id
        self.chart_name = chart_name
        self.simulation_project = simulation_project
        self.baseline_simulation_project = baseline_simulation_project
        self.simulation_folders = simulation_folders

    def get_parameters_string(self, **kwargs):
        return self.analysis_file_name + ": " + self.chart_name

    def get_test_map_name(self):
        """The name of the test in the keys of the test map: its ``.anf`` file and the id of its chart."""
        return f"{self.analysis_file_name}:{self.id}"

    def get_simulation_folder(self):
        """The folder of the ``.anf`` file of the chart, relative to the project root."""
        return os.path.dirname(self.analysis_file_name) or "."

    def get_simulation_folders(self):
        """The folders of the simulations that the chart reads, relative to the project root (see :py:func:`get_analysis_simulation_folders`)."""
        if self.simulation_folders is None:
            analysis = omnetpp.scave.analysis.load_anf_file(self.simulation_project.get_full_path(self.analysis_file_name))
            self.simulation_folders = get_analysis_simulation_folders(self.analysis_file_name, analysis.inputs)
        return self.simulation_folders

    def run_protected(self, keep_charts=True, output_stream=sys.stdout, **kwargs):
        baseline_project = self.baseline_simulation_project or self.simulation_project
        workspace = omnetpp.scave.analysis.Workspace(get_workspace_path("."), [])
        analysis = omnetpp.scave.analysis.load_anf_file(self.simulation_project.get_full_path(self.analysis_file_name))
        for chart in analysis.collect_charts():
            if chart.id == self.id:
                image_export_filename = chart.properties["image_export_filename"]
                if image_export_filename is None or image_export_filename == "":
                    return self.task_result_class(self, result="SKIP", expected_result="SKIP", reason="Chart file name is not specified")
                folder = os.path.dirname(self.simulation_project.get_full_path(self.analysis_file_name))
                file_name = analysis.export_image(chart, folder, workspace, format="png", dpi=150, target_folder=self.simulation_project.media_folder, filename=image_export_filename + "-new")
                new_file_name = os.path.join(folder, file_name)
                baseline_folder = os.path.dirname(baseline_project.get_full_path(self.analysis_file_name))
                old_file_name = os.path.join(baseline_folder, re.sub(r"-new\.png$", ".png", file_name))
                diff_file_name = os.path.join(folder, re.sub(r"-new\.png$", "-diff.png", file_name))
                if os.path.exists(diff_file_name):
                    os.remove(diff_file_name)
                if os.path.exists(old_file_name):
                    metric = compute_chart_image_diff(old_file_name, new_file_name, diff_file_name=diff_file_name)
                    if metric is None:
                        new_image = matplotlib.image.imread(new_file_name)
                        old_image = matplotlib.image.imread(old_file_name)
                        task_result = self.task_result_class(self, result="FAIL", reason="Supplied images have different sizes" + str(old_image.shape) + " and " + str(new_image.shape))
                        task_result.metric = None
                        return task_result
                    if metric == 0 or not keep_charts:
                        os.remove(new_file_name)
                    task_result = self.task_result_class(self)
                    task_result.metric = metric
                    task_result._compute_verdict()
                    return task_result
                else:
                    task_result = self.task_result_class(self, result="FAIL", reason="Baseline chart not found")
                    task_result.metric = None
                    return task_result
        task_result = self.task_result_class(self, result="ERROR", reason="Chart not found")
        task_result.metric = None
        return task_result

def get_chart_test_sim_time_limit(simulation_config, run=0):
    return simulation_config.sim_time_limit

class MultipleChartTestTasks(MultipleTestTasks):
    def __init__(self, multiple_simulation_tasks=None, name="chart test", multiple_task_results_class=MultipleTestTaskResults, **kwargs):
        super().__init__(name=name, multiple_task_results_class=multiple_task_results_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_simulation_tasks = multiple_simulation_tasks

    def count_progress_steps(self):
        return super().count_progress_steps() + self.multiple_simulation_tasks.count_progress_steps()

    def run(self, split_count=None, split_index=None, split_used=None, **kwargs):
        # The split of MultipleTasks.run takes single chart tests and leaves the simulations, so each split would run all
        # simulations. The chart tests of a folder read the same simulations: a split here takes the chart tests of whole
        # folders (get_group_split) and runs only the simulations that they read. A chart test that also reads the
        # simulations of another folder (an input such as ../eager/results/Eager-#0.vec) runs them in its split too.
        if split_count is None:
            return super().run(**kwargs)
        if split_index is None or not 0 <= split_index < split_count:
            raise ValueError(f"split_index must be between 0 and {split_count - 1}, but it is {split_index}")
        all_tasks, all_simulation_tasks = self.tasks, self.multiple_simulation_tasks.tasks
        self.tasks = get_group_split(all_tasks, lambda chart_test_task: chart_test_task.get_simulation_folder(), split_count, split_index,
                                     split_used, getattr(self, "split_total_weight", None))
        self.multiple_simulation_tasks.tasks = [simulation_task for simulation_task in all_simulation_tasks
                                                if any(is_chart_simulation(chart_test_task, simulation_task) for chart_test_task in self.tasks)]
        try:
            return super().run(**kwargs)
        finally:
            self.tasks, self.multiple_simulation_tasks.tasks = all_tasks, all_simulation_tasks

    def run_protected(self, **kwargs):
        multiple_simulation_task_results = self.multiple_simulation_tasks.run(**kwargs)
        # avoid reusing the processes from the process pool because matplotlib can generate different images due to tight layout
        return super().run_protected(**kwargs, maxtasksperchild=1)

def get_chart_test_tasks(simulation_project=None, baseline_simulation_project=None, run_simulations=True, filter=None, working_directory_filter=None, chart_filter=None, exclude_chart_filter=None, **kwargs):
    """
    Returns multiple chart test tasks matching the provided filter criteria. The returned tasks can be run by
    calling the :py:meth:`run <opp_repl.common.task.MultipleTasks.run>` method.

    Parameters:
        kwargs (dict):
            TODO

    Returns (:py:class:`MultipleTestTasks`):
        an object that contains a list of :py:class:`ChartTestTask` objects matching the provided filter criteria.
        The result can be run (and re-run) without providing additional parameters.
    """
    kwargs.setdefault("mode", "debug")
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    test_tasks = []
    simulation_tasks = []
    for analysis_file_name in simulation_project.get_analysis_files(filter=filter, **kwargs):
        if not matches_filter(os.path.dirname(analysis_file_name) or ".", working_directory_filter, None, False):
            continue
        analysis = omnetpp.scave.analysis.load_anf_file(simulation_project.get_full_path(analysis_file_name))
        charts = [chart for chart in analysis.collect_charts() if matches_filter(chart.name, chart_filter, exclude_chart_filter, False)]
        if not charts:
            continue
        simulation_folders = get_analysis_simulation_folders(analysis_file_name, analysis.inputs)
        analysis_simulation_tasks = get_analysis_simulation_tasks(simulation_project, simulation_folders, **kwargs)
        if not analysis_simulation_tasks:
            continue
        if run_simulations:
            add_simulation_tasks(simulation_tasks, analysis_simulation_tasks)
        for chart in charts:
            test_tasks.append(ChartTestTask(simulation_project=simulation_project, baseline_simulation_project=baseline_simulation_project, analysis_file_name=analysis_file_name, id=chart.id, chart_name=chart.name,
                                            simulation_folders=simulation_folders))
    return MultipleChartTestTasks(tasks=test_tasks, multiple_simulation_tasks=MultipleSimulationTasks(tasks=simulation_tasks, simulation_project=simulation_project, **kwargs), **dict(kwargs, scheduler="process"))
get_chart_test_tasks.__signature__ = combine_signatures(get_chart_test_tasks, get_simulation_tasks)

def get_analysis_simulation_folders(analysis_file_name, inputs):
    """
    The folders of the simulations that the charts of an ``.anf`` file read, relative to the project root: the folder
    of the file, and the folder of each input pattern up to its ``results`` part. For example, the input
    ``../eager/results/Eager-#0.vec`` of ``showcases/tsn/gatescheduling/sat/SatShowcase.anf`` gives the folder
    ``showcases/tsn/gatescheduling/eager``. A part with a wildcard also ends the folder. An input that starts with
    ``/`` names a workspace project, and an input outside the project root, give no folder.
    """
    analysis_folder = os.path.dirname(analysis_file_name) or "."
    folders = [analysis_folder]
    for pattern in inputs:
        if pattern.startswith("/"):
            continue
        parts = []
        for part in os.path.normpath(os.path.join(analysis_folder, os.path.dirname(pattern))).split("/"):
            if part == "results" or any(character in part for character in "*?["):
                break
            parts.append(part)
        folder = "/".join(parts) or "."
        if folder != ".." and not folder.startswith("../") and folder not in folders:
            folders.append(folder)
    return folders

def get_analysis_simulation_tasks(simulation_project, simulation_folders, **kwargs):
    """The simulation tasks in the *simulation_folders* of an ``.anf`` file (see :py:func:`get_analysis_simulation_folders`)."""
    simulation_tasks = []
    for folder in simulation_folders:
        add_simulation_tasks(simulation_tasks, get_simulation_tasks(simulation_project=simulation_project, working_directory_filter=folder, sim_time_limit=get_chart_test_sim_time_limit, **kwargs).tasks)
    return simulation_tasks

def add_simulation_tasks(simulation_tasks, new_simulation_tasks):
    """Appends to *simulation_tasks* each task of *new_simulation_tasks* whose simulation config and run number are not in it."""
    for simulation_task in new_simulation_tasks:
        if not any(element.simulation_config == simulation_task.simulation_config and element.run_number == simulation_task.run_number for element in simulation_tasks):
            simulation_tasks.append(simulation_task)

def is_chart_simulation(chart_test_task, simulation_task):
    """True if the chart test reads the results of the simulation: a simulation in a folder of :py:meth:`ChartTestTask.get_simulation_folders` or below."""
    working_directory = simulation_task.simulation_config.working_directory
    return any(folder == "." or working_directory == folder or working_directory.startswith(folder + "/") for folder in chart_test_task.get_simulation_folders())

def select_chart_simulation_tasks(multiple_chart_test_tasks):
    """Keeps only the simulations that the chart tests of *multiple_chart_test_tasks* read, after a selection of the chart tests."""
    multiple_simulation_tasks = multiple_chart_test_tasks.multiple_simulation_tasks
    multiple_simulation_tasks.tasks = [simulation_task for simulation_task in multiple_simulation_tasks.tasks
                                       if any(is_chart_simulation(chart_test_task, simulation_task) for chart_test_task in multiple_chart_test_tasks.tasks)]

def write_chart_test_members(multiple_chart_test_tasks, records_folder):
    """Writes ``chart-tests.json`` into the records folder: the run keys of the simulations of each chart test, for the map writer."""
    from opp_repl.test.test_map.record import get_test_map_run_key
    members = {}
    for chart_test_task in multiple_chart_test_tasks.tasks:
        members[f"chart:{chart_test_task.get_test_map_name()}"] = sorted(get_test_map_run_key("chart", simulation_task) for simulation_task in multiple_chart_test_tasks.multiple_simulation_tasks.tasks
                                                                          if is_chart_simulation(chart_test_task, simulation_task))
    with open(os.path.join(records_folder, "chart-tests.json"), "w") as f:
        json.dump(members, f, indent=1, sort_keys=True)

def run_chart_tests(test_map_records=None, changes=None, test_map=None, ignore_environment=False, sample=None, **kwargs):
    """
    Runs one or more chart tests that match the provided filter criteria.

    Parameters:
        test_map_records, changes, test_map, ignore_environment, sample:
            The options of the test map, as for
            :py:func:`opp_repl.test.fingerprint.task.run_fingerprint_tests`. The simulations of the
            chart tests write the records, and the records folder gets the simulations of each chart
            test. With *changes*, only the simulations of the selected chart tests run.

        kwargs (dict):
            The filter criteria parameters are inherited from the :py:func:`get_chart_test_tasks` function.

    Returns (:py:class:`MultipleTestTaskResults`):
        an object that contains a list of :py:class:`TestTaskResult` objects. Each object describes the result of running one test task.
    """
    from opp_repl.simulation.project import apply_project_test_defaults  # lazy: avoid test/* import cycle
    kwargs = apply_project_test_defaults("chart", kwargs)
    check_test_baseline("chart", **kwargs)
    multiple_chart_test_tasks = get_chart_test_tasks(**kwargs)
    if changes or test_map_records or test_map:
        # lazy: the test map imports the coverage module, which imports the simulation modules
        from opp_repl.test.test_map.select import apply_test_map_options
        kwargs = apply_test_map_options("chart", multiple_chart_test_tasks, kwargs, test_map_records=test_map_records, changes=changes, test_map=test_map, ignore_environment=ignore_environment, sample=sample)
        if changes:
            select_chart_simulation_tasks(multiple_chart_test_tasks)
        if test_map_records:
            write_chart_test_members(multiple_chart_test_tasks, os.path.abspath(test_map_records))
    return multiple_chart_test_tasks.run(**kwargs)
run_chart_tests.__signature__ = combine_signatures(run_chart_tests, get_chart_test_tasks)

class ChartUpdateTask(UpdateTask):
    def __init__(self, simulation_project, analysis_file_name, id, chart_name, **kwargs):
        super().__init__(**kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.simulation_project = simulation_project
        self.analysis_file_name = analysis_file_name
        self.id = id
        self.chart_name = chart_name

    def get_parameters_string(self, **kwargs):
        return self.analysis_file_name + ": " + self.chart_name

    def run_protected(self, keep_charts=True, **kwargs):
        workspace = omnetpp.scave.analysis.Workspace(get_workspace_path("."), [])
        analysis = omnetpp.scave.analysis.load_anf_file(self.simulation_project.get_full_path(self.analysis_file_name))
        for chart in analysis.collect_charts():
            if chart.id == self.id:
                image_export_filename = chart.properties["image_export_filename"]
                if image_export_filename is None or image_export_filename == "":
                    return self.task_result_class(self, result="SKIP", expected_result="SKIP", reason="Chart file name is not specified")
                folder = os.path.dirname(self.simulation_project.get_full_path(self.analysis_file_name))
                file_name = analysis.export_image(chart, folder, workspace, format="png", dpi=150, target_folder=self.simulation_project.media_folder, filename=image_export_filename + "-new")
                new_file_name = os.path.join(folder, file_name)
                old_file_name = os.path.join(folder, re.sub(r"-new\.png$", ".png", file_name))
                diff_file_name = os.path.join(folder, re.sub(r"-new\.png$", "-diff.png", file_name))
                if os.path.exists(diff_file_name):
                    os.remove(diff_file_name)
                if os.path.exists(old_file_name):
                    new_image = matplotlib.image.imread(new_file_name)
                    old_image = matplotlib.image.imread(old_file_name)
                    target_h = max(old_image.shape[0], new_image.shape[0])
                    target_w = max(old_image.shape[1], new_image.shape[1])
                    old_image = pad_to_size_centered(old_image, target_h, target_w)
                    new_image = pad_to_size_centered(new_image, target_h, target_w)
                    if old_image.shape != new_image.shape:
                        metric = 1
                    else:
                        metric = sewar_rmse(old_image, new_image)
                    if metric == 0:
                        os.remove(new_file_name)
                    else:
                        if keep_charts:
                            os.rename(old_file_name, re.sub(r"-new\.png$", "-old.png", file_name))
                            image_diff = numpy.abs(new_image - old_image)
                            matplotlib.image.imsave(diff_file_name, image_diff[:, :, :3])
                        else:
                            os.remove(old_file_name)
                        os.rename(new_file_name, old_file_name)
                    return self.task_result_class(self, result="KEEP" if metric == 0 else "UPDATE")
                else:
                    os.rename(new_file_name, old_file_name)
                    return self.task_result_class(self, result="INSERT")
        return self.task_result_class(self, result="ERROR", reason="Chart not found")

class MultipleChartUpdateTasks(MultipleUpdateTasks):
    def __init__(self, multiple_simulation_tasks=None, name="chart update", multiple_task_results_class=MultipleUpdateTaskResults, **kwargs):
        super().__init__(name=name, multiple_task_results_class=multiple_task_results_class, **kwargs)
        self.locals = locals()
        self.locals.pop("self")
        self.kwargs = kwargs
        self.multiple_simulation_tasks = multiple_simulation_tasks

    def count_progress_steps(self):
        return super().count_progress_steps() + self.multiple_simulation_tasks.count_progress_steps()

    def run_protected(self, **kwargs):
        multiple_simulation_task_results = self.multiple_simulation_tasks.run(**kwargs)
        # avoid reusing the processes from the process pool because matplotlib can generate different images due to tight layout
        return super().run_protected(**kwargs, maxtasksperchild=1)

def get_update_chart_tasks(simulation_project=None, run_simulations=True, filter=None, working_directory_filter=None, chart_filter=None, exclude_chart_filter=None, **kwargs):
    """
    Returns multiple update chart tasks matching the provided filter criteria. The returned tasks can be run by
    calling the :py:meth:`run <opp_repl.common.task.MultipleTasks.run>` method.

    Parameters:
        kwargs (dict):
            TODO

    Returns (:py:class:`MultipleUpdateTasks`):
        an object that contains a list of :py:class:`ChartUpdateTask` objects matching the provided filter criteria.
        The result can be run (and re-run) without providing additional parameters.
    """
    kwargs.setdefault("mode", "debug")
    if simulation_project is None:
        simulation_project = get_default_simulation_project()
    update_tasks = []
    simulation_tasks = []
    for analysis_file_name in simulation_project.get_analysis_files(filter=filter, **kwargs):
        if not matches_filter(os.path.dirname(analysis_file_name) or ".", working_directory_filter, None, False):
            continue
        analysis = omnetpp.scave.analysis.load_anf_file(simulation_project.get_full_path(analysis_file_name))
        charts = [chart for chart in analysis.collect_charts() if matches_filter(chart.name, chart_filter, exclude_chart_filter, False)]
        if charts and run_simulations:
            add_simulation_tasks(simulation_tasks, get_analysis_simulation_tasks(simulation_project, get_analysis_simulation_folders(analysis_file_name, analysis.inputs), **kwargs))
        for chart in charts:
            update_tasks.append(ChartUpdateTask(simulation_project=simulation_project, analysis_file_name=analysis_file_name, id=chart.id, chart_name=chart.name, task_result_class=UpdateTaskResult))
    return MultipleChartUpdateTasks(tasks=update_tasks, multiple_simulation_tasks=MultipleSimulationTasks(tasks=simulation_tasks, simulation_project=simulation_project, **kwargs), **dict(kwargs, scheduler="process"))
get_update_chart_tasks.__signature__ = combine_signatures(get_update_chart_tasks, get_simulation_tasks)

def update_chart_test_results(**kwargs):
    """
    Updates the stored charts for one or more chart tests that match the provided filter criteria.

    Parameters:
        kwargs (dict):
            The filter criteria parameters are inherited from the :py:func:`get_update_chart_tasks` function.

    Returns (:py:class:`MultipleUpdateTaskResults`):
        an object that contains a list of :py:class:`UpdateTaskResult` objects. Each object describes the result of running one update task.
    """
    from opp_repl.simulation.project import apply_project_test_defaults  # lazy: avoid test/* import cycle
    kwargs = apply_project_test_defaults("chart", kwargs)
    check_test_baseline("chart", **kwargs)
    multiple_update_chart_tasks = get_update_chart_tasks(**kwargs)
    return multiple_update_chart_tasks.run(**kwargs)
update_chart_test_results.__signature__ = combine_signatures(update_chart_test_results, get_update_chart_tasks)
