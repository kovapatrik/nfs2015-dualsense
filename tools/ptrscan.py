#!/usr/bin/env python3
"""Pointer-chain scanner (Cheat-Engine style) for NFS16.exe under Wine/Proton.

  ptrscan.py scan ADDR [--depth 5] [--off0 0x2000] [--off 0x800] [--out work/chains.json]
      Snapshot all pointers in writable memory, then walk backwards from ADDR
      until chains start at a fixed location inside NFS16.exe.
  ptrscan.py check CHAINS.json [--sig engine|hud|vehicle] [--keep OUT.json]
      Resolve every saved chain in the *current* game session and report which
      ones still land on a plausible vehicle block (use after a game restart).

A chain is: [module_offset, off1, off2, ..., offN]
  p = read_u64(base + module_offset); p = read_u64(p + off1); ... ; target = p + offN
"""
import argparse
import json
import os
import struct
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import memscan as ms  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def module_range(pid):
    lo, hi = None, None
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            if ms.PROC_NAME.lower() in line.lower():
                a, b = (int(x, 16) for x in line.split()[0].split("-"))
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
    return lo, hi


def snapshot(pid, mem):
    """Return (where, value) arrays of every 8-byte-aligned value that points into a writable region."""
    regs = ms.regions(pid)
    starts = np.array([r[0] for r in regs], dtype=np.uint64)
    ends = np.array([r[1] for r in regs], dtype=np.uint64)
    order = np.argsort(starts)
    starts, ends = starts[order], ends[order]
    lo_all, hi_all = starts[0], ends[-1]
    W, V = [], []
    total = 0
    t0 = time.time()
    for lo, hi, _, _ in regs:
        CH = 64 << 20
        for st in range(lo, hi, CH):
            buf = ms.Mem.read(mem, st, min(CH, hi - st))
            if not buf:
                continue
            total += len(buf)
            arr = np.frombuffer(buf[: len(buf) - len(buf) % 8], dtype=np.uint64)
            m = (arr >= lo_all) & (arr < hi_all) & ((arr & np.uint64(3)) == 0)
            idx = np.nonzero(m)[0]
            if not len(idx):
                continue
            vals = arr[idx]
            # keep only values that fall inside some writable region
            k = np.searchsorted(starts, vals, side="right") - 1
            ok = (k >= 0) & (vals < ends[np.clip(k, 0, None)])
            W.append(st + idx[ok].astype(np.uint64) * np.uint64(8))
            V.append(vals[ok])
    where = np.concatenate(W)
    val = np.concatenate(V)
    o = np.argsort(val, kind="stable")
    print(f"snapshot: {total / 2**20:.0f} MiB, {len(val)} pointers, {time.time() - t0:.1f}s", flush=True)
    return where[o], val[o]


