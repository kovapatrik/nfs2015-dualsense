#!/usr/bin/env python3
"""Read-only memory scanner for NFS16.exe running under Wine/Proton.

Reads /proc/<pid>/mem (no ptrace attach, no writes). Cheat-Engine-style
workflow: start a scan, then narrow candidates with further filters.
State is kept in a session file so each command can run separately.

Usage examples:
  memscan.py info
  memscan.py scan f32 --range 22.0 23.0          # new scan, value in range
  memscan.py next --range 30.5 31.5              # keep those now in range
  memscan.py next --changed | --unchanged | --inc | --dec
  memscan.py show [-n 40]                        # list candidates + current values
  memscan.py watch [-n 20] [--secs 10]           # sample candidates over time
  memscan.py dump ADDR [--len 0x200] [--type f32]# show memory around an address
  memscan.py diff ADDR [--len 0x400] [--secs 8]  # which nearby values change
  memscan.py ptrs ADDR [--back 0x2000]           # who points at/near ADDR
"""
import argparse
import os
import re
import struct
import sys
import time

import numpy as np

WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "work")  # scratch output (git-ignored)
SESSION = os.environ.get("MEMSCAN_SESSION", os.path.join(WORK, "scan_session.npz"))
PROC_NAME = os.environ.get("MEMSCAN_PROC", "NFS16.exe")
DTYPES = {"f32": np.float32, "f64": np.float64, "i32": np.int32, "u8": np.uint8, "i16": np.int16}
MAX_REGION = 1 << 30  # skip single mappings larger than 1 GiB


def find_pid():
    hits = []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open(f"/proc/{p}/comm") as f:
                comm = f.read().strip()
            with open(f"/proc/{p}/cmdline", "rb") as f:
                argv0 = f.read().split(b"\0")[0].decode(errors="replace")
        except OSError:
            continue
        want = PROC_NAME.lower()
        if comm.lower() == want[:15] or argv0.lower().replace("\\", "/").endswith("/" + want) \
                or argv0.lower() == want:
            hits.append(int(p))
    if not hits:
        sys.exit("NFS16.exe is not running")
    return hits[0]


def regions(pid, writable_only=True):
    out = []
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            parts = line.split(maxsplit=5)
            lo, hi = (int(x, 16) for x in parts[0].split("-"))
            perms = parts[1]
            path = parts[5].strip() if len(parts) > 5 else ""
            if "r" not in perms:
                continue
            if writable_only and "w" not in perms:
                continue
            if path.startswith("/dev/") or "[vvar" in path or "[vsyscall" in path:
                continue
            if hi - lo > MAX_REGION:
                continue
            out.append((lo, hi, perms, path))
    return out


def module_base(pid, name=PROC_NAME):
    lo_found = None
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            if name.lower() in line.lower():
                lo = int(line.split("-")[0], 16)
                lo_found = lo if lo_found is None else min(lo_found, lo)
    return lo_found


class Mem:
    def __init__(self, pid):
        self.pid = pid
        try:
            self.f = open(f"/proc/{pid}/mem", "rb", buffering=0)
        except PermissionError:
            sys.exit("Permission denied reading game memory. Run once:\n"
                     "  sudo sysctl kernel.yama.ptrace_scope=0\n"
                     "(set it back to 1 afterwards, or reboot)")

    def read(self, addr, size):
        try:
            self.f.seek(addr)
            return self.f.read(size)
        except (OSError, ValueError, OverflowError):
            return None

    def read_many(self, addrs, dtype):
        size = np.dtype(dtype).itemsize
        vals = np.full(len(addrs), np.nan if np.dtype(dtype).kind == "f" else 0, dtype=dtype)
        ok = np.zeros(len(addrs), dtype=bool)
        # group by 4 KiB page to reduce syscalls
        if len(addrs) == 0:
            return vals, ok
        pages = addrs >> 12
        order = np.argsort(addrs, kind="stable")
        i = 0
        n = len(order)
        while i < n:
            pg = pages[order[i]]
            j = i
            while j < n and pages[order[j]] == pg:
                j += 1
            buf = self.read(int(pg) << 12, 4096 + 8)
            if buf is None or len(buf) < 4096:
                buf = self.read(int(pg) << 12, 4096)
            if buf:
                for k in order[i:j]:
                    off = int(addrs[k]) - (int(pg) << 12)
                    if off + size <= len(buf):
                        vals[k] = np.frombuffer(buf, dtype=dtype, count=1, offset=off)[0]
                        ok[k] = True
            i = j
        return vals, ok


