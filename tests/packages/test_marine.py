"""Tests for home_assistant/packages/marine.yaml: the beach webcam problem sensor."""

import pytest
from homeassistant.setup import async_setup_component

from harness import domain_config

PROBLEM = "binary_sensor.strand_beach_webcam_problem"
WEBHOOK = "/api/webhook/strand_beach_webcam_capture"
BOT = "ERROR: [youtube] abc: Sign in to confirm you’re not a bot."

OK = ("ok", "")
NO_STREAM = ("no_stream", "No live stream found.")
BOT_DETECTED = ("bot_detected", BOT)


@pytest.fixture
async def report(hass, hass_client_no_auth):
    """The real sensor, fed through the webhook the way the capture script feeds it."""
    config = [
        block
        for block in domain_config("marine", "template")
        if any(
            trigger.get("webhook_id") == "strand_beach_webcam_capture"
            for trigger in block.get("triggers", [])
        )
    ]
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "webhook", {})
    assert await async_setup_component(hass, "template", {"template": config})
    await hass.async_block_till_done()
    client = await hass_client_no_auth()

    async def _report(*runs):
        for status, reason in runs:
            response = await client.post(WEBHOOK, data={"status": status, "reason": reason})
            assert response.status == 200
            await hass.async_block_till_done()
        return hass.states.get(PROBLEM)

    return _report


async def test_a_good_run_is_no_problem(report):
    state = await report(OK)

    assert state.state == "off"
    assert state.attributes["device_class"] == "problem"
    assert state.attributes["failures"] == 0


async def test_bot_detection_is_a_problem_with_its_reason(report):
    state = await report(OK, BOT_DETECTED)

    assert state.state == "on"
    assert state.attributes["status"] == "bot_detected"
    assert state.attributes["reason"] == BOT


async def test_failures_count_runs_in_a_row(report):
    state = await report(NO_STREAM, BOT_DETECTED, NO_STREAM)

    assert state.attributes["failures"] == 3


async def test_a_good_run_resets_the_count(report):
    state = await report(NO_STREAM, NO_STREAM, OK)

    assert state.state == "off"
    assert state.attributes["failures"] == 0
    assert state.attributes["reason"] == ""
