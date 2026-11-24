# Testing your automations and scripts programmatically

## What triggered this

I'm passionate about testing: for my second stint as an intern while studying (about 27 years ago now) I wrote unit tests for 6 weeks in C. When I took my second job as a Java developer I inadvertently stepped on some toes when I asked the senior Java developer where the unit tests in the repo were (there were none). When I discovered TDD, I never looked back.

For these reasons, it kind of always bothered me that I couldn't properly and automatically test my Home Assistant automations and scripts.

A couple of months ago, I decided to programmatically hook up our smoke alarms to the alarm control panel's panic button. The smoke alarms are three Shelly Smoke 2 devices and the alarm control panel is controlled via an Olarm device and its matching integration. The Olarm integration recently gained a programmatic panic function, which made this feasible. Keep in mind that in my country it's not required and not otherwise possible to hook up a residential smoke alarm to the fire brigade. All of this comes off the back of an incident where our garage, an outbuilding, [almost burned down](https://community.home-assistant.io/t/home-assistant-saved-me-from-disaster-last-night/642024). You can read more about my smoke alarm escalation procedure here (INSERT LINK), but suffice to say this is not a process where you can really afford any bugs, and a live test isn't trivial (don't put a candle below your smoke alarm to test it) so testing is vital. It also means my approach here isn't intended for every part of your Home Assistant config – use it where it matters, because you'll need to maintain it.

Of course there are many manual ways to test certain paths and conditions, or to test templates or state changes, but that's cumbersome and error-prone. You can set up a test instance, or you can test on your live instance, and they all have pros and cons. In the end, I just want to run a test suite and know my setup hasn't regressed after some changes.

On a separate track, I discovered [Matt Flamm's testing library](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component) for HA that he created by extracting the HA test utilities from it. This caught my eye, since I'm the maintainer of the [Shairport Sync integration](https://github.com/parautenbach/hass-shairport-sync) and while it's a very simple integration, I wanted to have it covered by unit tests. The HA dev team have since released their own official version of the same thing, [pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/), alongside the 2026.11 core release. It's what I now use, but Matt's repo is the reason I attempted this.

While I was working on my smoke escalation, I was in this situation of fragmented manual tests. The next most obvious thing for me to integrate was a simulation mode: basically a special switch that would allow one to run through all the sequences, but without raising an actual panic when not desired (and no notifications to our tenant, or automatic opening of the security gate and such). This actually proved a lot harder than expected. I didn't abort this path, since it is still useful for manual testing, but one day I connected the dots that I could create a test framework for automations and scripts.

Disclaimer: Claude Code was used throughout this, both for the escalation itself and for the tests. It sped up my development considerably, even if it went off on tangents now and then, some of which were down to unclear requirements from me, changing my mind or discovering new aspects. More usefully, it raised the bar: a lot of what's below rests on knowledge that would have taken me a long time to acquire, or to even find online. It also introduced bugs of its own I had to resolve.

## Simulating the real world

Building and running simulations can be tedious. Every run involves things you set up or do manually, that are order-dependent, and can take as long as the real countdown (barring some manual manipulation of timers). And there are many runs to cover the many scenarios.

It can also be flaky: some steps might involve the companion app and a push notification fighting your phone's lock screen, causing annoying interferences. I've spent an evening chasing what looked like a bug with an automation, but it turned out to be a Live Activity that iOS didn't start.

The suppression logic (e.g. not to send a real panic) is itself code that requires testing. Every outward-facing step needs a guard that checks the simulation mode, and each of these guards is a place where the rehearsal and the real procedure can drift apart. An incorrectly implemented simulation mode flag could suppress a real dispatch.

But, it's still the only way to see a real push notification with its action buttons, so I kept it.

What the simulation mode is run against is a written [manual test plan](https://github.com/parautenbach/Home-Automation/blob/master/tests/manual_smoke_escalation.md), which is the other half of this and is covered in the smoke escalation write-up.

## Running Home Assistant inside a test

What the test library allows you to do is to start HA up inside a pytest process with nothing loaded except what you ask for. You get a real `hass` object with a real state machine, event bus and script engine, and you set up just the automation you're interested in. This allows you to execute the real automations and scripts you've built.

## What a test looks like

Take this somewhat trivial automation:

```yaml
  - alias: "Raise Panic When Smoke Escalation Expires"
    id: "4221201c-8ba5-49b4-93d2-8a035847d26f"
    initial_state: true
    trace:
      stored_traces: 20
    trigger:
      - platform: event
        event_type: timer.finished
        event_data:
          entity_id: timer.smoke_escalation
    mode: single
    action:
      # blocking: the escalation's steps and any failure land in this trace.
      - service: script.escalate_smoke_alarm
        data:
          # what this countdown was stamped as, not what the switch says now.
          test_mode: "{{ is_state('input_boolean.smoke_escalation_run_is_test', 'on') }}"
```

This is what its test looks like, where `RAISE_PANIC_ON_EXPIRY = "4221201c-8ba5-49b4-93d2-8a035847d26f"`: the countdown towards raising a panic is logically left to run out (meaning nobody called the escalation off). The test is that the escalation has to fire.

```python
async def test_panic_is_raised_when_the_countdown_expires(
    hass, load_states, setup_automation, setup_domain, settle
):
    """The real timer, the real timer.finished event, in about a millisecond."""
    await load_states("safety/smoke_escalation", exclude=["timer.smoke_escalation"])
    await setup_domain("safety", "timer")
    await setup_automation("safety", RAISE_PANIC_ON_EXPIRY)
    escalations = async_mock_service(hass, "script", "escalate_smoke_alarm")

    await hass.services.async_call(
        "timer",
        "start",
        {"entity_id": "timer.smoke_escalation", "duration": 90},
        blocking=True,
    )
    assert not escalations

    await settle(timedelta(seconds=91))

    assert len(escalations) == 1
```

The timer is real, set up from my actual HA YAML package file, and it fires a real `timer.finished` event. It's the one thing here whose behaviour over time needs checking. Mocking it would leave nothing to test. The `exclude` exists for the same reason: if you stub an entity and also set up the integration that owns the domain, HA will resolve the collision by renaming one of them to `timer.smoke_escalation_2`. Your test might then drive a different entity to the one the automation watches, and pass for the wrong reason.

In this case `script.escalate_smoke_alarm` is mocked. `async_mock_service` is provided by the HA testing library and swaps it for a recorder, so the call is logged and nothing else. I'm asserting on intent: it tried to escalate, exactly once, without reaching the alarm control panel for real to raise a real panic.

The 91 seconds pass in about a millisecond, because `settle` uses a frozen clock. There are various countdowns applicable to this smoke escalation process (this 90 second countdown and another 3 minute one), none of them costing you the true delay while testing. These are scenarios you have to sit through when testing manually (or add another manual step to manipulate a running timer).

That first line, `load_states`, is doing more than it looks. An automation reads entities it does not own, and in a bare test instance none of them exist. Each automation gets a fixture file listing every entity it reads, in the state it reads them in before anything happens (essentially the pre-conditions):

```yaml
sensor.smoke_detectors_in_alarm:
  state: "0"
  attributes:
    detectors:
      - binary_sensor.kitchen_smoke
      - binary_sensor.braai_room_smoke
      - binary_sensor.garage_smoke
    in_alarm: []
    unavailable_count: 0

timer.smoke_escalation:
  state: idle

binary_sensor.anybody_home:
  state: "off"

input_boolean.smoke_escalation_test_mode:
  state: "off"

# a button's state is the timestamp of its last press; unknown means never pressed
# since startup, which is what the escalation's "already escalated" guard reads.
button.home_user_panic:
  state: unknown
```

I think of that file as the automation's contract: everything it depends on, written down in one place. Keeping it honest is a bit of discipline, but it pays twice. Writing it forces you to notice what an automation actually reads. And the starting values matter as much as the ones a test sets later, because triggers fire on a change rather than on a value: if the fixture already says `on`, setting it to `on` in the test does nothing, and you get a test that passes because nothing happened.

Otherwise, these four helpers (defined in `conftest.py`) do nearly all the work:

- `load_states(name)` seeds the state machine from a YAML file listing every entity the automation reads, in the state it reads them in beforehand. In other words, it's a test fixture defined in YAML. Triggers are edge-triggered, so the previous state matters as much as the one you set.
- `setup_automation(package, id)` sets up exactly one automation, by its `id`, out of `home_assistant/packages/<package>.yaml`.
- `setup_domain(package, domain)` sets up a whole domain for real, as configured in a production HA instance. I use it for dependencies whose behaviour over time is part of what I'm testing, which in practice means timers.
- `settle(ahead)` moves the clock forward and lets everything it wakes up finish.

In short: stub what the automation reads, mock what it calls, and make real anything whose behaviour over time is under test.

You can see my [full suite of tests](https://github.com/parautenbach/Home-Automation/tree/master/tests) on GitHub, and [the tests for the smoke escalation](https://github.com/parautenbach/Home-Automation/blob/master/tests/packages/test_safety.py) specifically.

## Are the tests any good?

A green suite tells you your tests pass, but not that they'd notice if your config stopped meaning what you intended. The YAML can be perfectly valid and still be wrong.

So, I asked Claude to write a small mutation tester. It loads the package, breaks one thing at a time (drops a condition, drops an action, flips an `and` to an `or`, flips a state, tweaks a threshold, etc.) reruns the suite, and reports every mutation that went uncaught. Those are the survivors, and each one is either a path no test covers or config that makes no difference. The off-the-shelf tools like mutmut and cosmic-ray mutate Python source, which here is only the harness, so this custom one walks the loaded YAML instead.

What it prints is a list of what it got away with:

```
31 SURVIVED - nothing failed when this was broken:

Alert When Water Detected
    drop action[0] (service: notify.mobile_app_ceres)    automation.0.action.0

Alert When Smoke Detected
    drop then[0] (service: notify.mobile_app_ceres)      automation.1.action.0.then.0
    drop action[1] (delay:)                              automation.1.action.1
    drop action[4] (if:)                                 automation.1.action.4
    drop then[0] (service: input_boolean.turn_off)       automation.1.action.4.then.0

killed 66/97 evaluated (0 skipped as invalid)
```

It killed 62 of 97 mutations when I first ran it. I went back to the 35 survivors and two of them turned out to matter: both cancellation automations send their own notification instead of calling the shared cancel script, so each has to clear the test-run record for the simulation mode itself, and nothing checked that they did. I gained four more tests with that, so it now kills 66 of 97 and leaves 31 survivors. Eleven of those are cases where the mutation was to drop the notification calls, which I've chosen to ignore, because I learn nothing useful from it (I assumed that I'd know if I didn't receive the notifications).

It's important to remember what mutation tests set out to achieve. It shows the tests would notice a step being removed. It says nothing about whether the step is valid or correct. One real and important bug slipped past all of it: our tenant would have been told there's no need to evacuate at the same moment our own notifications said smoke was still being detected. There was a test on that path, but it just asserted the tenant had been notified without checking what they were told.

## What isn't covered

Knowing what isn't covered turned out to be measurable. Conveniently, HA writes a trace for every automation and script run, and that trace records which steps executed and how each condition evaluated, so a test can read it afterwards. Accumulate that across the suite, compare it to the steps in the YAML, and you get a coverage report much like the one coverage.py produces for Python, including branch coverage. `safety.yaml` sits at 84% of its 87 steps, with two half-taken branches and eleven uncovered steps.

### It's tests all the way down

The tooling needed its own tests. The coverage reporter is a few hundred lines of Python that maps YAML paths onto trace paths, and a bug in it produces a confident percentage rather than a red test. So there is now a small suite for the tooling itself, run against synthetic configs with no Home Assistant involved, and writing it turned up two things I had wrong about my own tool.

![The coverage index, one row per package](images/coverage-index.png)

Clicking through gives you the package itself, annotated. Green ran, red never did, and amber is the interesting one: the step ran, but not every way it can go was taken. The badges say which way is missing.

![A package page, with the YAML annotated line by line](images/coverage-annotated-branches.png)

The `if:` on line 430 is the case worth having a tool for. Its `then` has never run and its condition has only ever been false, so the notification underneath it has never been sent by any test. A green suite says nothing about that, and neither does a step count on its own: the step is right there in the file, looking like tested code.

Be careful how you read a number like that, though. For now, given what the traces record, it only counts the steps of automations and scripts, and nothing else in the package: not the template sensors, the helper definitions or the triggers. The count sensor that drives this whole escalation is a template, which the report doesn't look at. So 84% means 84% of the steps the framework is designed to count, which is useful for finding the branch I forgot, and no use at all as a measure of how well tested the thing is.

Nothing in the suite touches a real push notification, an action button, a dashboard tile or the alarm panel. It covers the logic, and how it's all wired up is still up to me to check, which is why the simulation mode stayed and why I wrote a proper manual test plan to go with it. That plan is detailed in the smoke escalation write-up (INSERT LINK) and [lives with the tests](https://github.com/parautenbach/Home-Automation/blob/master/tests/manual_smoke_escalation.md), and it's the thing that justifies all of the above: once you've seen how long a full manual pass takes, automating the logic stops looking like overkill.

## Was it worth it?

For this system, easily – and it was quite a lot of work to do. I've changed the escalation a dozen times since, including a fairly invasive refactor of how test runs are recorded, and each time I knew within seconds whether I'd broken something. It also found bugs in scenarios I'd never have thought to rehearse: a restart mid-countdown, or a second detector tripping after the first had cleared. The restart situation may seem esoteric, but with a fire you could have a server restarting, so you want to give the escalation procedure every chance to succeed and complete. Now that I had this framework in place, automating such edge cases became less of a pain and thus less likely to be ignored or skipped.

For my automation that turns the hallway light on at sunset, this testing framework is obviously not very useful. I'd know by tomorrow, and the cost is that I need to manually flip a switch, before fixing it.

The question I'd ask about anything in your own config is not how important it feels, but whether you'd find out if it quietly stopped working, and what that might cost you. Many things I'll notice just by living in the house (which also means those of you that maintain systems for others or have remote instances may find this useful, due to a lower tolerance for failures). The smoke escalation isn't something you want to gamble with.

### Stats for nerds

`safety.yaml` is about 960 lines covering 15 automations and 4 scripts. Its tests are 68 of them in a 1,335 line file, running in five and a half seconds, on top of a 140 line `conftest.py` of fixtures, a 150 line module of plain helpers and a 35 line YAML file of starting states. So there's more test code than config, which sounds bad until you remember each of those 68 tests is a scenario I'd otherwise be setting up by hand, in order, in real time.

The tooling around that has grown into its own thing: 200 lines of mutation tester, and 780 lines of coverage reporter and pytest plugin, with 650 lines of tests of their own behind them. Run the lot and it's 140 tests in nine seconds.
