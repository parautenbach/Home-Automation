# Manual tests: light fades

Covers `script.fade_light` in `home_assistant/packages/lights.yaml`. It fades a light to a target brightness over a set time, optionally applying a light profile first, along a linear or perceptual curve.

These are manual because the in-process suite uses mock lights. `packages/test_lights.py` covers the step count and timing, the curve, the profile call, a change by hand and a newer fade taking over. Run it first; these confirm how real bulbs and Scenery behave.

## How much these matter, given the unit tests

**The unit tests own the logic:** how many steps a fade takes and when each is sent, that a lit light gets its brightness sent with the profile, that only the last step turns a light off, and when a fade stops.

**What they cannot reach, which is what these scenarios are for:**

| Gap | Why a unit test cannot close it |
|---|---|
| Smoothness | Whether a bulb fades evenly through a 5 sec transition is its firmware's business |
| `supported_features` | The tests set it by hand; only the integration knows what a real light reports |
| Profile override | The mock lets an explicit brightness win; whether Scenery does is untested |
| Reporting lag | Real lights report late or rounded, which the by-hand check has to tolerate |
| The perceptual curve | Whether it looks even depends on the bulb's own dimming curve |

Run these after a deploy that changes `fade_light`, the profiles it uses, or a light it fades.

## How each scenario is written

Each has **Preconditions**, **Steps** and **Postconditions**. The examples use `light.hallway`; any light that supports transitions works the same.

**Before starting**, turn on debug logging for scripts, so each run logs its start, target, gamma, steps, spacing and lead:

```yaml
action: logger.set_level
data:
  homeassistant.components.script: debug
```

Set it back to `warning` when done.

**Invariants that must hold throughout.** If one breaks, stop and report it:

- **I1**: a light never turns off before the last step.
- **I2**: a fade never moves the light the wrong way, except where the scenario's profile sets a colour.
- **I3**: the last step reaches the target brightness.

## Scenarios

### F1: the config loaded

**Steps:** after the reload, open Settings → Entities and Developer Tools → Actions.

**Postconditions:**
- `script.ashley_light_fader` is gone, or shown as no longer provided
- `script.fade_light` has a Curve field with Linear and Perceptual

### F2: a smooth fade on a light that supports transitions

**Preconditions:** the hallway is off.

**Steps:**

```yaml
action: script.fade_light
data:
  light: light.hallway
  target_brightness_pct: 60
  transition_duration: 60
```

**Postconditions:**
- the light comes up evenly, with no visible steps or pauses
- the log shows `steps: 12, spacing: 5.0 s, lead: 5.0 s`
- the trace shows a step every 5 sec, the last one about 55 sec in
- if the log shows `lead: 0`, HA says the light doesn't support transitions: check `supported_features` in Developer Tools → States

### F3: a lit light given a profile keeps its brightness

**Preconditions:** the hallway is on at 30%.

**Steps:**

```yaml
action: script.fade_light
data:
  light: light.hallway
  initial_profile: low_tp_link_rgb
  target_brightness_pct: 60
  transition_duration: 30
```

**Postconditions:**
- no dip at the start
- the colour changes to the profile's (3333 K) while the brightness rises from 30%

This is the scenario the tests can't cover. A dip means Scenery's profile brightness won over the brightness sent with it.

### F4: a red night light given a profile turns white first

**Preconditions:** the hallway is on with `profile: night_tp_link_rgb`.

**Steps:** run the F3 action.

**Postconditions:**
- the light turns white at about 1%, then fades up to 60%

### F5: the perceptual curve

**Preconditions:** the hallway is off.

**Steps:** fade to 40% over 60 sec twice, once with `curve: linear` and once with `curve: perceptual`, turning the light off in between.

**Postconditions:**
- linear jumps up quickly and then seems to crawl
- perceptual starts slowly and looks even the whole way
- the log shows `curve: linear, gamma: 1` and `curve: perceptual, gamma: 2.2`

If the two look the same, the bulb applies its own dimming curve.

### F6: a fade to off

**Preconditions:** the hallway is on at 60%.

**Steps:** fade to 0% over 30 sec, once with `curve: linear` and once with `curve: perceptual`.

**Postconditions:**
- the light stays on until the last step, then turns off

### F7: a change by hand stops the fade

**Preconditions:** the hallway is off.

**Steps:** start a 60 sec fade to 100%. About 20 sec in, change the brightness in the app.

**Postconditions:**
- the light stays where you put it
- the trace ends with "was changed by hand"

### F8: a newer fade takes over

**Preconditions:** the hallway is off.

**Steps:** calling `script.fade_light` directly makes the Actions panel wait until the fade ends, so start both with `script.turn_on`, which returns at once. Start a 60 sec fade to 100%:

```yaml
action: script.turn_on
target:
  entity_id: script.fade_light
data:
  variables:
    light: light.hallway
    target_brightness_pct: 100
    transition_duration: 60
```

About 15 sec in, run it again with `target_brightness_pct: 0` and `transition_duration: 10`.

**Postconditions:**
- the light goes straight down to off, with no flicker between the two fades
- the first run's trace ends with "A newer fade started on light.hallway"

## In daily use

After a deploy, watch the next run of each routine that fades a light:

- the bedlamp's 60 sec fade with `low_bedlamp` (`home.yaml`)
- Julia's 120 sec hallway fade (`lights.yaml`)
- Pieter's bedside fade (`lights.yaml`)

## Things this plan cannot cover

- **Lights that don't support transitions.** These get a step every 0.5 sec. F2 shows whether a light is one; if it is, watch it for steps the same way.
- **A newer fade that starts while the older one is sending a step.** The older fade only hears the newer one while it waits between steps, so it misses it and carries on, and the newer fade stops with "was changed by hand". The window is the length of one call, about 10–500 ms in every 5 sec, so it's rare and left as is. If F8 shows this, start the newer fade again.
- **A restart mid-fade.** The script stops and the light stays where it was. Nothing resumes it.
