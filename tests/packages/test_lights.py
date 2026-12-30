"""script.fade_light and the morning lights in home_assistant/packages/lights.yaml."""

from datetime import timedelta

import pytest
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    async_fire_time_changed,
    async_mock_service,
)

from harness import start_running

LIGHT = "light.hallway"
OTHER_LIGHT = "light.foyer"


@pytest.fixture
async def scripts(hass, setup_domain):
    await setup_domain("lights", "script")
    async_mock_service(hass, "system_log", "write")


@pytest.fixture
def turn_ons(hass, scripts):
    """A light that applies every call at once, and logs it."""
    calls = []

    @callback
    def turn_on(call):
        calls.append(call)
        brightness = call.data["brightness"]
        for entity_id in call.data["entity_id"]:
            if brightness:
                hass.states.async_set(entity_id, "on", {"brightness": brightness})
            else:
                hass.states.async_set(entity_id, "off")

    hass.services.async_register("light", "turn_on", turn_on)
    return calls


@pytest.fixture
def frozen_turn_ons(hass, scripts):
    """A light whose state never moves, like one that is on/off-only or unavailable."""
    return async_mock_service(hass, "light", "turn_on")


def start_fade(hass, target_pct, duration, light=LIGHT):
    return hass.async_create_task(
        hass.services.async_call(
            "script",
            "fade_light",
            {
                "light": light,
                "target_brightness_pct": target_pct,
                "transition_duration": duration,
            },
            blocking=True,
        )
    )


async def run_until(hass, freezer, done, max_ticks=1000):
    """Tick the clock a second at a time until `done()`."""
    for _ in range(max_ticks):
        await start_running()
        if done():
            return
        freezer.tick(timedelta(seconds=1))
        async_fire_time_changed(hass)
    pytest.fail(f"fade still running after {max_ticks} ticks")


async def fade(hass, freezer, target_pct, duration):
    """Run a whole fade and return how many seconds it took."""
    started = dt_util.utcnow()
    call = start_fade(hass, target_pct, duration)
    await run_until(hass, freezer, call.done)
    await call
    return (dt_util.utcnow() - started).total_seconds()


def for_light(calls, light=LIGHT):
    return [call for call in calls if light in call.data["entity_id"]]


async def test_fading_off_over_60_s_takes_60_s(hass, freezer, turn_ons):
    """60% over 60 s used to round to 1% every 500 ms and finish in 30 s."""
    hass.states.async_set(LIGHT, "on", {"brightness": 153})

    seconds = await fade(hass, freezer, target_pct=0, duration=60)

    assert abs(seconds - 60) <= 2
    brightness = [call.data["brightness"] for call in turn_ons]
    assert len(brightness) == 120
    assert brightness[-1] == 0
    assert brightness == sorted(brightness, reverse=True)
    assert hass.states.get(LIGHT).state == "off"


async def test_fading_up_from_off_ends_exactly_on_target(hass, freezer, turn_ons):
    hass.states.async_set(LIGHT, "off")

    seconds = await fade(hass, freezer, target_pct=60, duration=120)

    assert abs(seconds - 120) <= 2
    # 153 units over 120 s fits under the two-a-second cap
    assert len(turn_ons) == 153
    assert hass.states.get(LIGHT).attributes["brightness"] == 153


async def test_a_light_that_never_reports_brightness_still_ends(
    hass, freezer, frozen_turn_ons
):
    """An on/off-only or unavailable light used to loop at 2 Hz forever.

    It also stands in for a light whose state reports late: it never leaves the
    start of the path, so it must not look like a manual change.
    """
    hass.states.async_set(LIGHT, "unavailable")

    await fade(hass, freezer, target_pct=80, duration=10)

    assert len(frozen_turn_ons) == 20


@pytest.mark.parametrize(
    ("start", "target_pct", "by_hand"),
    [
        pytest.param(0, 100, ("off", {}), id="turned-off-while-fading-up"),
        pytest.param(200, 0, ("on", {"brightness": 255}), id="turned-up-while-fading-down"),
        pytest.param(0, 100, ("on", {"brightness": 255}), id="turned-up-while-fading-up"),
    ],
)
async def test_a_change_by_hand_stops_the_fade(
    hass, freezer, turn_ons, start, target_pct, by_hand
):
    hass.states.async_set(LIGHT, "on" if start else "off", {"brightness": start or None})
    call = start_fade(hass, target_pct, 20)
    await run_until(hass, freezer, lambda: len(turn_ons) >= 5)

    hass.states.async_set(LIGHT, *by_hand)
    await run_until(hass, freezer, call.done)
    await call

    assert len(turn_ons) <= 6
    assert hass.states.get(LIGHT).state == by_hand[0]


