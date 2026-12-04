"""Tests for home_assistant/packages/devices.yaml: the magic mouse battery sensor."""

import pytest
from homeassistant.setup import async_setup_component

from harness import domain_config

MOUSE = "sensor.gaia_magic_mouse_battery"
WEBHOOK = "/api/webhook/gaia_magic_mouse_battery"


@pytest.fixture
async def post_reading(hass, hass_client_no_auth):
    """The real sensor, fed through its webhook the way the swiftbar plugin feeds it.

    Only the mouse sensor's block of the package's template config: the monitored
    batteries sensor beside it ticks every minute and isn't under test.
    """
    config = [
        block
        for block in domain_config("devices", "template")
        if any(
            trigger.get("webhook_id") == "gaia_magic_mouse_battery"
            for trigger in block.get("triggers", [])
        )
    ]
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "webhook", {})
    assert await async_setup_component(hass, "template", {"template": config})
    await hass.async_block_till_done()
    client = await hass_client_no_auth()

    async def _post(level, plugged_in=False):
        response = await client.post(WEBHOOK, json={"battery": level, "plugged_in": plugged_in})
        assert response.status == 200
        await hass.async_block_till_done()
        return hass.states.get(MOUSE)

    return _post


async def post_levels(post_reading, *levels):
    for level in levels:
        state = await post_reading(level)
    return state


async def test_a_reading_sets_the_level(post_reading):
    state = await post_reading(42)

    assert state.state == "42"
    assert state.attributes["unit_of_measurement"] == "%"
    assert state.attributes["device_class"] == "battery"


async def test_the_first_reading_is_its_own_drop_level_and_not_charged(post_reading):
    state = await post_reading(20)

    assert state.attributes["last_drop_level"] == 20
    assert state.attributes["charged"] is False


async def test_a_drop_moves_the_drop_level_down(post_reading):
    state = await post_levels(post_reading, 20, 19, 18)

    assert state.attributes["last_drop_level"] == 18


async def test_a_steady_reading_keeps_the_drop_level(post_reading):
    state = await post_levels(post_reading, 18, 18, 18)

    assert state.attributes["last_drop_level"] == 18
    assert state.attributes["charged"] is False


async def test_a_rise_of_less_than_10_is_not_charged(post_reading):
    state = await post_levels(post_reading, 18, 22, 27)

    assert state.attributes["last_drop_level"] == 18
    assert state.attributes["charged"] is False


async def test_a_rise_of_10_is_charged(post_reading):
    state = await post_levels(post_reading, 18, 22, 28)

    assert state.attributes["charged"] is True


async def test_charged_survives_a_steady_reading(post_reading):
    state = await post_levels(post_reading, 18, 28, 28)

    assert state.attributes["charged"] is True


async def test_the_next_drop_after_a_charge_clears_it(post_reading):
    state = await post_levels(post_reading, 18, 28, 27)

    assert state.attributes["last_drop_level"] == 27
    assert state.attributes["charged"] is False


async def test_plugged_in_is_passed_through(post_reading):
    state = await post_reading(15, plugged_in=True)

    assert state.attributes["plugged_in"] is True


async def test_plugged_in_defaults_to_false_when_the_plugin_leaves_it_out(
    hass, post_reading, hass_client_no_auth
):
    client = await hass_client_no_auth()
    await client.post(WEBHOOK, json={"battery": 15})
    await hass.async_block_till_done()

    assert hass.states.get(MOUSE).attributes["plugged_in"] is False
