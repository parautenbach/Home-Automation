"""pytest wiring for --yaml-cov: harvest traces, write the HTML report.

Loaded for every run (pytest.ini) but inert without the flag, so the normal
suite neither pays for it nor can be changed by it. With the flag, each test
that used `hass` has its traces read at teardown; nothing is injected into the
run itself, so a test cannot pass or fail differently for being measured.

Every homeassistant import is deferred into a hook on purpose. HA
aliases its own httpx build over httpx and the alias has to be installed first,
which is why pytest.ini carries `-p no:respx`; a plugin importing homeassistant
at load time would be the same mistake.


Not measured by the Python coverage run, and deliberately not annotated to pretend
otherwise. pytest-cov starts measuring during pytest_configure and stops at session
finish, while this module is imported, adds its options and configures itself before
that, and writes its summary after. The hooks all run on every --yaml-cov session;
they just run outside the window, so including this file in --cov would report a
number that means nothing.
"""

import pytest

DEFAULT_DIR = "tests/coverage_html"

# Traces are capped per automation at five runs by default, which a test that
# fires the same automation in a loop would blow straight through.
KEEP_TRACES = 10_000


def pytest_addoption(parser):
    group = parser.getgroup("yaml coverage")
    group.addoption(
        "--yaml-cov",
        action="store_true",
        help="measure which YAML automation and script steps the tests execute",
    )
    group.addoption(
        "--yaml-cov-dir",
        default=DEFAULT_DIR,
        help=f"where to write the HTML report (default: {DEFAULT_DIR})",
    )


def pytest_configure(config):
    if config.getoption("--yaml-cov"):
        from yaml_coverage import Observations

        config._yaml_cov = Observations()


def pytest_sessionstart(session):
    """Keep every trace a test produces, rather than the last five.

    Patches where automation and script ask for their trace to be stored, which
    is the only place the per-item cap is decided.
    """
    if not session.config.getoption("--yaml-cov"):
        return
    from homeassistant.components.automation import trace as automation_trace
    from homeassistant.components.script import trace as script_trace
    from homeassistant.components.trace.util import async_store_trace

    def store(hass, trace, stored_traces):
        async_store_trace(hass, trace, max(stored_traces, KEEP_TRACES))

    automation_trace.async_store_trace = store
    script_trace.async_store_trace = store


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item):
    """Fold one test's traces into the session's tally.

    A hook rather than an autouse fixture because the fixtures are still alive
    here: an autouse fixture is set up first and so finalised last, by which
    time `hass` has already been torn down.
    """
    observations = getattr(item.config, "_yaml_cov", None)
    hass = getattr(item, "funcargs", {}).get("hass")
    if observations is not None and hass is not None:
        from homeassistant.components.trace.const import DATA_TRACE

        observations.harvest(hass.data.get(DATA_TRACE) or {})
    return (yield)


def pytest_terminal_summary(terminalreporter, config):
    observations = getattr(config, "_yaml_cov", None)
    if observations is None:
        return
    from pathlib import Path

    from harness import PACKAGES, REPO_ROOT
    from yaml_coverage import PackageReport, write_report

    reports = []
    for path in sorted(PACKAGES.glob("*.yaml")):
        report = PackageReport(path.stem, observations)
        if report.steps:
            reports.append(report)

    destination = Path(config.getoption("--yaml-cov-dir"))
    if not destination.is_absolute():
        destination = REPO_ROOT / destination
    index = write_report(reports, destination)

    runs = sum(observations.runs.values())
    write = terminalreporter.write_line
    terminalreporter.section("YAML coverage")
    write(f"{runs} automation and script runs traced")
    # Only the packages a test touched are worth a line each; the rest are a
    # list of names, or every run buries the numbers that moved.
    exercised = sorted(
        (report for report in reports if report.percentage),
        key=lambda report: report.percentage,
    )
    for report in exercised:
        write(
            f"  {report.package + '.yaml':<22} {report.percentage:5.1f}%  "
            f"{report.covered} covered, {report.partial_count} partial, "
            f"{len(report.missed)} missed of {len(report.steps)} steps; "
            f"{report.outcomes_taken}/{report.outcomes_possible} branch outcomes"
        )
    untouched = [report.package for report in reports if not report.percentage]
    if untouched:
        write(f"  no coverage at all: {', '.join(sorted(untouched))}")
    write(f"report: {index}")
