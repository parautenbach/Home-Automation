"""Tests for the test tooling itself: tests/yaml_coverage.py and tests/mutate.py.

The tooling is what tells us how well the config is covered, so a bug in here
produces a confident number rather than a red test, which is worse than having no
number at all. None of this needs a live `hass`: the parts worth pinning are the
config walk, the path mapping between YAML and trace, and the branch scoring.
"""

import json

import pytest
from homeassistant.components.trace.const import DATA_TRACE
from pytest_homeassistant.common import async_mock_service

from datetime import timedelta

from harness import (
    DEMO_PACKAGES,
    MUTATION_ENV,
    apply_mutation,
    called_entities,
    describe_step,
    find_automation,
    load_package,
    owner_of,
    start_running,
    step_key,
)
from mutate import mutations
from yaml_coverage import (
    Observations,
    PackageReport,
    enumerate_config,
    write_report,
)

ALERT_WHEN_SMOKE_DETECTED = "3f2d5457-34db-464f-88d2-515fbb3e202a"

# One source line per entry is enough: nothing here asserts on line spans.
SOURCE = ["x"] * 200

# Not about the config, so a plain pytest run leaves these out. See pytest.ini.
pytestmark = pytest.mark.framework


def paths(steps):
    return [step.path for step in steps]


def rels(steps):
    return [step.rel for step in steps]


# ---------------------------------------------------------------------------
# harness.step_key — the singular/plural spellings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key,expected",
    [
        ("action", "action"),
        ("actions", "action"),
        ("condition", "condition"),
        ("conditions", "condition"),
        ("sequence", "sequence"),
        ("then", "then"),
        ("else", "else"),
        ("default", "default"),
        # triggers are not steps: nothing drops or counts one
        ("trigger", None),
        ("triggers", None),
        ("alias", None),
        ("mode", None),
    ],
)
def test_step_key_maps_both_spellings(key, expected):
    assert step_key(key) == expected


# ---------------------------------------------------------------------------
# yaml_coverage.enumerate_config — the config walk
# ---------------------------------------------------------------------------


def test_the_plural_spelling_enumerates_the_same_steps_as_the_singular():
    """HA accepts both and the packages are part-migrated, so the two have to
    produce identical trace paths or a migrated automation silently drops out."""
    singular = {"automation": [{
        "id": "a",
        "condition": [{"condition": "state"}],
        "action": [{"service": "x.y"}],
    }]}
    plural = {"automation": [{
        "id": "a",
        "conditions": [{"condition": "state"}],
        "actions": [{"service": "x.y"}],
    }]}

    one, _ = enumerate_config(singular, SOURCE)
    two, _ = enumerate_config(plural, SOURCE)

    assert rels(one) == rels(two) == ["condition/0", "action/0"]
    # the dotted path keeps the spelling that is actually in the YAML, because
    # mutate.py applies a mutation by walking that path
    assert paths(two) == ["automation.0.conditions.0", "automation.0.actions.0"]


IF_STEP = {"automation": [{
    "id": "a",
    "action": [{
        "if": [{"condition": "state"}],
        "then": [{"service": "x.y"}],
        "else": [{"service": "x.z"}],
    }],
}]}


def test_an_if_traces_one_level_deeper_than_the_config():
    """The one asymmetry between the two path schemes. An `if:` condition sits at
    `...if.0` in the YAML but `.../if/condition/0` in the trace."""
    _, branches = enumerate_config(IF_STEP, SOURCE)
    by_path = {branch.path: branch.rel for branch in branches}

    assert by_path["automation.0.action.0.if.0"] == "action/0/if/condition/0"


def test_an_if_condition_is_a_branch_but_not_a_step():
    """It scores as an outcome, not as something to execute, so it stays out of
    the step denominator. mutate.py agrees: `if` is not a step key there either."""
    steps, _ = enumerate_config(IF_STEP, SOURCE)
    by_path = {step.path: step.rel for step in steps}

    assert "automation.0.action.0.if.0" not in by_path
    assert by_path["automation.0.action.0.then.0"] == "action/0/then/0"
    assert by_path["automation.0.action.0.else.0"] == "action/0/else/0"


def test_conditions_nested_under_a_not_are_not_counted_as_steps():
    """A nested `conditions:` is the normal spelling in both syntaxes and is
    already counted through the condition that owns it. Counting it again would
    inflate the denominator."""
    config = {"automation": [{
        "id": "a",
        "condition": [{
            "condition": "not",
            "conditions": [{"condition": "state"}],
        }],
        "action": [{"service": "x.y"}],
    }]}

    steps, _ = enumerate_config(config, SOURCE)

    assert paths(steps) == ["automation.0.condition.0", "automation.0.action.0"]


