"""Helpers for driving a Home Assistant instance in tests.

Pure functions only — anything that needs a live `hass` is a fixture in
conftest.py. Importable from any test module because pytest.ini puts `tests/`
on the path.
"""

import asyncio
import json
import os
from pathlib import Path

from homeassistant.util.yaml import load_yaml

# Set by tests/mutate.py to break one piece of config on purpose, so it can check
# that some test notices. Unset in a normal run.
MUTATION_ENV = "HA_MUTATE"

# The two roots whose config is behavioural: everything else in a package is
# entities, whose templates need their own operators.
ROOTS = ("automation", "script")

# Lists whose elements are steps — the unit mutate.py breaks and yaml_coverage.py
# counts. Shared so both tools label the same node the same way.
STEP_KEYS = ("condition", "action", "sequence", "then", "else", "default")

# HA accepts both spellings and some packages are part-migrated to the plural one,
# so both have to be walked or those blocks are silently skipped.
PLURAL_STEP_KEYS = {"actions": "action", "conditions": "condition"}

TESTS_ROOT = Path(__file__).resolve().parent
REPO_ROOT = TESTS_ROOT.parent
PACKAGES = REPO_ROOT / "home_assistant" / "packages"
# The framework's own tests resolve against this instead, so they stand on a
# package that ships with the tooling rather than on my config.
DEMO_PACKAGES = TESTS_ROOT / "fixtures" / "framework" / "packages"
FIXTURES = TESTS_ROOT / "fixtures"
CUSTOM_TEMPLATES = REPO_ROOT / "home_assistant" / "custom_templates"


class PlaceholderSecrets:
    """Every `!secret` reads as its own name, so no test depends on the real secrets.yaml."""

    def get(self, requester_path, secret):
        return f"<{secret}>"


def load_package(name, root=None):
    """Load a package file. `name` is the bare stem, e.g. "safety".

    The single place config enters the tests, so it is also where a mutation is
    applied — both `find_automation` and `domain_config` read through here.
    """
    config = load_yaml(str((root or PACKAGES) / f"{name}.yaml"), PlaceholderSecrets())
    mutation = os.environ.get(MUTATION_ENV)
    if mutation:
        mutation = json.loads(mutation)
        if mutation["package"] == name:
            apply_mutation(config, mutation)
    return config


def apply_mutation(config, mutation):
    """Break one node of a loaded package, in place.

    `path` is a list of dict keys and list indices leading to the node. `drop`
    removes it; `set` replaces it with `value`.
    """
    node = config
    for key in mutation["path"][:-1]:
        node = node[key]
    last = mutation["path"][-1]
    if mutation["op"] == "drop":
        del node[last]
    elif mutation["op"] == "set":
        node[last] = mutation["value"]
    else:
        raise ValueError(f"unknown mutation op {mutation['op']!r}")


def domain_config(package, domain, root=None):
    """The raw config for one domain out of a package, as HA would see it."""
    return load_package(package, root).get(domain)


def find_automation(package, automation_id, root=None):
    """Pull a single automation out of a package by its stable id."""
    for automation in load_package(package, root).get("automation", []):
        if automation.get("id") == automation_id:
            return automation
    raise LookupError(f"no automation with id {automation_id!r} in {package}.yaml")


def called_entities(calls):
    """Every entity_id these calls were aimed at, flattened, in call order.

    A service call's entity_id may be a bare string or a list depending on how the
    caller wrote the target, so accept either and always hand back flat ids.
    """
    entities = []
    for call in calls:
        target = call.data.get("entity_id", [])
        entities.extend([target] if isinstance(target, str) else target)
    return entities


async def start_running():
    """Yield far enough for a run to begin and reach its first delay.

    Deliberately not async_block_till_done(): that waits for the run to *finish*,
    and one parked in a delay under a frozen clock never will. The clock has to be
    moved to release it — but only once it is actually waiting on the clock, or the
    time change fires before the delay is registered and nothing wakes up.
    """
    for _ in range(3):
        await asyncio.sleep(0)


def step_key(key):
    """The singular step key for `key`, or None if `key` is not a step list."""
    singular = PLURAL_STEP_KEYS.get(key, key)
    return singular if singular in STEP_KEYS else None


def describe_step(step):
    """A short label for a step, for a report."""
    if isinstance(step, dict):
        for key in ("service", "action", "alias", "condition", "stop"):
            if isinstance(step.get(key), str):
                return f"{key}: {step[key]}"
        # blocks whose value is a dict or list, so there is no string to quote
        for key in ("repeat", "variables", "if", "choose", "parallel", "delay",
                    "wait_template", "wait_for_trigger", "event"):
            if key in step:
                return f"{key}:"
        return "+".join(list(step)[:3])
    return str(step)[:40]


def owner_of(path, config):
    """Which automation or script a config path sits in, for a report."""
    if path[0] == "automation" and len(path) > 1:
        entry = config["automation"][path[1]]
        return entry.get("alias", entry.get("id", "?"))
    if path[0] == "script" and len(path) > 1:
        return f"script.{path[1]}"
    return path[0]