def save(addrs, vals, dtype):
    os.makedirs(os.path.dirname(SESSION), exist_ok=True)
    np.savez(SESSION, addrs=addrs, vals=vals, dtype=np.array(dtype))


def load():
    if not os.path.exists(SESSION):
        sys.exit("no scan session; run 'scan' first")
    d = np.load(SESSION)
    return d["addrs"], d["vals"], str(d["dtype"])


def label(pid_base, addr):
    if pid_base and pid_base <= addr < pid_base + 0x10000000:
        return f"NFS16.exe+{addr - pid_base:#x}"
    return ""


def cmd_info(a):
    pid = find_pid()
    regs = regions(pid)
    total = sum(hi - lo for lo, hi, _, _ in regs)
    print(f"pid {pid}  NFS16.exe base {module_base(pid):#x}")
    print(f"{len(regs)} writable regions, {total / 2**20:.0f} MiB to scan")
    Mem(pid)  # permission check
    print("memory readable: yes")


def cmd_scan(a):
    pid = find_pid()
    mem = Mem(pid)
    dtype = DTYPES[a.type]
    lo_v, hi_v = a.range
    align = np.dtype(dtype).itemsize if a.type != "u8" else 1
    all_addrs, all_vals = [], []
    t0 = time.time()
    scanned = 0
    for lo, hi, _, _ in regions(pid):
        CH = 64 << 20
        for start in range(lo, hi, CH):
            buf = mem.read(start, min(CH, hi - start))
            if not buf:
                continue
            scanned += len(buf)
            usable = len(buf) - len(buf) % align
            arr = np.frombuffer(buf[:usable], dtype=dtype)
            with np.errstate(invalid="ignore"):
                m = (arr >= lo_v) & (arr <= hi_v)
            if a.nonzero:
                m &= arr != 0
            idx = np.nonzero(m)[0]
            if len(idx):
                all_addrs.append(start + idx.astype(np.uint64) * align)
                all_vals.append(arr[idx].copy())
    addrs = np.concatenate(all_addrs) if all_addrs else np.zeros(0, np.uint64)
    vals = np.concatenate(all_vals) if all_vals else np.zeros(0, dtype)
    save(addrs, vals, a.type)
    print(f"scanned {scanned / 2**20:.0f} MiB in {time.time() - t0:.1f}s -> {len(addrs)} candidates")


def cmd_next(a):
    addrs, old, tname = load()
    pid = find_pid()
    mem = Mem(pid)
    dtype = DTYPES[tname]
    cur, ok = mem.read_many(addrs, dtype)
    keep = ok.copy()
    with np.errstate(invalid="ignore"):
        if a.range:
            keep &= (cur >= a.range[0]) & (cur <= a.range[1])
        if a.changed:
            keep &= cur != old
        if a.unchanged:
            keep &= cur == old
        if a.inc:
            keep &= cur > old
        if a.dec:
            keep &= cur < old
    save(addrs[keep], cur[keep], tname)
    print(f"{len(addrs)} -> {int(keep.sum())} candidates")
    if keep.sum() <= 30:
        cmd_show(argparse.Namespace(n=30))


def cmd_show(a):
    addrs, old, tname = load()
    pid = find_pid()
    base = module_base(pid)
    cur, ok = Mem(pid).read_many(addrs, DTYPES[tname])
    print(f"{len(addrs)} candidates ({tname})")
    for i in range(min(a.n, len(addrs))):
        print(f"  {int(addrs[i]):#014x}  last={old[i]!s:>12}  now={cur[i]!s:>12}  {label(base, int(addrs[i]))}")


