#!/usr/bin/env python3
"""Live car telemetry from NFS16.exe, read through the verified pointer chains.

  live.py [--secs 30] [--hz 10]

Reads the universal engine/wheel block (works for FWD, RWD and AWD cars), the
same data the add-on uses. Chains come from chains/engine.json; field offsets
are documented in ../docs/memory-map.md. Start it while driving; after a car
change, restart it.
"""
import argparse
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import memscan as ms  # noqa: E402

MODULE_BASE = 0x140000000          # NFS16.exe loads here every time (no ASLR)
CHAINS_FILE = os.path.join(HERE, "chains", "engine.json")
# block read from E-0x80 to E+0x2A0, E = physics RPM (offsets as in the add-on)
LO, HI = -0x80, 0x2A0


def load_chains():
    chains = json.load(open(CHAINS_FILE))["chains"]
    return sorted(chains, key=lambda c: (len(c), c[0]))


def resolve(mem, chain):
    p = MODULE_BASE + chain[0]
    for off in chain[1:]:
        b = mem.read(p, 8)
        if not b or len(b) < 8:
            return None
        p = struct.unpack("<Q", b)[0]
        if not 0x10000 < p < 0x7FFFFFFFFFFF:
            return None
        p += off
    return p


def read_block(mem, e):
    b = mem.read(e + LO, HI - LO)
    if not b or len(b) < HI - LO:
        return None
    f = lambda o: struct.unpack_from("<f", b, o - LO)[0]
    return dict(
        rpm=f(0), speed=f(0x80), idle=f(-0x80), redline=f(-0x78), throttle=f(-0x14),
        gear=struct.unpack_from("<I", b, -0x1C - LO)[0],
        wheel=[f(0x11C + 0x18 * i) for i in range(4)],
        slip=[f(0x120 + 0x18 * i) for i in range(4)],
        free=[f(0xA0 + 4 * i) for i in range(4)],
    )


def plausible(v):
    return (v and 300 < v["idle"] < 3000 and 2000 < v["redline"] < 20000 and v["idle"] == int(v["idle"])
            and v["redline"] == int(v["redline"]) and v["gear"] <= 10 and 0 < v["rpm"] < v["redline"] * 1.3)


def gear_name(g):
    return "R" if g == 0 else "N" if g == 1 else str(g - 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=30)
    ap.add_argument("--hz", type=float, default=10)
    a = ap.parse_args()
    mem = ms.Mem(ms.find_pid())
    base = None
    for c in load_chains():
        t = resolve(mem, c)
        if t and plausible(read_block(mem, t)):
            base = t
            print(f"chain NFS16.exe+{c[0]:#x} -> " + " -> ".join(hex(o) for o in c[1:]) + f"  => {t:#x}")
            break
    if base is None:
        sys.exit("no chain resolved to the engine block (are you driving in free roam?)")
    v = read_block(mem, base)
    print(f"car: idle {v['idle']:.0f} rpm, redline {v['redline']:.0f}")
    print(" km/h    rpm  gear  thr  rear-held   wheels FL/FR/RL/RR (rad/s)      slip FL/FR/RL/RR")
    t_end = time.time() + a.secs
    while time.time() < t_end:
        v = read_block(mem, base)
        if not plausible(v):
            print("car data went away (menu/loading/car change?)")
            break
        held = "yes" if min(v["free"][2], v["free"][3]) < 0.5 else "no"
        print(f"{v['speed'] * 3.6:5.0f}  {v['rpm']:5.0f}  {gear_name(v['gear']):>4}  {v['throttle']:.2f}  {held:>9}   "
              + " ".join(f"{w:6.1f}" for w in v["wheel"]) + "   "
              + " ".join(f"{s:+.2f}" for s in v["slip"]), flush=True)
        time.sleep(1 / a.hz)


if __name__ == "__main__":
    main()