async def test_a_newer_fade_on_the_same_light_takes_over(hass, freezer, turn_ons):
    hass.states.async_set(LIGHT, "off")
    hass.states.async_set(OTHER_LIGHT, "off")
    first = start_fade(hass, 100, 30)
    other = start_fade(hass, 100, 30, light=OTHER_LIGHT)
    await run_until(hass, freezer, lambda: len(for_light(turn_ons)) >= 10)

    second = start_fade(hass, 0, 10)
    await run_until(hass, freezer, lambda: first.done() and second.done())
    await first
    await second

    assert hass.states.get(LIGHT).state == "off"
    # the first fade stopped instead of fighting the second
    brightness = [call.data["brightness"] for call in for_light(turn_ons)]
    peak = brightness.index(max(brightness))
    assert brightness[peak:] == sorted(brightness[peak:], reverse=True)

    # a fade on another light isn't touched
    await run_until(hass, freezer, other.done)
    await other
    assert hass.states.get(OTHER_LIGHT).attributes["brightness"] == 255


@pytest.mark.parametrize("start", [153, 255, 200, 77])
async def test_a_perceptual_fade_to_off_ends_off(hass, freezer, turn_ons, start):
    """Rounding left the last level just below 0, and 2.2 as its power made it complex."""
    hass.states.async_set(LIGHT, "on", {"brightness": start, "supported_features": 32})
    call = hass.async_create_task(
        hass.services.async_call(
            "script",
            "fade_light",
            {
                "light": LIGHT,
                "target_brightness_pct": 0,
                "transition_duration": 30,
                "curve": "perceptual",
            },
            blocking=True,
        )
    )
    await run_until(hass, freezer, call.done)
    await call

    brightness = [call.data["brightness"] for call in turn_ons]
    assert brightness == sorted(brightness, reverse=True)
    assert 0 not in brightness[:-1]
    assert hass.states.get(LIGHT).state == "off"


async def test_a_light_that_supports_transitions_gets_a_step_every_5_s(
    hass, freezer, turn_ons
):
    hass.states.async_set(LIGHT, "on", {"brightness": 25, "supported_features": 32})
    started = dt_util.utcnow()
    sent = []
    hass.bus.async_listen(
        "call_service",
        lambda event: sent.append(event.time_fired) if event.data["service"] == "turn_on" else None,
    )
    call = start_fade(hass, 60, 60)
    await run_until(hass, freezer, call.done)
    await call

    # each step is sent a step early with a transition as long as the step
    assert [call.data["transition"] for call in turn_ons] == [5] * 12
    assert turn_ons[-1].data["brightness"] == 153
    # timed from the start, so the clock's 1 s ticks don't add up
    assert [(b - a).total_seconds() for a, b in zip(sent[1:], sent[2:])] == [5] * 10
    assert abs((sent[-1] - started).total_seconds() - 55) <= 1


async def test_a_lit_light_keeps_its_brightness_when_given_a_profile(
    hass, freezer, turn_ons
):
    """A profile used to snap a light at 30% down to 1% before it faded back up."""
    hass.states.async_set(LIGHT, "on", {"brightness": 77})
    call = hass.async_create_task(
        hass.services.async_call(
            "script",
            "fade_light",
            {
                "light": LIGHT,
                "initial_profile": "low_tp_link_rgb",
                "target_brightness_pct": 60,
                "transition_duration": 10,
            },
            blocking=True,
        )
    )
    await run_until(hass, freezer, call.done)
    await call

    assert turn_ons[0].data["profile"] == "low_tp_link_rgb"
    brightness = [call.data["brightness"] for call in turn_ons]
    assert brightness[0] == 77
    assert brightness == sorted(brightness)
    assert brightness[-1] == 153


