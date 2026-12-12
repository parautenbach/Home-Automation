"""Tests for home_assistant/packages/home.yaml: the bedlamp sleep timer and the mouse reminder."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_mock_service

SLEEP_TIMER = "5cbc04a8-9390-4cff-8209-91b553b693e1"
TIMER = "timer.bedroom_bedlamp_timer"


@pytest.fixture
async def asleep_and_still(hass, freezer, setup_domain, setup_automation):
    """Asleep under her night light, no motion for well over 10 min."""
    hass.states.async_set("input_boolean.baby_sleep_mode", "on")
    hass.states.async_set("binary_sensor.baby_monitor_motion_alarm", "off")
    hass.states.async_set("binary_sensor.nursery_lit", "off")
    hass.states.async_set("light.bedroom_bedlamp", "on", {"brightness": 3})
    hass.states.async_set("input_boolean.child_keep_night_light", "on")
    freezer.move_to(dt_util.utcnow() + timedelta(hours=1))
    await setup_domain("lights", "timer")
    await setup_automation("home", SLEEP_TIMER)
    yield
    # its now() trigger re-renders every minute, and a running timer would outlive the test too
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": "all"}, blocking=True
    )
    await hass.services.async_call("timer", "cancel", {"entity_id": TIMER}, blocking=True)


async def lamp_brightens(hass, phase):
    hass.states.async_set("sensor.child_sleep_phase", phase)
    hass.states.async_set("binary_sensor.nursery_lit", "on")
    await hass.async_block_till_done()


async def test_the_wake_up_light_is_left_on(hass, asleep_and_still):
    await lamp_brightens(hass, "wake_up")
    assert hass.states.get(TIMER).state == "idle"


async def test_a_lamp_lit_in_the_night_is_dimmed(hass, asleep_and_still):
    await lamp_brightens(hass, "sleep")
    assert hass.states.get(TIMER).state == "active"
    assert hass.states.get(TIMER).attributes["duration"] == "0:10:00"


async def test_a_pulse_while_asleep_keeps_the_wait(hass, asleep_and_still):
    hass.states.async_set("sensor.nursery_motion_bursts", "0")
    await lamp_brightens(hass, "sleep")
    hass.states.async_set("sensor.nursery_motion_bursts", "1")
    hass.states.async_set("binary_sensor.baby_monitor_motion_alarm", "on")
    await hass.async_block_till_done()
    assert hass.states.get(TIMER).state == "active"


async def test_frequent_movement_ends_the_wait(hass, asleep_and_still):
    hass.states.async_set("sensor.nursery_motion_bursts", "3")
    await lamp_brightens(hass, "sleep")
    hass.states.async_set("binary_sensor.baby_monitor_motion_alarm", "on")
    hass.states.async_set("sensor.nursery_motion_bursts", "4")
    await hass.async_block_till_done()
    assert hass.states.get(TIMER).state == "idle"


async def test_sustained_movement_ends_the_wait(hass, settle, asleep_and_still):
    hass.states.async_set("sensor.nursery_motion_bursts", "0")
    await lamp_brightens(hass, "sleep")
    hass.states.async_set("binary_sensor.baby_monitor_motion_alarm", "on")
    await hass.async_block_till_done()
    assert hass.states.get(TIMER).state == "active"
    await settle(timedelta(minutes=5, seconds=1))
    assert hass.states.get(TIMER).state == "idle"


# ---------------------------------------------------------------------------
# "Remind To Charge The Magic Mouse" — a critical alert when gaia locks or sleeps
# ---------------------------------------------------------------------------

MOUSE_REMINDER = "8c8392cb-1a4c-468c-b9ad-8ce4d8abb128"
GAIA = "binary_sensor.gaia_active"
MOUSE = "sensor.gaia_magic_mouse_battery"
GAIA_IDLE = {
    "Fast User Switched": False,
    "Idle": False,
    "Locked": False,
    "Screen Off": False,
    "Screensaver": False,
    "Sleeping": False,
    "Terminating": False,
}


@pytest.fixture
async def mouse_alerts(hass, freezer, load_states, setup_automation):
    """The reminder against its fixture at 14:00 in cape town, with the phone mocked."""
    await hass.config.async_set_time_zone("Africa/Johannesburg")
    hass.config.latitude = -33.92
    hass.config.longitude = 18.42
    freezer.move_to(datetime(2026, 12, 4, 14, 0, tzinfo=ZoneInfo("Africa/Johannesburg")))
    await load_states("home/mouse_reminder")
    await setup_automation("home", MOUSE_REMINDER)
    return async_mock_service(hass, "notify", "mobile_app_ceres")


async def set_gaia(hass, **flags):
    """Gaia's active sensor with the given attributes set, e.g. Locked=True."""
    attributes = GAIA_IDLE | {name.replace("_", " "): value for name, value in flags.items()}
    state = "off" if any(attributes.values()) else "on"
    hass.states.async_set(GAIA, state, attributes)
    await hass.async_block_till_done()