def test_a_script_is_walked_by_its_object_id():
    config = {"script": {"do_thing": {"sequence": [{"service": "x.y"}]}}}

    steps, _ = enumerate_config(config, SOURCE)

    assert paths(steps) == ["script.do_thing.sequence.0"]
    assert steps[0].key == "script.do_thing"


def test_an_automation_without_an_id_is_skipped():
    """No id means HA stores no trace under a stable key, so nothing executed can
    ever be attributed to it. Counting its steps would guarantee a false miss."""
    config = {"automation": [{"alias": "No Id", "action": [{"service": "x.y"}]}]}

    steps, _ = enumerate_config(config, SOURCE)

    assert steps == []


# ---------------------------------------------------------------------------
# The branch points a config declares
# ---------------------------------------------------------------------------


def branch_at(config, path):
    _, branches = enumerate_config(config, SOURCE)
    return next(b for b in branches if b.path == path)


def test_an_if_without_an_else_declares_only_one_outcome():
    with_else = {"automation": [{"id": "a", "action": [
        {"if": [{"condition": "state"}], "then": [], "else": []},
    ]}]}
    without = {"automation": [{"id": "a", "action": [
        {"if": [{"condition": "state"}], "then": []},
    ]}]}

    assert branch_at(with_else, "automation.0.action.0").possible == ("then", "else")
    assert branch_at(without, "automation.0.action.0").possible == ("then",)


def test_a_choose_declares_one_outcome_per_option_plus_its_default():
    config = {"automation": [{"id": "a", "action": [{
        "choose": [{"conditions": [], "sequence": []},
                   {"conditions": [], "sequence": []}],
        "default": [],
    }]}]}

    assert branch_at(config, "automation.0.action.0").possible == ("0", "1", "default")


def test_and_or_and_not_are_not_branch_points_themselves():
    """They branch through the conditions nested under them, each of which is
    recorded in its own right. Scoring the wrapper too would double count."""
    config = {"automation": [{"id": "a", "condition": [
        {"condition": "or", "conditions": [{"condition": "state"}]},
    ], "action": []}]}

    _, branches = enumerate_config(config, SOURCE)

    assert [b.path for b in branches] == ["automation.0.condition.0.conditions.0"]


# ---------------------------------------------------------------------------
# Scoring what ran — Observations
# ---------------------------------------------------------------------------


class FakeElement:
    def __init__(self, result):
        self._result = result


class FakeTrace:
    def __init__(self, elements, not_triggered=False):
        self._trace = {path: [FakeElement(r) for r in results]
                       for path, results in elements.items()}
        self.not_triggered = not_triggered


class FakeBucket:
    def __init__(self, *traces):
        self._traces = traces

    def all_traces(self):
        return self._traces


def observe(key, elements, **kwargs):
    obs = Observations()
    obs.harvest({key: FakeBucket(FakeTrace(elements, **kwargs))})
    return obs


def test_a_condition_seen_only_one_way_is_half_taken():
    config = {"automation": [{"id": "a", "condition": [{"condition": "state"}],
                              "action": []}]}
    branch = branch_at(config, "automation.0.condition.0")
    obs = observe("automation.a", {"condition/0": [{"result": True}]})

    assert obs.taken(branch) == ("true",)
    assert len(obs.taken(branch)) < len(branch.possible)


def test_a_condition_seen_both_ways_is_fully_taken():
    config = {"automation": [{"id": "a", "condition": [{"condition": "state"}],
                              "action": []}]}
    branch = branch_at(config, "automation.0.condition.0")
    obs = observe(
        "automation.a", {"condition/0": [{"result": True}, {"result": False}]}
    )

    assert obs.taken(branch) == ("true", "false")


def test_a_branch_never_reached_has_taken_nothing():
    config = {"automation": [{"id": "a", "condition": [{"condition": "state"}],
                              "action": []}]}
    branch = branch_at(config, "automation.0.condition.0")
    obs = observe("automation.a", {"action/0": [None]})

    assert obs.taken(branch) == ()


def test_an_if_records_the_branch_it_chose():
    config = {"automation": [{"id": "a", "action": [
        {"if": [{"condition": "state"}], "then": [], "else": []},
    ]}]}
    branch = branch_at(config, "automation.0.action.0")
    obs = observe("automation.a", {"action/0": [{"choice": "then"}]})

    assert obs.taken(branch) == ("then",)


