# Tests

Tests for the automations, scripts and templates in `home_assistant/`.

They run a real Home Assistant instance in-process with nothing loaded except
the integrations a test asks for, so a single automation can be set up straight
out of its package file, by `id`, and driven by injecting states. No container,
no test-mode flags in the config, no clock to wait for.

## Layout

The tree mirrors `home_assistant/`, so a test file sits at the same relative path
as the config it covers:

```
tests/
  conftest.py                              # fixtures (anything needing a live hass)
  harness.py                               # pure helpers, importable anywhere
  yaml_coverage.py                         # which steps ran, and the HTML report
  yaml_coverage_plugin.py                  # the --yaml-cov flag and trace harvesting
  packages/test_safety.py                  # home_assistant/packages/safety.yaml
  fixtures/safety/smoke_escalation.yaml    # contracts, mirrored the same way
  manual_smoke_escalation.md               # what can't be automated
  manual_light_fades.md                    # what can't be automated
```

The split is the rule for where new shared code goes: if it needs a live `hass`
it is a fixture in `conftest.py`, otherwise it is a function in `harness.py`.
`pytest.ini` puts `tests/` on the path, so `from harness import ...` works from
any subdirectory.

Tests live at the repo root rather than under `home_assistant/` deliberately.
`sync_to_server.sh` is an extension allowlist with no path awareness, so it is
correct only while every `.yaml` (and `.csv`) under `home_assistant/` is
deployable. Fixtures there would be silently pushed to the production config dir.

Keep test file basenames unique across the tree — pytest imports them as
top-level modules, so `packages/test_safety.py` and `custom_templates/test_safety.py`
would collide.

## Setup

Needs Python 3.14.2 or newer: that is what `homeassistant==2026.11.0` declares, so it moves with the pin.

```bash
/opt/homebrew/bin/python3.14 -m venv .venv-tests
.venv-tests/bin/pip install -r tests/requirements.txt
```

## Running

From the repo root:

```bash
.venv-tests/bin/pytest                          # the config tests
.venv-tests/bin/pytest -m framework             # the tooling's own tests
.venv-tests/bin/pytest --all                    # both
tests/coverage.sh                              # both, with both coverage reports
.venv-tests/bin/pytest -v                       # one line per test
.venv-tests/bin/pytest tests/packages/test_safety.py
.venv-tests/bin/pytest -k countdown             # by name
```

Or with the venv activated, just `pytest`.

**From the repo root** matters. `testpaths` in `pytest.ini` is only honoured when the
invocation directory is the rootdir, so running `pytest` from anywhere else collects the
current directory instead. From inside `.venv-tests` that means site-packages: ~350 of
Home Assistant's own test modules, and a collection error on a missing `hassil`.

## Writing a test

Four fixtures do the work:

- `load_states(name, exclude=())` — seed the state machine from
  `tests/fixtures/<name>.yaml`, e.g. `load_states("safety/smoke_escalation")`.
  That file is the automation's **contract**: every
  entity it reads, in the state it reads them in before anything happens.
  Triggers are edge-triggered, so the pre-state matters as much as the value the
  test later injects.
- `setup_automation(package, id)` — set up exactly one automation, by its `id`,
  from `home_assistant/packages/<package>.yaml`.
- `setup_domain(package, domain)` — set up a whole domain as configured in
  production. For dependencies whose behaviour over time is part of what is under
  test, mainly timers.
- `settle(ahead)` — move the clock forward and let everything it wakes finish.

`harness.py` adds `called_entities(calls)` — the entity_ids a set of calls was
aimed at, flattened — and `start_running()`, which yields far enough for a script
to reach its first delay. See its docstring for why `async_block_till_done()`
deadlocks in that spot.

The rule of thumb: **stub** what the automation reads, **mock** what it calls,
make **real** anything whose behaviour over time is being tested.

Stubbing an entity *and* setting up the integration that owns it collides — HA
resolves it by suffixing the entity_id (`timer.smoke_escalation_2`) and the test
then drives a different entity from the one the automation watches. Pass the
entity to `load_states(..., exclude=[...])` when a test sets it up for real.

Assertions go through `async_mock_service`, which records calls without anything
being dispatched:

