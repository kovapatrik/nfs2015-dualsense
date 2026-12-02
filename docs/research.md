# How the memory map was found and verified

Background for [memory-map.md](memory-map.md). Everything was found by read-only scanning of the
running game with the scripts in [`../tools/`](../tools) (Steam version under Proton, December
2026). `NFS16.exe` is encrypted on disk, so none of it can be read from the executable; it was
all found at runtime.

## Method

1. **Speed** by differential scans with no known value, because the game can't be paused:
   "about 0 at rest, rose above 15 while driving, about 0 again" (`memscan.py record`), then a
   second drive that kept only values with a smooth speed-like curve (`memscan.py refine`).
2. **RPM, gear, throttle, wheels** from recordings of the memory around a known value while
   driving (`memscan.py diff`, later `rec.py`, which records the HUD values alongside as ground
   truth), plus an input test: half and full throttle, brake, handbrake.
3. **Pointer chains** with `ptrscan.py scan`: walks backwards from a field to fixed locations
   inside `NFS16.exe`. Real chains are the ones that still resolve after a game restart
   (`ptrscan.py check FILE --sig engine|hud`).

## Verification

**Engine/wheel block**
- Found with a FWD car through exact copies of the HUD RPM. A recorded drive mapped the fields:
  front wheels spun on launch; rear wheels showed slip −1 and "held" under the handbrake.
- Car switch to a RWD car (same session): 298 of 2426 chains still resolved; RPM, redline and
  gear matched the HUD record.
- Full game restart with an AWD car: 248 chains still resolved (the set in
  `tools/chains/engine.json`). A recorded drive confirmed every field: gear matched the HUD in
  100% of samples, speed within 0.44 m/s, all four wheel speeds equal on launch, rear slip −1
  and rear wheels "held" under the handbrake.
- The chains only appeared once the pointer scan allowed a 0x5000 offset into the object
  (`--off0 0x5000`): nothing points closer to these fields.

**HUD record**
- Found with the FWD car; a drive confirmed speed, RPM, redline and gear (including 0 while
  reversing).
- Restart plus car change (FWD → RWD): 586 of 5433 chains survived, all to the same record
  (`tools/chains/hud.json`).

## Dead end: the first RWD car's object

The first object found (speed, RPM, gear, wheel speeds, slip and a handbrake flag close
together) held up across a restart with the same RWD car, but didn't exist at all for a FWD car.
Its layout is car- or drivetrain-specific, and the values around it turned out to be several
separate objects whose placement changes per session. It's no longer used.

## Not found yet

- Brake pedal and handbrake **input**. They exist on a separate object whose position relative
  to the engine block changes per session. The add-on doesn't need them: the controller's own
  triggers report how hard you press.
- ABS / traction-control active flags, nitrous state, collision impulse, surface type.