MORNING_ROUTINE ="5486f6f9-da52-4cf0-8a23-e54f40a80721"
HALLWAY_FOR_JULIA = "510b85e2-2d20-4401-9087-33903943854f"
NORMAL_LIGHTS = "36373097-6fba-45ae-9888-d88b668b997d"
TIMER_EXPIRES = "23c86717-220f-4d56-b67c-d19e2f171836"
KITCHEN = "light.kitchen_counter"
SCULLERY = "light.scullery_counter"
PIETER = "light.pieter_bedside"
ROUVE = "light.rouve_bedside"
# the brightness of the profiles these automations use
PROFILES = {"low_shelly_duo": 3, "low_tp_link_rgb": 3}
BED_LAMP_TARGET = 102
CEILING_TARGET = 153


@pytest.fixture
async def morning(hass, freezer, scripts, setup_domain, setup_automation):
    """Both automations with both wake-up times at 06:15, and a log of each light's brightness."""
    levels = {}
    profiles = {}

    @callback
    def turn_off(call):
        entity_ids = call.data["entity_id"]
        for entity_id in [entity_ids] if isinstance(entity_ids, str) else entity_ids:
            hass.states.async_set(entity_id, "off")
            levels.setdefault(entity_id, []).append(0)

    @callback
    def turn_on(call):
        # a snap to a normal profile isn't in PROFILES, so it fails here
        brightness = call.data.get("brightness") or PROFILES[call.data["profile"]]
        for entity_id in call.data["entity_id"]:
            hass.states.async_set(entity_id, "on", {"brightness": brightness})
            levels.setdefault(entity_id, []).append(brightness)
            if "profile" in call.data:
                # how many levels were set before this one
                profiles.setdefault(entity_id, []).append(
                    (len(levels[entity_id]) - 1, call.data["profile"])
                )

    async def _run(
        lights=None, sleep_mode="on", julia="06:15:00", seconds=240, timers=(), extra=()
    ):
        hass.services.async_register("light", "turn_on", turn_on)
        hass.services.async_register("light", "turn_off", turn_off)
        await setup_domain("lights", "timer")
        async_mock_service(hass, "scene", "turn_on")
        for entity_id in (PIETER, ROUVE, LIGHT, OTHER_LIGHT):
            brightness = (lights or {}).get(entity_id, 0)
            hass.states.async_set(
                entity_id, "on" if brightness else "off", {"brightness": brightness or None}
            )
        for name, at in (("wake_up_time", "06:15:00"), ("baby_wake_up_time", julia)):
            hour, minute, second = map(int, at.split(":"))
            hass.states.async_set(
                f"input_datetime.{name}",
                at,
                # the time trigger reads these rather than the state
                {
                    "has_date": False,
                    "has_time": True,
                    "hour": hour,
                    "minute": minute,
                    "second": second,
                },
            )
        hass.states.async_set("binary_sensor.wake_up_routine_day", "on")
        hass.states.async_set("input_boolean.skip_next_wake_up_time", "off")
        hass.states.async_set("input_boolean.baby_sleep_mode", sleep_mode)
        before = dt_util.now().replace(hour=6, minute=14, second=58, microsecond=0)
        freezer.move_to(before + timedelta(days=1))
        await setup_automation(
            "lights", MORNING_ROUTINE, HALLWAY_FOR_JULIA, TIMER_EXPIRES, *extra
        )
        for light in timers:
            await start_timer(light)
        await tick(seconds)
        return levels

    async def start_timer(light):
        await hass.services.async_call(
            "timer",
            "start",
            {"entity_id": light.replace("light.", "timer.") + "_timer"},
            blocking=True,
        )

    async def tick(seconds):
        for _ in range(seconds):
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass)
            for _ in range(5):
                await start_running()

    _run.tick = tick
    _run.start_timer = start_timer
    _run.profiles = profiles
    yield _run
    # their time triggers re-arm for the next day, which counts as a leftover timer
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": "all"}, blocking=True
    )


def assert_faded_in(levels, target):
    assert levels[0] == 3
    assert levels[-1] == target
    assert levels == sorted(levels)
    assert max(b - a for a, b in zip(levels, levels[1:])) <= 5