```python
start = async_mock_service(hass, "script", "start_smoke_escalation")
hass.states.async_set("sensor.smoke_detectors_in_alarm", "1")
await hass.async_block_till_done()
assert start[0].data["duration"] == 90
```

To move time, request `settle` and await it. It carries a frozen clock, so a
90-second countdown expires in about a millisecond:

```python
await settle(timedelta(seconds=91))
```

### Cleaning up

A run leaves a generated HA config dir, two coverage reports, coverage data files and the usual caches. All are gitignored, so this is only needed to prove a clean run.

```bash
rm -rf tests/coverage_html tests/coverage_python tests/testing_config .pytest_cache .coverage .coverage.*
find . -name __pycache__ -type d -prune -exec rm -rf {} +
```

## Coverage

`--yaml-cov` reports which steps of the automations and scripts the suite actually executed. Home Assistant records a trace of every run, keyed by the same config path `mutate.py` uses to break a step, so nothing needs instrumenting: the flag reads the traces out of `hass` as each test tears down and adds up the paths it finds.

```bash
.venv-tests/bin/pytest --yaml-cov
.venv-tests/bin/pytest tests/packages/test_safety.py --yaml-cov
.venv-tests/bin/pytest --yaml-cov --yaml-cov-dir /tmp/cov
```

It prints a per-package summary and writes an HTML report to `tests/coverage_html/` (gitignored), with an index of every package and a page each showing the YAML line by line: green for steps that ran, red for steps that never did, amber for a step whose condition only ever went one way. Open `index.html` from the filesystem; there is nothing to serve.

Three numbers per package. Steps are what `mutate.py` counts as a step, so the two tools agree on the denominator. Branch outcomes are the ways a condition, an `if`, a `choose` or a `repeat` could go, against the ways it was seen to go — a condition only ever true is half taken, which is the thing mutation testing finds by killing it. The percentage weighs steps and branch outcomes together, as coverage.py does.

Read it as a map of what the tests reach, not a target. A package with no test file is 0%, and an automation no test sets up is wholly uncovered by definition — `setup_automation` loads one automation at a time, so coverage only moves when a test names it.

Without the flag the measurement is off entirely, so a normal run is untouched. `pytest.ini` loads the plugin either way (`-p yaml_coverage_plugin`); it does nothing until asked.

What it counts is narrow, and worth keeping in mind when reading a percentage. A step is one entry of an `action`, `condition`, `sequence`, `then`, `else` or `default` list inside an `automation:` or `script:` entry — the same unit `mutate.py` breaks. Template sensors and their Jinja, `input_*` helpers, timers and other entity definitions, and an automation's own triggers are all outside the totals. `safety.yaml` reads 84% off 87 steps, out of a file of about 960 lines, so the figure says nothing at all about whether the count sensor's template is right.

### What the report cannot see yet

Roughly in order of what would be worth adding.

- **Triggers.** A trace records which trigger fired the run, so an automation with four triggers where only one has ever fired could be reported as partial. This is the obvious next one: the data is already there, it just isn't collected.
- **Shorthand `if:`.** A bare template (`if: "{{ ... }}"` rather than a condition list) is scored only through the then/else choice the step took, not as a true/false branch of its own.
- **A `choose` that matched nothing.** With no `default`, the fall-through records no result, so such a `choose` reads as never taken rather than partially covered.
- **Template entities.** Template sensors and binary sensors have no traces, so they are outside the totals entirely, including their Jinja. The cheap version is to list the template entities no test ever asserted on; the real version needs the template helper instrumented.
- **Macros in `custom_templates/`.** Same problem, one layer deeper: a macro could be rendered directly in a test, but nothing records which branches of it ran.
- **Per-test attribution.** The report says a step was covered, not which test covered it, so there is no way to find the one test holding a step up.

## Version pinning

`pytest-homeassistant` pins an exact HA version, and trigger and script semantics do
shift between releases, so keep it matched to production. See `tests/requirements.txt`.

It is Home Assistant's own plugin, which replaced
`pytest-homeassistant-custom-component` from 2026.11. One wrinkle comes with it: HA
aliases its own httpx build over `httpx`, and the alias has to be installed before
anything imports `httpx`. respx's pytest plugin imports it at entry-point load, too
early, so `pytest.ini` carries `-p no:respx`. respx itself still works.