def test_a_repeat_is_scored_by_whether_its_body_ran():
    """A repeat records no result of its own, so the only evidence that the body
    ran is a trace path beneath it."""
    config = {"automation": [{"id": "a", "action": [
        {"repeat": {"count": 2, "sequence": [{"service": "x.y"}]}},
    ]}]}
    branch = branch_at(config, "automation.0.action.0")

    skipped = observe("automation.a", {"action/0": [None]})
    assert skipped.taken(branch) == ("skipped",)

    ran = observe("automation.a", {
        "action/0": [None], "action/0/repeat/sequence/0": [None],
    })
    assert "ran" in ran.taken(branch)


def test_a_run_that_did_not_trigger_is_not_counted_as_a_run():
    """HA stores a trace for a run its conditions turned away. Its steps still
    count as executed, but calling it a run would overstate the suite."""
    obs = observe("automation.a", {"condition/0": [{"result": False}]},
                  not_triggered=True)

    assert obs.runs["automation.a"] == 0
    assert "condition/0" in obs.executed["automation.a"]


# ---------------------------------------------------------------------------
# The two tools against each other
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("package", ["safety", "home", "lights", "olarm"])
def test_every_step_mutate_drops_is_a_step_coverage_counts(package):
    """The two walk the same config for different reasons, and a disagreement
    means one of them is quietly ignoring part of a package. This caught the
    plural spellings: mutate.py was generating no drops for them at all."""
    from yaml_coverage import enumerate_package

    steps, _ = enumerate_package(package)
    counted = set(paths(steps))
    dropped = {
        ".".join(str(part) for part in mutation["path"])
        for mutation in mutations(package)
        # "drop for:" takes a `for:` off a trigger, which is a mutation worth
        # trying but not a step either tool counts
        if mutation["op"] == "drop" and mutation["label"] != "drop for:"
    }

    assert dropped - counted == set()


# ---------------------------------------------------------------------------
# harness — the pieces mutate.py drives from inside its subprocess
# ---------------------------------------------------------------------------


def test_a_drop_mutation_deletes_the_node_its_path_names():
    """apply_mutation only ever runs inside the subprocess mutate.py spawns, so a
    coverage run of this repo never sees it. It is also the one function here that
    mutates a config in place, and dropping the wrong node would make every
    mutation a false kill."""
    config = {"automation": [{"id": "a", "action": [
        {"service": "first"}, {"service": "second"},
    ]}]}

    apply_mutation(config, {"path": ["automation", 0, "action", 1], "op": "drop",
                            "value": None})

    assert config["automation"][0]["action"] == [{"service": "first"}]


def test_a_set_mutation_replaces_the_node_its_path_names():
    config = {"automation": [{"id": "a", "condition": "and"}]}

    apply_mutation(config, {"path": ["automation", 0, "condition"], "op": "set",
                            "value": "or"})

    assert config["automation"][0]["condition"] == "or"


def test_an_unknown_mutation_op_is_refused():
    """Better a crashed run than a mutation that silently did nothing, which would
    report as a survivor and read as a hole in the tests."""
    with pytest.raises(ValueError, match="unknown mutation op"):
        apply_mutation({"a": 1}, {"path": ["a"], "op": "nonsense", "value": None})


def test_find_automation_locates_one_by_id_and_complains_otherwise():
    assert find_automation("safety", ALERT_WHEN_SMOKE_DETECTED)["alias"] == (
        "Alert When Smoke Detected"
    )
    with pytest.raises(LookupError, match="no automation with id"):
        find_automation("safety", "not-a-real-id")


def test_describe_step_falls_back_to_the_keys_it_does_not_recognise():
    """Report labels only, but a crash in here takes the whole report with it."""
    assert describe_step({"service": "light.turn_on"}) == "service: light.turn_on"
    assert describe_step({"delay": {"seconds": 1}}) == "delay:"
    assert describe_step({"one": 1, "two": 2, "three": 3, "four": 4}) == "one+two+three"
    assert describe_step("a bare string") == "a bare string"


def test_owner_of_names_the_automation_or_script_a_path_sits_in():
    config = {"automation": [{"id": "a", "alias": "The Alias"}],
              "script": {"do_thing": {}}}

    assert owner_of(["automation", 0, "action", 0], config) == "The Alias"
    assert owner_of(["script", "do_thing", "sequence", 0], config) == "script.do_thing"
    assert owner_of(["automation"], config) == "automation"


# ---------------------------------------------------------------------------
# The report itself
# ---------------------------------------------------------------------------