def cmd_scan(a):
    pid = ms.find_pid()
    mem = ms.Mem(pid)
    mlo, mhi = module_range(pid)
    print(f"NFS16.exe image {mlo:#x}-{mhi:#x}")
    where, val = snapshot(pid, mem)
    target = int(a.addr, 0)

    # node: address we want to reach; path to target as list of offsets (outermost first)
    level = {target: []}
    chains = []
    seen = set([target])
    for depth in range(a.depth):
        maxoff = a.off0 if depth == 0 else a.off
        nxt = {}
        tgt = np.array(sorted(level), dtype=np.uint64)
        lo_i = np.searchsorted(val, tgt - np.uint64(maxoff), side="left")
        hi_i = np.searchsorted(val, tgt, side="right")
        for t, i0, i1 in zip(tgt.tolist(), lo_i.tolist(), hi_i.tolist()):
            if i1 - i0 > a.fanout:  # very popular target (allocator lists etc.): take the closest ones
                i0 = i1 - a.fanout
            for j in range(i0, i1):
                w = int(where[j])
                off = t - int(val[j])
                path = [off] + level[t]
                if mlo <= w < mhi:
                    chains.append([w - mlo] + path)
                elif w not in seen and len(nxt) < a.maxnodes:
                    seen.add(w)
                    nxt[w] = path
        print(f"depth {depth + 1}: {len(nxt)} new nodes, {len(chains)} chains so far", flush=True)
        if not nxt or len(chains) >= a.maxchains:
            break
        level = nxt
    # prefer short chains with small offsets
    chains.sort(key=lambda c: (len(c), sum(c[1:])))
    out = a.out or os.path.join(ms.WORK, "chains.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    json.dump({"target": target, "chains": chains}, open(out, "w"))
    print(f"{len(chains)} chains saved to {out}")
    for c in chains[:15]:
        print("  NFS16.exe+" + hex(c[0]) + " -> " + " -> ".join(hex(o) for o in c[1:]))


def resolve(mem, base, chain):
    p = base + chain[0]
    for off in chain[1:]:
        b = mem.read(p, 8)
        if not b or len(b) < 8:
            return None
        p = struct.unpack("<Q", b)[0]
        if p < 0x10000 or p > 0x7FFFFFFFFFFF:
            return None
        p += off
    return p


def looks_like_vehicle_block(mem, speed_addr):
    """Signature of the drivetrain object ("object B"), offsets relative to its speed copy (m/s).

    Verified in two game sessions (2026-12-02): all of these move together as one object.
    """
    def f(o):
        b = mem.read(speed_addr + o, 4)
        return struct.unpack("<f", b)[0] if b and len(b) == 4 else float("nan")
    speed, rpm, rpm_b = f(0), f(0x8), f(-0x190)
    idle, redline, shift = f(-0x1d0), f(-0x1c8), f(-0x1b8)
    ratio = f(0x10)
    ok = (-80 < speed < 150 and 300 < rpm < 20000 and rpm == rpm_b
          and 300 < idle < 3000 and 2000 < redline < 20000 and idle < shift <= redline
          and 0 < abs(ratio) < 10)
    return ok, dict(speed=speed, rpm=rpm, idle=idle, redline=redline, shift=shift, ratio=ratio)


def looks_like_hud_record(mem, addr):
    """HUD/telemetry record (found 2026-12-02 with a FWD car): 8-byte slots.

    +0x00 speed f32 (m/s, magnitude), +0x08 rpm f32, +0x10 redline f32, +0x28 gear u32 (0=R,1=N,2=1st).
    """
    b = mem.read(addr, 0x30)
    if not b or len(b) < 0x30:
        return False, {}
    speed, rpm, redline = (struct.unpack_from("<f", b, o)[0] for o in (0x0, 0x8, 0x10))
    gear = struct.unpack_from("<I", b, 0x28)[0]
    ok = (0 <= speed < 150 and 300 < rpm < 20000 and 2000 < redline < 20000 and redline == int(redline)
          and rpm < redline * 1.2 and gear <= 10)
    return ok, dict(speed=speed, rpm=rpm, redline=redline, gear=gear)


def looks_like_engine_block(mem, addr):
    """Engine/wheel block found with the FWD car (2026-12-02). addr = physics RPM.

    -0x80 idle, -0x78 redline, -0x1c gear (u32), +0x80 speed m/s,
    per-wheel records of 0x18 bytes from +0x11c: wheel speed, slip.
    """
    b = mem.read(addr - 0x80, 0x200)
    if not b or len(b) < 0x200:
        return False, {}
    g = lambda o: struct.unpack_from("<f", b, o + 0x80)[0]
    idle, red, rpm, speed = g(-0x80), g(-0x78), g(0), g(0x80)
    gear = struct.unpack_from("<I", b, 0x80 - 0x1c)[0]
    ok = (300 < idle < 3000 and 2000 < red < 20000 and idle == int(idle) and red == int(red)
          and 0 <= gear <= 10 and gear == int(gear) and 200 < rpm < red * 1.3 and -80 < speed < 150)
    return ok, dict(rpm=rpm, idle=idle, redline=red, gear=gear, speed=speed)


SIGS = {"vehicle": looks_like_vehicle_block, "hud": looks_like_hud_record, "engine": looks_like_engine_block}


def cmd_check(a):
    pid = ms.find_pid()
    mem = ms.Mem(pid)
    base, _ = module_range(pid)
    data = json.load(open(a.file))
    looks_like_vehicle_block = SIGS[a.sig]  # noqa: F811 (selects the signature)
    good = []
    targets = {}
    for c in data["chains"]:
        t = resolve(mem, base, c)
        if t is None:
            continue
        ok, info = looks_like_vehicle_block(mem, t)
        if ok:
            good.append(c)
            targets.setdefault(t, []).append(c)
    print(f"{len(good)}/{len(data['chains'])} chains land on a plausible vehicle block")
    for t, cs in targets.items():
        _, info = SIGS[a.sig](mem, t)
        print(f"  target {t:#x}: {len(cs)} chains  {info}")
        for c in cs[:5]:
            print("     NFS16.exe+" + hex(c[0]) + " -> " + " -> ".join(hex(o) for o in c[1:]))
    if a.keep:
        json.dump({"target": None, "chains": good}, open(a.keep, "w"))
        print(f"surviving chains saved to {a.keep}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("addr")
    s.add_argument("--depth", type=int, default=5)
    s.add_argument("--off0", type=lambda x: int(x, 0), default=0x2000, help="max offset into the target object")
    s.add_argument("--off", type=lambda x: int(x, 0), default=0x800, help="max offset at higher levels")
    s.add_argument("--fanout", type=int, default=64)
    s.add_argument("--maxnodes", type=int, default=300000)
    s.add_argument("--maxchains", type=int, default=200000)
    s.add_argument("--out")
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--keep")
    c.add_argument("--sig", choices=["vehicle", "hud", "engine"], default="vehicle")
    a = p.parse_args()
    {"scan": cmd_scan, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