async def test_every_light_fades_in_when_both_wake_up_times_are_the_same(morning):
    """The hallway coming on for Julia used to make the bed lamps skip their fade."""
    levels = await morning()

    assert_faded_in(levels[PIETER], BED_LAMP_TARGET)
    assert_faded_in(levels[ROUVE], BED_LAMP_TARGET)
    assert_faded_in(levels[LIGHT], CEILING_TARGET)
    assert_faded_in(levels[OTHER_LIGHT], CEILING_TARGET)


async def test_lights_already_on_dont_stop_the_others_fading_in(morning):
    levels = await morning(
        {PIETER: BED_LAMP_TARGET, LIGHT: CEILING_TARGET, OTHER_LIGHT: CEILING_TARGET}
    )

    assert_faded_in(levels[ROUVE], BED_LAMP_TARGET)
    # already at their targets, so they never dip
    assert set(levels[PIETER]) == {BED_LAMP_TARGET}
    assert set(levels[LIGHT]) == {CEILING_TARGET}
    assert set(levels[OTHER_LIGHT]) == {CEILING_TARGET}


async def test_the_hallway_stays_off_until_julias_later_wake_up_time(morning):
    levels = await morning(julia="07:00:00")

    assert_faded_in(levels[PIETER], BED_LAMP_TARGET)
    assert LIGHT not in levels


async def test_the_hallway_fades_in_quickly_when_julia_is_up_early(hass, morning):
    levels = await morning(julia="07:00:00")

    hass.states.async_set("input_boolean.baby_sleep_mode", "off")
    await morning.tick(12)

    assert levels[LIGHT][0] == 3
    assert levels[LIGHT][-1] == CEILING_TARGET
    assert len(levels[LIGHT]) > 2


NIGHT_LIGHT = 3


async def test_a_running_night_light_timer_doesnt_stop_the_morning_lights(morning):
    """Motion shortly before 06:15 used to switch the foyer off again during its fade."""
    night_lights = (OTHER_LIGHT, KITCHEN, SCULLERY, LIGHT)
    levels = await morning(
        {light: NIGHT_LIGHT for light in night_lights},
        sleep_mode="off",
        julia="07:00:00",
        timers=night_lights,
    )

    assert_faded_in(levels[OTHER_LIGHT], CEILING_TARGET)
    assert_faded_in(levels[LIGHT], CEILING_TARGET)
    # the scene is mocked, so nothing touches these unless their timers run out
    assert KITCHEN not in levels
    assert SCULLERY not in levels


async def test_the_hallway_timer_doesnt_stop_julias_fade(morning):
    levels = await morning({LIGHT: NIGHT_LIGHT}, timers=(LIGHT,))

    assert_faded_in(levels[LIGHT], CEILING_TARGET)


async def test_the_hallway_night_light_still_goes_off_while_julia_sleeps(morning):
    levels = await morning({LIGHT: NIGHT_LIGHT}, julia="07:00:00", timers=(LIGHT,))

    assert levels[LIGHT] == [0]


async def test_a_red_night_light_turns_white_before_it_fades(morning):
    await morning({LIGHT: NIGHT_LIGHT, OTHER_LIGHT: NIGHT_LIGHT})

    # the white profile is the very first thing either light gets
    assert morning.profiles[LIGHT] == [(0, "low_tp_link_rgb")]
    assert morning.profiles[OTHER_LIGHT] == [(0, "low_tp_link_rgb")]


async def test_a_running_timer_doesnt_stop_the_normal_lights(hass, morning, monkeypatch):
    # this automation snaps the hallway to its normal profile on purpose
    monkeypatch.setitem(PROFILES, "normal_tp_link_rgb", CEILING_TARGET)
    levels = await morning(julia="07:00:00", extra=(NORMAL_LIGHTS,))
    night_lights = (KITCHEN, SCULLERY, LIGHT)
    for light in night_lights:
        hass.states.async_set(light, "on", {"brightness": NIGHT_LIGHT})
        await morning.start_timer(light)

    await hass.services.async_call(
        "automation",
        "trigger",
        {"entity_id": "automation.normal_lights_on_while_home", "skip_condition": True},
    )
    await morning.tick(200)

    assert levels[LIGHT] == [CEILING_TARGET]
    assert KITCHEN not in levels
    assert SCULLERY not in levels
