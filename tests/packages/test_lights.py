"""script.fade_light in home_assistant/packages/lights.yaml."""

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
