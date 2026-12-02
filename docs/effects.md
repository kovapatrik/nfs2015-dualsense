# Trigger and rumble effects: how they work and why

The add-on reads the car data described in [memory-map.md](memory-map.md) about 60 times a
second and turns it into DualSense trigger effects and rumble. This page explains each effect
and the reasoning behind it, including approaches that were tried and dropped. Setting names in
`code font` are keys in [`../config/NFSDualSenseTriggers.ini`](../config/NFSDualSenseTriggers.ini).

The design follows racing games with built-in DualSense support (Gran Turismo 7, the F1 games)
and two open-source Forza telemetry mods (ForzaDualSense, HorizonHaptics).

## Principles

1. **Resistance, not vibration, for continuous states.** Wheelspin and wheel lock last for
   seconds and their intensity changes constantly. As vibration, every small change re-starts
   the trigger motor, which feels like the trigger jumping. As resistance (the F1 approach) they
   feel like a smooth push-back. Vibration is kept for short events.
2. **Nothing when you're not driving.** The car stays loaded in menus, the garage and pause, so
   "car data exists" isn't enough. Effects are off when the car stands still without throttle,
   when the physics values freeze (pause: speed > 0 but RPM, speed and a wheel speed are
   bit-identical for 250 ms), and when no car data resolves (loading).
3. **No flicker.** Every on/off effect has separate start and stay conditions plus an off-delay
   (`EffectHoldMs`, 300 ms): e.g. wheelspin starts above 15% slip, stays on while slip is above
   about 8%, and ends only after 300 ms below that. Resistance levels only change when the target
   moved by more than 0.65 of a level. Intensities are smoothed (`SmoothingPercent`).
4. **Feel what the car does, not what the pedal says.** Resistance follows the car's actual
   acceleration and deceleration, computed from speed changes and smoothed.

## R2 (throttle)

| Effect | Condition | Behaviour | Settings |
|---|---|---|---|
| Resistance | driving | grows with forward acceleration: `MinResistance` at 0 to `MaxResistance` at `MaxResistanceAtAccel` m/s² | `[Throttle]` Min/Max/`MaxResistanceAtAccel` |
| Wheelspin | any wheel's slip > `WheelspinSlipPercent` with throttle | **mode 1 (default):** up to `WheelspinExtraResistance` extra levels, growing with slip. Mode 2: buzz in three strength steps between `WheelspinMinFrequency` and `WheelspinMaxFrequency`. Mode 0: off | `WheelspinMode` |
| Rev limiter | RPM ≥ `RevLimiterStartPercent` of the redline with > 50% throttle | light buzz (`RevLimiterStrength`, `RevLimiterFrequency`) | `RevLimiter` |

RWD cars spin their rear wheels on nearly every full-throttle pull in this game (slip 0.4–0.8
in 2nd and 3rd gear). With wheelspin as vibration, R2 buzzed most of the time while
accelerating; that's why mode 1 is the default.

## L2 (brake)

| Effect | Condition | Behaviour | Settings |
|---|---|---|---|
| Resistance | driving | grows with deceleration: `MinResistance` at 0 to `MaxResistance` at `MaxResistanceAtDecel` m/s² | `[Brake]` Min/Max/`MaxResistanceAtDecel` |
| Wheel lock | a **front** wheel's slip < −`AbsSlipPercent`, decelerating, > 3 m/s | **mode 1 (default):** resistance rises towards `WheelLockResistance` (8) with the amount of lock, like F1's locking brake trigger. Mode 2: ABS-style pulse. Mode 0: off | `WheelLockMode` |

- **Front wheels only:** hard braking and the handbrake lock the *rear* wheels. Counting them made
  L2 switch into the lock effect at every handbrake turn.
- **Slip clamped to −1…1:** in crashes and spins the game reports slip around ±5.
- NFS brakes are arcade-strong: hard braking reaches about −24 m/s² (2.4 g), hence
  `MaxResistanceAtDecel=16`.

## Both triggers

| Effect | Behaviour | Settings |
|---|---|---|
| Gear change | 60 ms, 20 Hz blip (forward gears only, above 1 m/s) | `ShiftBlip…` |
| Impact | off by default: impacts only rumble the controller | `CollisionTriggerJolt=1` re-enables a 40 Hz jolt |

## Impact detection

An impact is a **sudden jump of the acceleration away from its smoothed value** by more than
`CollisionThreshold` (30 m/s²) in one physics step, above 2 m/s. A plain threshold on
acceleration doesn't work in this game: hard braking alone reaches −24 to −33 m/s². Replaying two
recorded test drives (with hard braking and handbrake turns) through the rule gave no false
impacts. A real crash hasn't been captured in a recording yet, so the threshold may need tuning.

## Rumble

The game sends no rumble with a PlayStation controller (TrueControllerFix reports the pad as
having no rumble), so the add-on generates it. Left = large low-frequency motor, right = small
high-frequency motor. Each source has its own volume under `[Rumble]`, scaled by `MasterPercent`.

| Source | Motor | Behaviour |
|---|---|---|
| Impact (`CollisionPercent`) | both | strong jolt fading over `CollisionMs` (300 ms), scaled by the size of the impact |
| Wheelspin (`WheelspinPercent`) | right | follows the smoothed slip |
| Wheel lock (`AbsPercent`) | left | ~10 Hz on/off pulse while the front wheels lock |
| Gear change (`ShiftPercent`) | left | short thump |
| Engine (`EnginePercent`) | right | faint, grows with RPM × throttle |

## Controller output

Effects are sent as raw HID output reports: Bluetooth report `0x31` (78 bytes with CRC32) or USB
report `0x02`. Only the trigger blocks and, when rumble is enabled, the motor bytes are marked
valid; lights and other settings are left alone. Reports are sent when something changes, plus
a keep-alive once a second. Trigger effect bytes follow Nielk1's DualSense trigger effect
format: `0x21` resistance by zones, `0x26` vibration, `0x05` off.
