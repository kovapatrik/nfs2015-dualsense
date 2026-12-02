#!/usr/bin/env python3
"""Record a memory window together with the HUD record (speed/rpm/gear) as reference.

  rec.py ADDR [--before 0x800] [--after 0x800] [--secs 40] [--out FILE.npz]

The HUD record is found through the verified pointer chain each run, so its
speed / rpm / gear can be used as ground truth when analysing the window.
"""
import argparse
import os
import struct
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live  # noqa: E402
import memscan as ms  # noqa: E402

HUD_CHAIN = [0x2C40CA8, 0xB8, 0x20, 0x50]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("addr")
    ap.add_argument("--before", type=lambda x: int(x, 0), default=0x800)
    ap.add_argument("--after", type=lambda x: int(x, 0), default=0x800)
    ap.add_argument("--secs", type=float, default=40)
    ap.add_argument("--interval", type=float, default=0.05)
    ap.add_argument("--out", default=os.path.join(ms.WORK, "rec.npz"))
    a = ap.parse_args()
    mem = ms.Mem(ms.find_pid())
    hud = live.resolve(mem, HUD_CHAIN)
    if hud is None:
        sys.exit("HUD chain did not resolve (are you driving in free roam?)")
    addr = int(a.addr, 0)
    start, size = addr - a.before, a.before + a.after
    win, ref, times = [], [], []
    t0 = time.time()
    last = 0
    while time.time() - t0 < a.secs:
        t = time.time()
        b = mem.read(start, size)
        h = mem.read(hud, 0x30)
        if b and h and len(b) == size:
            win.append(np.frombuffer(b, np.uint32).copy())
            sp, rpm = struct.unpack_from("<ff", h, 0)[0], struct.unpack_from("<f", h, 8)[0]
            ref.append((sp, rpm, struct.unpack_from("<I", h, 0x28)[0]))
            times.append(t - t0)
        if t - last >= 5:
            last = t
            print(f"[{t - t0:4.0f}s] recording...  speed {ref[-1][0] * 3.6:5.0f} km/h  rpm {ref[-1][1]:5.0f}", flush=True)
        time.sleep(max(0.0, a.interval - (time.time() - t)))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    np.savez(a.out, start=start, addr=addr, raw=np.array(win), ref=np.array(ref, dtype=np.float64),
             times=np.array(times))
    print(f"saved {len(win)} samples to {a.out}")


if __name__ == "__main__":
    main()