async def report_mouse(hass, level, **attributes):
    """A reading from the swiftbar plugin, as the sensor would show it."""
    defaults = {"last_drop_level": level, "charged": False, "plugged_in": False}
    hass.states.async_set(MOUSE, str(level), defaults | attributes)
    await hass.async_block_till_done()


async def test_locking_with_a_low_mouse_sends_a_critical_alert(hass, mouse_alerts):
    await set_gaia(hass, Locked=True)

    assert len(mouse_alerts) == 1
    assert mouse_alerts[0].data["title"] == "🪫 Gaia: Mouse 15%"
    assert "15%" in mouse_alerts[0].data["message"]
    assert mouse_alerts[0].data["data"]["push"]["sound"]["critical"] == 1


async def test_locking_then_screens_off_then_sleep_alerts_once(hass, mouse_alerts):
    await set_gaia(hass, Locked=True)
    await set_gaia(hass, Locked=True, Screen_Off=True)
    await set_gaia(hass, Locked=True, Screen_Off=True, Sleeping=True)

    assert len(mouse_alerts) == 1


async def test_sleeping_without_locking_alerts(hass, mouse_alerts):
    await set_gaia(hass, Sleeping=True)

    assert len(mouse_alerts) == 1


async def test_going_idle_alone_does_not_alert(hass, mouse_alerts):
    await set_gaia(hass, Idle=True)

    assert not mouse_alerts


async def test_a_mouse_at_30_percent_does_not_alert(hass, mouse_alerts):
    await report_mouse(hass, 30)

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_a_stale_reading_does_not_alert(hass, mouse_alerts, settle):
    """The mouse is off or disconnected, so the plugin stopped reporting."""
    await settle(timedelta(minutes=2, seconds=1))

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_a_mouse_plugged_in_does_not_alert(hass, mouse_alerts):
    await report_mouse(hass, 15, plugged_in=True)

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_a_mouse_charged_since_its_last_drop_does_not_alert(hass, mouse_alerts):
    await report_mouse(hass, 25, last_drop_level=15, charged=True)

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_the_lamp_off_at_night_does_not_alert(hass, mouse_alerts, freezer):
    """Everybody's in bed, so a reboot after an update mustn't wake anyone."""
    freezer.move_to(datetime(2026, 12, 4, 23, 0, tzinfo=ZoneInfo("Africa/Johannesburg")))
    hass.states.async_set("light.living_room_lamp", "off")
    await report_mouse(hass, 15)

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_the_lamp_off_before_dawn_does_not_alert(hass, mouse_alerts, freezer):
    freezer.move_to(datetime(2026, 12, 5, 3, 0, tzinfo=ZoneInfo("Africa/Johannesburg")))
    hass.states.async_set("light.living_room_lamp", "off")
    await report_mouse(hass, 15)

    await set_gaia(hass, Locked=True)

    assert not mouse_alerts


async def test_the_lamp_off_by_day_still_alerts(hass, mouse_alerts):
    hass.states.async_set("light.living_room_lamp", "off")
    await hass.async_block_till_done()

    await set_gaia(hass, Locked=True)

    assert len(mouse_alerts) == 1


async def test_a_quick_unlock_and_lock_does_not_alert_again(hass, mouse_alerts, settle):
    await set_gaia(hass, Locked=True)
    await set_gaia(hass)
    await settle(timedelta(minutes=5))
    await report_mouse(hass, 15)

    await set_gaia(hass, Locked=True)

    assert len(mouse_alerts) == 1


async def test_locking_again_after_the_cooldown_alerts_again(hass, mouse_alerts, settle):
    await set_gaia(hass, Locked=True)
    await set_gaia(hass)
    await settle(timedelta(minutes=15, seconds=1))
    await report_mouse(hass, 15)

    await set_gaia(hass, Locked=True)

    assert len(mouse_alerts) == 2


async def test_a_skipped_lock_does_not_start_the_cooldown(hass, mouse_alerts):
    """Only a sent alert counts, so plugging in and unplugging again isn't penalised."""
    await report_mouse(hass, 15, plugged_in=True)
    await set_gaia(hass, Locked=True)
    await set_gaia(hass)
    await report_mouse(hass, 15)

    await set_gaia(hass, Locked=True)

    assert len(mouse_alerts) == 1
