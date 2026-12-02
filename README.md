# NFS 2015 DualSense Triggers

Adaptive-trigger effects and rumble for the PS5 DualSense in **Need for Speed (2015)** on PC.

*Need for Speed (2015): PC release March 2016, also known as NFS 2016 / NFS16 (`NFS16.exe`).*

The game has no DualSense support. This ASI plugin reads the car's live data (speed, RPM, gear,
throttle, per-wheel speed and slip) from the game's memory and drives the controller directly:

- **R2** gets firmer as the car accelerates and stiffens further on wheelspin, with a light buzz
  at the rev limiter.
- **L2** gets firmer as the car decelerates and stiffens further when the front wheels lock.
- **Gear changes** give a short blip on both triggers.
- **Rumble** for impacts, wheelspin, wheel lock, gear changes and a faint engine feel.
- Everything switches off in menus, on pause, while loading and when standing still.

How each effect works and why: [docs/effects.md](docs/effects.md).
Where the data comes from: [docs/memory-map.md](docs/memory-map.md); how it was found and
verified: [docs/research.md](docs/research.md).

## Requirements

- Need for Speed (2015), PC. Tested with the Steam version (`NFS16.exe`) under Proton on Linux,
  with Frosty mods (NFS15 Remastered, Handling Overhaul) loaded. Windows is untested.
- A DualSense or DualSense Edge over USB or Bluetooth.
- **[TrueControllerFix](https://www.nexusmods.com/needforspeed2016/mods/155)** (required). The
  game has no PlayStation controller support of its own: TrueControllerFix makes the DualSense
  work in the game (input and PlayStation button prompts) and brings the shared `dinput8.dll`
  ASI loader this plugin needs. The loader calls the plugin's exported `InitializeASI`; plain
  ASI loaders that only load the DLL won't start it.
- **Steam Input disabled** for the game (Properties → Controller → Disable Steam Input).
  Otherwise Steam hides the real controller behind a virtual Xbox pad.
- On Linux: read/write access to the DualSense's `/dev/hidraw*` device (being in the `input`
  group or Steam's udev rules usually covers it). Proton passes DualSense hidraw devices to games.

## Install

1. Install [TrueControllerFix](https://www.nexusmods.com/needforspeed2016/mods/155) first and
   check that the DualSense works in the game with Steam Input disabled.
2. Download the zip from the latest release and copy its `scripts` folder into the game folder
   (next to `NFS16.exe`), or build the plugin yourself (see below) and copy
   `NFSDualSenseTriggers.asi` and [`config/NFSDualSenseTriggers.ini`](config/NFSDualSenseTriggers.ini)
   into the game's `scripts` folder.
3. Keep the other `.asi` plugins and the shared `dinput8.dll` loader as they are.
4. Start the game. `scripts/NFSDualSenseTriggers.log` shows whether the controller and the car
   data were found.

To uninstall, delete the two files, or set `Enabled=0` in the `.ini`.

## Settings

Every effect can be switched off or tuned in `NFSDualSenseTriggers.ini`; each key is commented.
Changes apply on the next game start. Set `LogTelemetry=1` to log the car data and the chosen
effects twice a second, which helps when tuning.

## Build

Needs MinGW-w64 (`x86_64-w64-mingw32-g++`); on Linux it cross-compiles directly.

```sh
./build.sh        # -> build/NFSDualSenseTriggers.asi
```

## Research tools

[`tools/`](tools) holds the Python scripts used to find the car data in memory: differential
value scans, recordings while driving, and a pointer-chain scanner. They read the running game's
memory from Linux (`/proc/<pid>/mem`, read-only) and are only needed if a game update moves the
data or to map new fields. See the docstring at the top of each script. Scratch output goes to
`tools/work/`, which is not tracked.

## Credits

- Trigger effect byte format: Nielk1's DualSense trigger effect documentation.
- Effect design informed by Gran Turismo 7, the F1 games, and the open-source Forza mods
  [ForzaDualSense](https://github.com/patmagauran/ForzaDualSense) and
  [HorizonHaptics](https://github.com/haritha99ch/HorizonHaptics).
- PlayStation controller support and the shared ASI loader come from
  [TrueControllerFix](https://www.nexusmods.com/needforspeed2016/mods/155), a
  separate mod that isn't part of this repository.

## License

MIT, see [LICENSE](LICENSE).
