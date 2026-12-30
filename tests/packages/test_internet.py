"""Tests for home_assistant/packages/internet.yaml: the remote access sensor."""

from datetime import timedelta
from urllib.parse import quote

import pytest
from homeassistant.setup import async_setup_component

from harness import domain_config

REMOTE_ACCESS = "binary_sensor.remote_access"
WEBHOOK_ID = "<remote_access_webhook_id>"


@pytest.fixture
async def call(hass, hass_client_no_auth, settle):
    """The real sensor, called through its webhook the way uptimerobot calls it."""
    config = [
        block
        for block in domain_config("internet", "template")
        if any(trigger.get("webhook_id") == WEBHOOK_ID for trigger in block.get("triggers", []))
    ]
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "webhook", {})
    assert await async_setup_component(hass, "template", {"template": config})
    await hass.async_block_till_done()
    client = await hass_client_no_auth()

    async def _call(method="HEAD"):
        response = await client.request(method, f"/api/webhook/{quote(WEBHOOK_ID)}")
        await hass.async_block_till_done()
        return response.status

    yield _call
    # let the countdown to off finish, as a timer left running fails the test
    await settle(timedelta(minutes=8))


async def test_a_call_turns_it_on(hass, call):
    assert await call() == 200

    state = hass.states.get(REMOTE_ACCESS)
    assert state.state == "on"
    assert state.attributes["last_check"]


async def test_calls_on_schedule_keep_it_on(hass, call, settle):
    await call()
    first = hass.states.get(REMOTE_ACCESS).attributes["last_check"]
    await settle(timedelta(minutes=5))
    await call()
    await settle(timedelta(minutes=6))

    state = hass.states.get(REMOTE_ACCESS)
    assert state.state == "on"
    assert state.attributes["last_check"] != first


async def test_a_missed_call_turns_it_off_until_the_next(hass, call, settle):
    await call()
    await settle(timedelta(minutes=7, seconds=1))
    assert hass.states.get(REMOTE_ACCESS).state == "off"

    await call()
    assert hass.states.get(REMOTE_ACCESS).state == "on"


async def test_other_methods_are_refused(hass, call):
    assert await call("GET") == 405
    assert await call("POST") == 405
    assert hass.states.get(REMOTE_ACCESS).state != "on"