def test_the_report_renders_every_package_it_is_given(tmp_path):
    """A smoke test, not an assertion about the HTML: the page builders are a few
    hundred lines of string concatenation over the scored model, and the failure
    mode is an exception rather than a wrong number."""
    report = PackageReport("safety", Observations())

    index = write_report([report], tmp_path)

    assert index.name == "index.html"
    assert (tmp_path / "safety.html").exists()
    assert "safety.yaml" in (tmp_path / "safety.html").read_text()
    assert "YAML coverage" in index.read_text()


def test_a_package_nothing_executed_scores_zero_and_misses_every_step():
    report = PackageReport("safety", Observations())

    assert report.covered == 0
    assert report.percentage == 0
    assert len(report.missed) == len(report.steps)
    assert report.outcomes_taken == 0


# ---------------------------------------------------------------------------
# The harness against a live hass, driven by the framework's own package
# ---------------------------------------------------------------------------
#
# These are the only framework tests that need Home Assistant running. They use
# tests/fixtures/framework/packages/demo.yaml rather than one of my packages, so
# nothing here breaks when I change my config, and the tooling could be lifted out
# with its tests intact.

# A stable string is all HA asks of an id. My own packages use UUIDs by convention,
# but here the id lands in the trace key and in any failure message, so it may as
# well be legible.
DEMO_SINGULAR = "demo_singular"
DEMO_PLURAL = "demo_plural"
DEMO_BRANCHES = "demo_branches"
DEMO_FLAG = "input_boolean.demo_flag"


async def test_called_entities_flattens_string_and_list_targets(
    hass, setup_automation, demo_root, settle
):
    """HA accepts either shape and a caller writes whichever reads better, so the
    helper has to hand back flat ids regardless. Both are in the demo package."""
    first = async_mock_service(hass, "demo", "first")
    second = async_mock_service(hass, "demo", "second")
    await setup_automation("demo", DEMO_SINGULAR, root=demo_root)

    hass.states.async_set(DEMO_FLAG, "on")
    await start_running()
    await settle(timedelta(seconds=2))

    assert called_entities(first) == ["light.demo_one"]
    assert called_entities(second) == ["light.demo_two", "light.demo_three"]


async def test_start_running_reaches_a_step_parked_on_a_delay(
    hass, setup_automation, demo_root
):
    """async_block_till_done() waits for the run to finish, and a run parked in a
    delay under a frozen clock never does. start_running yields far enough to get
    the first step out, which is the whole reason it exists."""
    first = async_mock_service(hass, "demo", "first")
    second = async_mock_service(hass, "demo", "second")
    await setup_automation("demo", DEMO_SINGULAR, root=demo_root)

    hass.states.async_set(DEMO_FLAG, "on")
    await start_running()

    assert len(first) == 1
    assert not second


async def test_the_plural_spelling_sets_up_and_runs(
    hass, setup_automation, demo_root
):
    """A part-migrated package has to work as well as an unmigrated one."""
    calls = async_mock_service(hass, "demo", "plural")
    await setup_automation("demo", DEMO_PLURAL, root=demo_root)

    hass.states.async_set(DEMO_FLAG, "on")
    await hass.async_block_till_done()

    assert called_entities(calls) == ["light.demo_one"]


async def test_setup_domain_loads_a_domain_out_of_the_demo_package(
    hass, setup_domain, demo_root
):
    await setup_domain("demo", "timer", root=demo_root)

    assert hass.states.get("timer.demo_countdown") is not None


async def test_the_traces_a_run_leaves_are_what_the_reporter_reads(
    hass, setup_automation, demo_root
):
    """The one assumption the whole coverage tool rests on: that a run records its
    executed paths, its condition results and its branch choices, under a key the
    reporter can find. Pinned here so an HA upgrade that changes the trace shape
    fails loudly instead of silently reporting everything as uncovered."""
    async_mock_service(hass, "demo", "taken")
    async_mock_service(hass, "demo", "chose_first")
    async_mock_service(hass, "demo", "looped")
    await setup_automation("demo", DEMO_BRANCHES, root=demo_root)
    hass.states.async_set(DEMO_FLAG, "on")
    await hass.async_block_till_done()

    hass.bus.async_fire("demo_branches")
    await hass.async_block_till_done()

    observations = Observations()
    observations.harvest(hass.data[DATA_TRACE])
    key = f"automation.{DEMO_BRANCHES}"
    executed = observations.executed[key]

    assert observations.runs[key] == 1
    assert "action/0/if/condition/0" in executed
    assert "action/0/then/0" in executed
    assert "action/2/repeat/sequence/0" in executed

    steps, branches = enumerate_config(
        load_package("demo", DEMO_PACKAGES),
        (DEMO_PACKAGES / "demo.yaml").read_text().splitlines(),
    )
    by_path = {branch.path: branch for branch in branches}

    the_if = by_path["automation.2.action.0"]
    assert observations.taken(the_if) == ("then",)

    the_choose = by_path["automation.2.action.1"]
    assert observations.taken(the_choose) == ("0",)

    the_repeat = by_path["automation.2.action.2"]
    assert "ran" in observations.taken(the_repeat)