def cmd_watch(a):
    addrs, _, tname = load()
    addrs = addrs[: a.n]
    mem = Mem(find_pid())
    t_end = time.time() + a.secs
    rows = []
    while time.time() < t_end:
        cur, _ = mem.read_many(addrs, DTYPES[tname])
        rows.append(cur)
        time.sleep(a.interval)
    rows = np.array(rows)
    for i, ad in enumerate(addrs):
        col = rows[:, i]
        print(f"  {int(ad):#014x}  min={np.nanmin(col):10.3f} max={np.nanmax(col):10.3f}  "
              + " ".join(f"{v:.1f}" for v in col[:: max(1, len(col) // 12)]))


def cmd_dump(a):
    pid = find_pid()
    mem = Mem(pid)
    addr = int(a.addr, 0)
    start = addr - a.len // 2 if a.center else addr
    buf = mem.read(start, a.len)
    if not buf:
        sys.exit("unreadable")
    for off in range(0, len(buf) - 3, 4):
        f = struct.unpack_from("<f", buf, off)[0]
        i = struct.unpack_from("<i", buf, off)[0]
        q = struct.unpack_from("<Q", buf, off)[0] if off % 8 == 0 and off + 8 <= len(buf) else None
        mark = "  <==" if start + off == addr else ""
        qs = f" q={q:#x}" if q and q > 0x10000 and q < 0x7fffffffffff else ""
        print(f"  +{start + off - addr:+#07x} {start + off:#014x}  f={f:14.4f}  i={i:12d}{qs}{mark}")


def cmd_diff(a):
    """Sample a window around ADDR repeatedly; print offsets whose value changes."""
    mem = Mem(find_pid())
    addr = int(a.addr, 0)
    start = addr - a.len // 2
    samples = []
    t_end = time.time() + a.secs
    while time.time() < t_end:
        buf = mem.read(start, a.len)
        if buf:
            samples.append(np.frombuffer(buf, dtype=np.float32).copy())
        time.sleep(a.interval)
    s = np.array(samples)
    if a.save:
        np.savez(a.save, start=start, addr=addr, samples=s, interval=a.interval)
        print(f"saved {len(s)} samples of {a.len:#x} bytes to {a.save}")
        if a.quiet:
            return
    with np.errstate(invalid="ignore"):
        rng = np.nanmax(s, 0) - np.nanmin(s, 0)
    ref = s[:, (addr - start) // 4]
    for k in np.nonzero(rng > 0)[0]:
        col = s[:, k]
        if not np.all(np.isfinite(col)) or np.nanmax(np.abs(col)) > 1e7:
            continue
        with np.errstate(invalid="ignore", divide="ignore"):
            c = np.corrcoef(col, ref)[0, 1] if np.std(ref) > 0 and np.std(col) > 0 else float("nan")
        off = start + 4 * k - addr
        print(f"  {off:+#07x}  min={col.min():12.3f} max={col.max():12.3f}  corr_w_target={c:+.2f}  "
              + " ".join(f"{v:.1f}" for v in col[:: max(1, len(col) // 10)]))


def cmd_record(a):
    """Speed hunt without pausing: ~0 at start, rises above --peak, ~0 again at the end.

    Repeated full passes over writable memory for --secs seconds. Per 4-byte slot it
    keeps: still-a-candidate flag and the max value seen. Only chunks with surviving
    candidates are re-read.
    """
    pid = find_pid()
    mem = Mem(pid)
    CH = 16 << 20
    chunks = []  # [start, size, mask, maxv]
    for lo, hi, _, _ in regions(pid):
        for start in range(lo, hi, CH):
            chunks.append([start, min(CH, hi - start), None, None])
    still, lo_ok, hi_ok = a.still, -a.still - 1.0, a.max

    def read_arr(c):
        buf = mem.read(c[0], c[1])
        if not buf or len(buf) < 4:
            return None
        return np.frombuffer(buf[: len(buf) - len(buf) % 4], dtype=np.float32)

    t0 = time.time()
    # pass 0: standing still
    for c in chunks:
        arr = read_arr(c)
        if arr is None:
            continue
        with np.errstate(invalid="ignore"):
            m = np.abs(arr) <= still
        if m.any():
            c[2], c[3] = m, arr.copy()
    chunks = [c for c in chunks if c[2] is not None]
    n0 = sum(int(c[2].sum()) for c in chunks)
    print(f"[{time.time() - t0:5.1f}s] pass 0 (still): {n0} candidates", flush=True)

    passes = 0
    t_end = t0 + a.secs
    last_print = 0.0
    while time.time() < t_end - 1:
        passes += 1
        t_pass = time.time()
        for c in chunks:
            arr = read_arr(c)
            if arr is None or len(arr) != len(c[2]):
                c[2][:] = False
                continue
            with np.errstate(invalid="ignore"):
                c[2] &= (arr >= lo_ok) & (arr <= hi_ok)
                np.maximum(c[3], arr, out=c[3], where=c[2])
        chunks = [c for c in chunks if c[2].any()]
        n = sum(int(c[2].sum()) for c in chunks)
        peaked = sum(int((c[2] & (c[3] >= a.peak)).sum()) for c in chunks)
        if time.time() - last_print >= 5:
            last_print = time.time()
            print(f"[{time.time() - t0:5.1f}s] pass {passes}: {n} in range, {peaked} have peaked >= {a.peak}", flush=True)
        time.sleep(max(0.0, a.interval - (time.time() - t_pass)))
    while time.time() < t_end:
        time.sleep(0.1)
    # final pass: standing still again
    addrs, maxes = [], []
    for c in chunks:
        arr = read_arr(c)
        if arr is None or len(arr) != len(c[2]):
            continue
        with np.errstate(invalid="ignore"):
            m = c[2] & (np.abs(arr) <= still) & (c[3] >= a.peak)
        idx = np.nonzero(m)[0]
        if len(idx):
            addrs.append(c[0] + idx.astype(np.uint64) * 4)
            maxes.append(c[3][idx])
    addrs = np.concatenate(addrs) if addrs else np.zeros(0, np.uint64)
    maxes = np.concatenate(maxes) if maxes else np.zeros(0, np.float32)
    save(addrs, maxes, "f32")
    print(f"[{time.time() - t0:5.1f}s] final (still again): {len(addrs)} candidates; session saved "
          f"('last' column = max seen)")
    base = module_base(pid)
    order = np.argsort(-maxes)
    hist = {}
    for mx in maxes:
        key = "m/s-like (15-40)" if mx < 40 else ("mph-like (40-75)" if mx < 75 else "km/h-like (75+)")
        hist[key] = hist.get(key, 0) + 1
    print("max-value buckets:", hist)
    for i in order[: a.n]:
        print(f"  {int(addrs[i]):#014x}  max={maxes[i]:9.3f}  {label(base, int(addrs[i]))}")


def read_pages(mem, addrs):
    """Vectorised f32 read of many addresses: one read per distinct 4 KiB page."""
    pages, inv = np.unique(addrs >> np.uint64(12), return_inverse=True)
    offs = (addrs & np.uint64(0xFFF)).astype(np.int64) // 4
    out = np.full(len(addrs), np.nan, dtype=np.float32)
    page_vals = np.full((len(pages), 1024), np.nan, dtype=np.float32)
    for i, pg in enumerate(pages):
        buf = mem.read(int(pg) << 12, 4096)
        if buf and len(buf) == 4096:
            page_vals[i] = np.frombuffer(buf, dtype=np.float32)
    out[:] = page_vals[inv, offs]
    return out


SERIES = os.path.join(os.path.dirname(SESSION), "refine_series.npz")


def cmd_refine(a):
    """Second drive over the saved candidates, sampling each one's curve over time."""
    addrs, _, _ = load()
    mem = Mem(find_pid())
    t0 = time.time()
    times, rows = [], []
    last_print = 0
    while time.time() - t0 < a.secs:
        t = time.time()
        rows.append(read_pages(mem, addrs))
        times.append(t - t0)
        if t - last_print >= 5:
            last_print = t
            print(f"[{t - t0:5.1f}s] sampling {len(addrs)} candidates", flush=True)
        time.sleep(max(0.0, a.interval - (time.time() - t)))
    s = np.array(rows)
    times = np.array(times)
    np.savez(SERIES, addrs=addrs, series=s, times=times)
    with np.errstate(invalid="ignore", divide="ignore"):
        peak = np.nanmax(s, 0)
        jump = np.nanmax(np.abs(np.diff(s, axis=0)), 0) / np.maximum(peak, 1e-6)
        checks = [
            ("readable the whole time", np.all(np.isfinite(s), 0)),
            (f"~0 at the start (|v|<={a.still})", np.abs(s[0]) <= a.still),
            (f"~0 at the end (|v|<={a.still})", np.abs(s[-1]) <= a.still),
            (f"reached >= {a.peak}", peak >= a.peak),
            (f"never below {-a.still - 1}", np.nanmin(s, 0) >= -a.still - 1),
            (f"never above {a.max}", peak <= a.max),
            # speed moves smoothly: reject values that jump a lot between samples
            (f"smooth (jump <= {a.maxjump:.0%} of peak)", jump <= a.maxjump),
        ]
    ok = np.ones(len(addrs), dtype=bool)
    print(f"[{time.time() - t0:5.1f}s] {len(addrs)} candidates checked:")
    for name, m in checks:
        before = int(ok.sum())
        ok &= m
        print(f"    {name:38} alone passes {int(m.sum()):7d}   cumulative {before:7d} -> {int(ok.sum()):7d}")
    keep = np.nonzero(ok)[0]
    if len(keep) == 0:
        print("No candidate passed every check; session left unchanged so you can retry.")
        return
    save(addrs[keep], s[-1, keep], "f32")
    print(f"{len(addrs)} -> {len(keep)} candidates (session updated, curves in {SERIES})")
    show_curves(addrs[keep], s[:, keep], times, a.n)


def show_curves(addrs, s, times, n):
    if len(addrs) == 0:
        return
    peaks = np.nanmax(s, 0)
    # group candidates that move together (same quantity, maybe different units/copies)
    norm = s / np.maximum(peaks, 1e-6)
    order = np.argsort(-peaks)
    step = max(1, len(times) // 16)
    print(f"  {'address':14}  {'peak':>8}  {'peak/3.6':>8}  curve (every {times[step] - times[0]:.1f}s, as % of peak)")
    for i in order[:n]:
        curve = " ".join(f"{int(v * 100):3d}" for v in norm[::step, i])
        print(f"  {int(addrs[i]):#014x}  {peaks[i]:8.2f}  {peaks[i] / 3.6:8.2f}  {curve}")


def cmd_ptrs(a):
    """Find 8-byte values pointing into [ADDR-back, ADDR]."""
    pid = find_pid()
    mem = Mem(pid)
    base = module_base(pid)
    addr = int(a.addr, 0)
    lo_t, hi_t = addr - a.back, addr
    hits = []
    for lo, hi, _, path in regions(pid):
        CH = 64 << 20
        for start in range(lo, hi, CH):
            buf = mem.read(start, min(CH, hi - start))
            if not buf:
                continue
            usable = len(buf) - len(buf) % 8
            arr = np.frombuffer(buf[:usable], dtype=np.uint64)
            idx = np.nonzero((arr >= lo_t) & (arr <= hi_t))[0]
            for k in idx:
                hits.append((start + 8 * int(k), int(arr[k]), path))
    hits.sort(key=lambda h: (0 if label(base, h[0]) else 1, h[1]))
    print(f"{len(hits)} pointers into [{lo_t:#x}, {hi_t:#x}]")
    for where, val, path in hits[: a.n]:
        print(f"  at {where:#014x} {label(base, where):24} -> {val:#014x} (target{val - addr:+#x})  {os.path.basename(path)}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    s = sub.add_parser("scan")
    s.add_argument("type", choices=DTYPES)
    s.add_argument("--range", nargs=2, type=float, required=True)
    s.add_argument("--nonzero", action="store_true")
    n = sub.add_parser("next")
    n.add_argument("--range", nargs=2, type=float)
    for flag in ("changed", "unchanged", "inc", "dec"):
        n.add_argument(f"--{flag}", action="store_true")
    sh = sub.add_parser("show")
    sh.add_argument("-n", type=int, default=40)
    w = sub.add_parser("watch")
    w.add_argument("-n", type=int, default=20)
    w.add_argument("--secs", type=float, default=10)
    w.add_argument("--interval", type=float, default=0.25)
    d = sub.add_parser("dump")
    d.add_argument("addr")
    d.add_argument("--len", type=lambda x: int(x, 0), default=0x100)
    d.add_argument("--center", action="store_true")
    df = sub.add_parser("diff")
    df.add_argument("addr")
    df.add_argument("--len", type=lambda x: int(x, 0), default=0x400)
    df.add_argument("--secs", type=float, default=8)
    df.add_argument("--interval", type=float, default=0.1)
    df.add_argument("--save", help="also save every sample to this .npz file")
    df.add_argument("--quiet", action="store_true", help="with --save: don't print the table")
    pt = sub.add_parser("ptrs")
    pt.add_argument("addr")
    pt.add_argument("--back", type=lambda x: int(x, 0), default=0x2000)
    pt.add_argument("-n", type=int, default=40)
    r = sub.add_parser("record")
    r.add_argument("--secs", type=float, default=60)
    r.add_argument("--still", type=float, default=0.5, help="|value| counted as standing still")
    r.add_argument("--peak", type=float, default=15, help="value must reach at least this")
    r.add_argument("--max", type=float, default=450, help="value must never exceed this")
    r.add_argument("--interval", type=float, default=0.5, help="minimum seconds per pass")
    r.add_argument("-n", type=int, default=40)
    rf = sub.add_parser("refine")
    rf.add_argument("--secs", type=float, default=60)
    rf.add_argument("--interval", type=float, default=0.1)
    rf.add_argument("--still", type=float, default=0.5)
    rf.add_argument("--peak", type=float, default=15)
    rf.add_argument("--max", type=float, default=450)
    rf.add_argument("--maxjump", type=float, default=0.35, help="max change between samples, as fraction of peak")
    rf.add_argument("-n", type=int, default=40)
    a = p.parse_args()
    {"info": cmd_info, "scan": cmd_scan, "next": cmd_next, "show": cmd_show, "watch": cmd_watch,
     "dump": cmd_dump, "diff": cmd_diff, "ptrs": cmd_ptrs, "record": cmd_record,
     "refine": cmd_refine}[a.cmd](a)


if __name__ == "__main__":
    main()
