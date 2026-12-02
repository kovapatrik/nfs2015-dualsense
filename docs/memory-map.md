# NFS 2015 (NFS16.exe) car telemetry: memory map

`NFS16.exe` loads at `0x140000000` (no ASLR). The car data lives on the heap and is reached
through pointer chains that start inside the module. Chain format in the JSON files:
`[module offset, offset 1, …, final offset]`, where every offset but the last is followed by a
64-bit pointer read.

How these were found and verified: [research.md](research.md).

## Engine/wheel block (primary)

Same layout for FWD, RWD and AWD cars.

```
p = *(u64*)(0x140000000 + 0x2C431A0)
p = *(u64*)(p + 0x28)
p = *(u64*)(p + 0x468)
E = p + 0x4F00            // E = engine RPM
```

More chains: [`../tools/chains/engine.json`](../tools/chains/engine.json).

| Offset from E | Field | Type / notes |
|---|---|---|
| `+0x000` | engine RPM | f32, unsmoothed |
| `+0x080` | speed | f32, m/s |
| `-0x01C` | gear | u32: 0 = R, 1 = N, 2 = 1st, 3 = 2nd, … |
| `-0x080` | idle RPM | f32, car constant, whole number |
| `-0x078` | redline RPM | f32, car constant, whole number |
| `-0x014` | throttle | f32, 0…1 as applied (0 during shifts) |
| `+0x0A0` / `A4` / `A8` / `AC` | wheel FL / FR / RL / RR rolling free | f32: 1 = free, 0 = held (handbrake holds the rears) |
| `+0x11C + 0x18·i` | wheel speed, i = 0 FL, 1 FR, 2 RL, 3 RR | f32, rad/s |
| `+0x120 + 0x18·i` | wheel slip ratio | f32: + = wheelspin, −1 = locked; spikes to ±5 in crashes |
| `+0x284` / `288` / `28C` / `290` | wheel speed FL / FR / RL / RR | f32, rad/s, compact copy |
| `-0x4C8…` | gear ratio table | f32 array, 1st gear first |

Validity check: 300 < idle < 3000, 2000 < redline < 20000, both whole numbers, gear ≤ 10,
0 < RPM < 1.3 × redline.

## HUD record (fallback)

Speedometer/rev-counter values, 8-byte slots.

```
p = *(u64*)(0x140000000 + 0x2C40CA8)
p = *(u64*)(p + 0xB8)
p = *(u64*)(p + 0x20)
R = p + 0x50
```

More chains: [`../tools/chains/hud.json`](../tools/chains/hud.json).

| Offset from R | Field | Type / notes |
|---|---|---|
| `+0x00` | speed | f32, m/s, magnitude (positive while reversing) |
| `+0x08` | engine RPM | f32, smoothed for display |
| `+0x10` | redline RPM | f32, car constant |
| `+0x28` | gear | u32: 0 = R, 1 = N, 2 = 1st, … |