def test_the_mutation_env_var_is_what_applies_a_mutation(monkeypatch):
    """mutate.py sets this in the subprocess it spawns, so the branch that reads it
    never runs in an ordinary pytest process. Pinning it here because the whole
    mutation tester is silently a no-op if this wiring breaks: every mutation would
    survive, and the report would read as a suite that tests nothing."""
    # action[1] is the delay, so action[2] is the second service call
    mutation = {"package": "demo", "path": ["automation", 0, "action", 2],
                "op": "drop", "value": None}
    monkeypatch.setenv(MUTATION_ENV, json.dumps(mutation))

    config = load_package("demo", DEMO_PACKAGES)

    labels = [step.get("service") for step in config["automation"][0]["action"]]
    assert "demo.second" not in labels


def test_a_mutation_for_another_package_is_left_alone(monkeypatch):
    """The env var is set for the whole subprocess, but only one package is being
    mutated. Applying it to every package loaded would break the others."""
    mutation = {"package": "something_else", "path": ["automation", 0], "op": "drop",
                "value": None}
    monkeypatch.setenv(MUTATION_ENV, json.dumps(mutation))

    config = load_package("demo", DEMO_PACKAGES)

    assert len(config["automation"]) == 3


def test_a_half_taken_branch_marks_the_step_it_sits_on_as_partial():
    """The one thing this reporter does that a step count alone cannot: the `if` ran
    and its `then` executed, so every step touched is covered, yet the condition was
    never false and the `else` never ran. That is the shape a bug hides in."""
    observations = Observations()
    key = "automation.demo_branches"
    observations.executed[key] |= {
        "action/0", "action/0/if/condition/0", "action/0/then/0",
    }
    observations.outcomes[(key, "action/0")].add("then")
    observations.outcomes[(key, "action/0/if/condition/0")].add("true")

    report = PackageReport("demo", observations, root=DEMO_PACKAGES)

    the_if = next(b for b in report.branches if b.path == "automation.2.action.0")
    assert the_if.taken == ("then",)
    assert the_if in report.half
    # the condition under the `if` is half taken too, having only been seen true, and
    # both pin onto the same step — so the step is partial, whichever one got there last
    assert report.partial["automation.2.action.0"] in report.half
    assert report.partial_count == 1
    # the step itself ran, so a step count alone would have called this covered
    assert next(s for s in report.steps
                if s.path == "automation.2.action.0").covered
    assert "partial" in report.line_status.values()
    assert "covered" in report.line_status.values()
    assert "missed" in report.line_status.values()


def test_a_package_with_nothing_executable_scores_full_marks():
    """Dividing steps by steps when there are none. Several of my packages are only
    template sensors, so this is a real shape, not a contrived one."""
    report = PackageReport("empty", Observations(), root=DEMO_PACKAGES)

    assert report.steps == []
    assert report.percentage == 100.0


def test_a_trace_with_no_recorded_steps_is_skipped():
    """HA can store a trace object with nothing in it. Reading on would blow up."""
    observations = Observations()
    observations.harvest({"automation.x": FakeBucket(FakeTrace({}))})

    assert observations.executed == {}
    assert observations.runs == {}


def test_a_step_span_stops_at_the_key_that_follows_it():
    """A mapping key carries no line of its own — a dict reports the line of its
    first child — so a span that ran to "the line before the next node" swallowed
    the key of whatever came next, and the report painted one script's header with
    the previous script's colour. Indentation is what ends a span."""
    observations = Observations()
    observations.executed["script.demo_script"] |= {"sequence/0"}

    report = PackageReport("demo", observations, root=DEMO_PACKAGES)
    source = report.source

    def line_of(text):
        return next(i + 1 for i, line in enumerate(source) if line.strip() == text)

    # the key lines of a root, a script and an automation's own name
    for text in ("script:", "demo_script:", 'alias: "Demo Script"'):
        assert report.line_status.get(line_of(text)) is None, text

    # ... while the step beneath them is coloured
    step = next(s for s in report.steps if s.path == "script.demo_script.sequence.0")
    assert report.line_status[step.start] == "covered"
    # and the span covers the step's own continuation lines, nothing after
    assert step.end >= step.start + 1
    assert all(source[line - 1].startswith("      ")
               for line in range(step.start, step.end + 1))
