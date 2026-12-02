// NFSDualSenseTriggers - DualSense adaptive-trigger effects for Need for Speed (2015/2016 PC)
//
// ASI plugin loaded by the shared dinput8.dll loader (exports InitializeASI).
// A background thread reads the car's engine block through a pointer chain
// (see docs/memory-map.md), derives trigger effects and sends them to the
// DualSense as raw HID output reports (USB 0x02 or Bluetooth 0x31).
// It only sets the trigger-effect bytes; rumble and lights are left alone.

#include <windows.h>
#include <setupapi.h>
// Older MinGW-w64 headers (e.g. Ubuntu's) declare the HID API without C linkage.
extern "C" {
#include <hidsdi.h>
}

#include <cmath>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <algorithm>

#ifndef NFSDST_VERSION
#define NFSDST_VERSION "dev"  // set by build.sh from `git describe`
#endif

namespace {

// ---------------------------------------------------------------- logging / config
wchar_t g_dir[MAX_PATH];     // ...\scripts\  (folder of this .asi)
FILE* g_log = nullptr;

void logf(const char* fmt, ...) {
    if (!g_log) return;
    SYSTEMTIME t;
    GetLocalTime(&t);
    fprintf(g_log, "%02d:%02d:%02d.%03d ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds);
    va_list ap;
    va_start(ap, fmt);
    vfprintf(g_log, fmt, ap);
    va_end(ap);
    fputc('\n', g_log);
    fflush(g_log);
}

struct Config {
    int enabled = 1;
    // R2 / throttle
    int throttleMin = 0;          // resistance (0-8) when barely accelerating
    int throttleMax = 4;          // resistance at throttleFullAccel
    int throttleFullAccel = 8;    // m/s^2 (~0.8 g)
    int wheelspin = 1;            // 0 off, 1 extra resistance (F1 style), 2 vibration
    int wheelspinExtra = 3;       // extra resistance levels at full slip (mode 1)
    int wheelspinSlip = 15;       // slip ratio x100 where the wheelspin effect starts
    int wheelspinMinHz = 15, wheelspinMaxHz = 40;
    int revLimiter = 1;
    int revLimiterStart = 97;     // % of redline
    int revLimiterStrength = 2;
    int revLimiterHz = 30;
    // L2 / brake
    int brakeMin = 0;             // resistance (0-8) while rolling without braking
    int brakeMax = 7;             // resistance at brakeFullDecel
    int brakeFullDecel = 16;      // m/s^2 (NFS brakes reach ~-24 m/s^2)
    int brakeLock = 1;            // 0 off, 1 L2 stiffens when front wheels lock (F1 style), 2 ABS pulse
    int brakeLockMax = 8;         // resistance at full lock (mode 1)
    int brakeLockSlip = 15;       // negative slip ratio x100 where the wheel-lock effect starts
    int brakeLockMinHz = 12, brakeLockMaxHz = 35;
    // both triggers
    int shiftBlip = 1;
    int shiftBlipMs = 60;
    int shiftBlipStrength = 4;
    int shiftBlipHz = 20;
    int collision = 1;            // impact detection (rumble)
    int collisionTriggers = 0;    // 1 = also jolt the triggers on impact
    int collisionAccel = 30;      // m/s^2 jump away from the smoothed acceleration = impact
    int collisionMs = 300;
    int smoothing = 25;           // % of the new value blended in per update (100 = no smoothing)
    int effectHoldMs = 300;       // effects stay on this long after their condition ends
    // rumble motors
    int rumble = 1;
    int rumbleStrength = 100;     // % master volume
    int rumbleCollision = 100;
    int rumbleWheelspin = 50;
    int rumbleAbs = 60;
    int rumbleShift = 35;
    int rumbleEngine = 10;
    // misc
    int updateHz = 60;
    int logTelemetry = 0;
    int btWriteFullLength = 0;    // 1 = pad Bluetooth reports to the HID caps length
};
Config g_cfg;

int ini(const wchar_t* sec, const wchar_t* key, int def) {
    wchar_t path[MAX_PATH];
    swprintf(path, MAX_PATH, L"%lsNFSDualSenseTriggers.ini", g_dir);
    return (int)GetPrivateProfileIntW(sec, key, def, path);
}

void loadConfig() {
    Config& c = g_cfg;
    c.enabled = ini(L"General", L"Enabled", c.enabled);
    c.updateHz = ini(L"General", L"UpdateHz", c.updateHz);
    c.logTelemetry = ini(L"General", L"LogTelemetry", c.logTelemetry);
    c.btWriteFullLength = ini(L"General", L"BluetoothFullLengthWrites", c.btWriteFullLength);
    c.throttleMin = ini(L"Throttle", L"MinResistance", c.throttleMin);
    c.throttleMax = ini(L"Throttle", L"MaxResistance", c.throttleMax);
    c.throttleFullAccel = ini(L"Throttle", L"MaxResistanceAtAccel", c.throttleFullAccel);
    c.wheelspin = ini(L"Throttle", L"WheelspinMode", c.wheelspin);
    c.wheelspinExtra = ini(L"Throttle", L"WheelspinExtraResistance", c.wheelspinExtra);
    c.wheelspinSlip = ini(L"Throttle", L"WheelspinSlipPercent", c.wheelspinSlip);
    c.wheelspinMinHz = ini(L"Throttle", L"WheelspinMinFrequency", c.wheelspinMinHz);
    c.wheelspinMaxHz = ini(L"Throttle", L"WheelspinMaxFrequency", c.wheelspinMaxHz);
    c.revLimiter = ini(L"Throttle", L"RevLimiter", c.revLimiter);
    c.revLimiterStart = ini(L"Throttle", L"RevLimiterStartPercent", c.revLimiterStart);
    c.revLimiterStrength = ini(L"Throttle", L"RevLimiterStrength", c.revLimiterStrength);
    c.revLimiterHz = ini(L"Throttle", L"RevLimiterFrequency", c.revLimiterHz);
    c.brakeMin = ini(L"Brake", L"MinResistance", c.brakeMin);
    c.brakeMax = ini(L"Brake", L"MaxResistance", c.brakeMax);
    c.brakeFullDecel = ini(L"Brake", L"MaxResistanceAtDecel", c.brakeFullDecel);
    c.brakeLock = ini(L"Brake", L"WheelLockMode", c.brakeLock);
    c.brakeLockMax = ini(L"Brake", L"WheelLockResistance", c.brakeLockMax);
    c.brakeLockSlip = ini(L"Brake", L"AbsSlipPercent", c.brakeLockSlip);
    c.brakeLockMinHz = ini(L"Brake", L"AbsMinFrequency", c.brakeLockMinHz);
    c.brakeLockMaxHz = ini(L"Brake", L"AbsMaxFrequency", c.brakeLockMaxHz);
    c.shiftBlip = ini(L"Effects", L"ShiftBlip", c.shiftBlip);
    c.shiftBlipMs = ini(L"Effects", L"ShiftBlipMs", c.shiftBlipMs);
    c.shiftBlipStrength = ini(L"Effects", L"ShiftBlipStrength", c.shiftBlipStrength);
    c.shiftBlipHz = ini(L"Effects", L"ShiftBlipFrequency", c.shiftBlipHz);
    c.collision = ini(L"Effects", L"CollisionRumble", c.collision);
    c.collisionTriggers = ini(L"Effects", L"CollisionTriggerJolt", c.collisionTriggers);
    c.collisionAccel = ini(L"Effects", L"CollisionThreshold", c.collisionAccel);
    c.collisionMs = ini(L"Effects", L"CollisionMs", c.collisionMs);
    c.smoothing = ini(L"Effects", L"SmoothingPercent", c.smoothing);
    c.effectHoldMs = ini(L"Effects", L"EffectHoldMs", c.effectHoldMs);
    c.rumble = ini(L"Rumble", L"Enabled", c.rumble);
    c.rumbleStrength = ini(L"Rumble", L"MasterPercent", c.rumbleStrength);
    c.rumbleCollision = ini(L"Rumble", L"CollisionPercent", c.rumbleCollision);
    c.rumbleWheelspin = ini(L"Rumble", L"WheelspinPercent", c.rumbleWheelspin);
    c.rumbleAbs = ini(L"Rumble", L"AbsPercent", c.rumbleAbs);
    c.rumbleShift = ini(L"Rumble", L"ShiftPercent", c.rumbleShift);
    c.rumbleEngine = ini(L"Rumble", L"EnginePercent", c.rumbleEngine);
}

float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }
// linear map of v from [a,b] to [c,d], clamped
float mapf(float v, float a, float b, float c, float d) {
    if (b == a) return d;
    return c + (d - c) * clampf((v - a) / (b - a), 0.f, 1.f);
}

int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

// ---------------------------------------------------------------- trigger effects
// 11-byte effect blocks, format as documented by Nielk1's TriggerEffectGenerator.
struct Effect {
    uint8_t b[11] = {};
    bool operator==(const Effect& o) const { return memcmp(b, o.b, 11) == 0; }
    bool operator!=(const Effect& o) const { return !(*this == o); }
};

Effect effOff() {
    Effect e;
    e.b[0] = 0x05;
    return e;
}

// Resistance from `position` (0-9) to the end, strength 1-8.
Effect effFeedback(int position, int strength) {
    if (strength <= 0) return effOff();
    position = clampi(position, 0, 9);
    strength = clampi(strength, 1, 8);
    uint32_t force = 0;
    uint16_t active = 0;
    for (int i = position; i < 10; ++i) {
        force |= (uint32_t)((strength - 1) & 7) << (3 * i);
        active |= (uint16_t)(1u << i);
    }
    Effect e;
    e.b[0] = 0x21;
    e.b[1] = active & 0xFF;
    e.b[2] = active >> 8;
    e.b[3] = force & 0xFF;
    e.b[4] = (force >> 8) & 0xFF;
    e.b[5] = (force >> 16) & 0xFF;
    e.b[6] = (force >> 24) & 0xFF;
    return e;
}

// Vibration from `position` (0-9), amplitude 1-8, frequency in Hz (1-255).
Effect effVibration(int position, int amplitude, int hz) {
    if (amplitude <= 0 || hz <= 0) return effOff();
    position = clampi(position, 0, 9);
    amplitude = clampi(amplitude, 1, 8);
    uint32_t amp = 0;
    uint16_t active = 0;
    for (int i = position; i < 10; ++i) {
        amp |= (uint32_t)((amplitude - 1) & 7) << (3 * i);
        active |= (uint16_t)(1u << i);
    }
    Effect e;
    e.b[0] = 0x26;
    e.b[1] = active & 0xFF;
    e.b[2] = active >> 8;
    e.b[3] = amp & 0xFF;
    e.b[4] = (amp >> 8) & 0xFF;
    e.b[5] = (amp >> 16) & 0xFF;
    e.b[6] = (amp >> 24) & 0xFF;
    e.b[9] = (uint8_t)clampi(hz, 1, 255);
    return e;
}

// ---------------------------------------------------------------- DualSense HID
uint32_t crc32(const uint8_t* p, size_t n, uint32_t crc = 0xFFFFFFFFu) {
    for (size_t i = 0; i < n; ++i) {
        crc ^= p[i];
        for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
    }
    return crc;
}

struct DualSense {
    HANDLE h = INVALID_HANDLE_VALUE;
    bool bluetooth = false;
    USHORT outLen = 0;
    uint8_t seq = 0;
    std::wstring path;

    bool open() {
        GUID hidGuid;
        HidD_GetHidGuid(&hidGuid);
        HDEVINFO set = SetupDiGetClassDevsW(&hidGuid, nullptr, nullptr, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
        if (set == INVALID_HANDLE_VALUE) return false;
        SP_DEVICE_INTERFACE_DATA ifd{};
        ifd.cbSize = sizeof(ifd);
        bool found = false;
        for (DWORD i = 0; !found && SetupDiEnumDeviceInterfaces(set, nullptr, &hidGuid, i, &ifd); ++i) {
            DWORD need = 0;
            SetupDiGetDeviceInterfaceDetailW(set, &ifd, nullptr, 0, &need, nullptr);
            if (!need) continue;
            auto* det = (SP_DEVICE_INTERFACE_DETAIL_DATA_W*)calloc(1, need);
            det->cbSize = sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_W);
            if (SetupDiGetDeviceInterfaceDetailW(set, &ifd, det, need, nullptr, nullptr)) {
                HANDLE dev = CreateFileW(det->DevicePath, GENERIC_READ | GENERIC_WRITE,
                                         FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, 0, nullptr);
                if (dev != INVALID_HANDLE_VALUE) {
                    HIDD_ATTRIBUTES at{};
                    at.Size = sizeof(at);
                    bool sony = HidD_GetAttributes(dev, &at) && at.VendorID == 0x054C &&
                                (at.ProductID == 0x0CE6 || at.ProductID == 0x0DF2);
                    PHIDP_PREPARSED_DATA pp = nullptr;
                    HIDP_CAPS caps{};
                    if (sony && HidD_GetPreparsedData(dev, &pp)) {
                        HidP_GetCaps(pp, &caps);
                        HidD_FreePreparsedData(pp);
                        // Gamepad top-level collection only (usage page 1, usage 5)
                        if (caps.UsagePage == 0x01 && caps.Usage == 0x05 && caps.OutputReportByteLength > 0) {
                            h = dev;
                            outLen = caps.OutputReportByteLength;
                            bluetooth = caps.InputReportByteLength != 64;  // USB input report is 64 bytes
                            path = det->DevicePath;
                            found = true;
                            logf("DualSense found: PID %04X, %s, input %u / output %u bytes",
                                 at.ProductID, bluetooth ? "Bluetooth" : "USB",
                                 caps.InputReportByteLength, caps.OutputReportByteLength);
                        }
                    }
                    if (!found) CloseHandle(dev);
                }
            }
            free(det);
        }
        SetupDiDestroyDeviceInfoList(set);
        return found;
    }

    void close() {
        if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
        h = INVALID_HANDLE_VALUE;
    }

    bool write(const uint8_t* buf, DWORD len) {
        DWORD written = 0;
        return WriteFile(h, buf, len, &written, nullptr) && written > 0;
    }

    // Sends the two trigger blocks (valid_flag0 0x04 right, 0x08 left) and, if
    // withRumble, the two rumble motors (0x01 compatible vibration, 0x02 haptics
    // select, valid_flag2 0x04 improved rumble emulation). Lights are untouched.
    bool sendTriggers(const Effect& r2, const Effect& l2, bool withRumble = false,
                      uint8_t motorLeft = 0, uint8_t motorRight = 0) {
        if (h == INVALID_HANDLE_VALUE) return false;
        uint8_t common[47] = {};
        common[0] = 0x0C;
        if (withRumble) {
            common[0] |= 0x03;
            common[2] = motorRight;  // small / high-frequency motor
            common[3] = motorLeft;   // large / low-frequency motor
            common[38] = 0x04;
        }
        memcpy(common + 10, r2.b, 11);
        memcpy(common + 21, l2.b, 11);
        if (!bluetooth) {
            uint8_t buf[64] = {};
            buf[0] = 0x02;
            memcpy(buf + 1, common, sizeof(common));
            DWORD len = outLen ? outLen : 63;
            if (len > sizeof(buf)) len = sizeof(buf);
            return write(buf, len);
        }
        uint8_t buf[600] = {};
        buf[0] = 0x31;
        buf[1] = (uint8_t)((seq++ & 0x0F) << 4);
        buf[2] = 0x10;
        memcpy(buf + 3, common, sizeof(common));
        uint8_t seed = 0xA2;
        uint32_t c = crc32(&seed, 1);
        c = ~crc32(buf, 74, c);
        memcpy(buf + 74, &c, 4);
        DWORD len = 78;
        if (g_cfg.btWriteFullLength && outLen > 78 && outLen <= sizeof(buf)) len = outLen;
        if (write(buf, len)) return true;
        if (len == 78 && outLen > 78 && outLen <= sizeof(buf) && write(buf, outLen)) {
            logf("78-byte Bluetooth write failed; %u-byte write worked, using that from now on", outLen);
            g_cfg.btWriteFullLength = 1;
            return true;
        }
        return false;
    }
};

// ---------------------------------------------------------------- game memory
constexpr uintptr_t kModuleBase = 0x140000000;  // NFS16.exe has no ASLR
const uint32_t kChains[][6] = {
    // {module offset, deref offsets..., final offset}; 0xFFFFFFFF terminates
    {0x2C431A0, 0x28, 0x468, 0x4F00, 0xFFFFFFFF, 0},
    {0x2AFCB68, 0x28, 0x28, 0x468, 0x4F00, 0xFFFFFFFF},
    {0x2B30C80, 0x1C8, 0x338, 0x468, 0x4F00, 0xFFFFFFFF},
    {0x2B3B5A8, 0x70, 0x338, 0x468, 0x4F00, 0xFFFFFFFF},
    {0x2B52690, 0x78, 0x338, 0x468, 0x4F00, 0xFFFFFFFF},
    {0x2C13810, 0x1E8, 0x28, 0x468, 0x4F00, 0xFFFFFFFF},
};

bool rd(uintptr_t addr, void* out, size_t n) {
    SIZE_T got = 0;
    return ReadProcessMemory(GetCurrentProcess(), (LPCVOID)addr, out, n, &got) && got == n;
}

uintptr_t resolve(const uint32_t* chain) {
    uintptr_t p = kModuleBase + chain[0];
    for (int i = 1; i < 6; ++i) {
        if (chain[i] == 0xFFFFFFFF) break;
        bool last = (i == 5) || chain[i + 1] == 0xFFFFFFFF;
        uint64_t q = 0;
        if (!rd(p, &q, 8) || q < 0x10000 || q > 0x7FFFFFFFFFFFull) return 0;
        p = (uintptr_t)q + chain[i];
        if (last) return p;
    }
    return 0;
}

// Engine/wheel block, E = physics RPM. Read [E-0x80, E+0x2A0).
constexpr int kBlockStart = 0x80, kBlockSize = 0x320;
struct Telemetry {
    float rpm, speed, idle, redline, throttle;
    uint32_t gear;
    float wheelSpeed[4], slip[4];
};

bool readTelemetry(uintptr_t e, Telemetry& t) {
    uint8_t b[kBlockSize];
    if (!rd(e - kBlockStart, b, sizeof(b))) return false;
    auto f = [&](int off) { float v; memcpy(&v, b + kBlockStart + off, 4); return v; };
    t.idle = f(-0x80);
    t.redline = f(-0x78);
    memcpy(&t.gear, b + kBlockStart - 0x1C, 4);
    t.throttle = f(-0x14);
    t.rpm = f(0);
    t.speed = f(0x80);
    for (int i = 0; i < 4; ++i) {
        t.wheelSpeed[i] = f(0x11C + 0x18 * i);
        t.slip[i] = f(0x120 + 0x18 * i);
    }
    bool sane = t.idle > 300 && t.idle < 3000 && t.redline > 2000 && t.redline < 20000 &&
                t.idle == std::floor(t.idle) && t.redline == std::floor(t.redline) && t.gear <= 10 &&
                t.rpm > 0 && t.rpm < t.redline * 1.3f && std::isfinite(t.speed) && std::fabs(t.speed) < 150;
    return sane;
}

// ---------------------------------------------------------------- effect logic
// Design follows racing games with native DualSense support (GT7, F1) and the
// open-source Forza telemetry mods (ForzaDualSense, HorizonHaptics):
//  - triggers are released whenever the car is not actually being driven
//    (standing still without throttle, menus, pause, loading)
//  - brake resistance follows deceleration, throttle resistance follows acceleration
//  - wheel lock / ABS = L2 pulse, wheelspin = R2 buzz, both rising in frequency with slip
//  - short blips for gear changes, a jolt for impacts, smoothed resistance changes
// On/off switch with separate enter and stay conditions plus an off-delay, so an
// effect doesn't flicker when a value hovers around its threshold.
struct Latch {
    bool on = false;
    ULONGLONG onSince = 0, offSince = 0;
    bool update(bool enter, bool stay, ULONGLONG now, int holdMs) {
        if (!on) {
            if (enter) {
                on = true;
                onSince = now;
                offSince = 0;
            }
        } else if (stay) {
            offSince = 0;
        } else if (!offSince) {
            offSince = now;
        } else if (now - offSince >= (ULONGLONG)holdMs) {
            on = false;
        }
        return on;
    }
};

struct State {
    Latch spin, lock, limiter;
    float spinK = 0, lockK = 0;             // smoothed effect intensities 0..1
    bool init = false;
    uint32_t lastGear = 1;
    float lastSpeed = 0, accel = 0;         // accel: smoothed m/s^2 (+ = speeding up)
    ULONGLONG lastTick = 0;
    ULONGLONG blipUntil = 0, impactUntil = 0;
    float impact = 0;                       // 0..1 strength of the last impact
    float thrRes = 0, brkRes = 0;           // smoothed resistances
    int thrLevel = 0, brkLevel = 0;         // integer levels actually sent (with hysteresis)
    // pause detection: physics values bit-identical for a while while moving
    uint32_t lastBits[3] = {};
    ULONGLONG frozenSince = 0;
};

struct Output {
    Effect r2, l2;
    uint8_t motorLeft = 0, motorRight = 0;
    const char* why = "";
};

void computeEffects(const Telemetry& t, State& s, Output& o) {
    const Config& c = g_cfg;
    ULONGLONG now = GetTickCount64();
    o.r2 = effOff();
    o.l2 = effOff();
    o.motorLeft = o.motorRight = 0;

    float dt = s.init ? (float)(now - s.lastTick) / 1000.f : 0.f;
    float speed = std::fabs(t.speed);

    // --- pause / menu detection ------------------------------------------------
    uint32_t bits[3];
    memcpy(&bits[0], &t.rpm, 4);
    memcpy(&bits[1], &t.speed, 4);
    memcpy(&bits[2], &t.wheelSpeed[0], 4);
    bool same = s.init && memcmp(bits, s.lastBits, sizeof(bits)) == 0;
    memcpy(s.lastBits, bits, sizeof(bits));
    if (!same) s.frozenSince = 0;
    else if (!s.frozenSince) s.frozenSince = now;
    bool frozen = s.frozenSince && now - s.frozenSince > 250 && speed > 0.3f;

    // --- acceleration (m/s^2), with impact detection on the raw value ---------
    if (s.init && dt > 0.f && dt < 0.5f && !same) {
        float raw = (t.speed - s.lastSpeed) / dt;
        float jump = std::fabs(raw - s.accel);
        if (c.collision && jump > (float)c.collisionAccel && speed > 2.f) {
            s.impact = clampf(mapf(jump, (float)c.collisionAccel, (float)c.collisionAccel * 3.f, 0.35f, 1.f), 0.f, 1.f);
            s.impactUntil = now + (ULONGLONG)c.collisionMs;
        } else {
            s.accel += 0.2f * (clampf(raw, -30.f, 30.f) - s.accel);
        }
    }
    if (!same) {
        s.lastSpeed = t.speed;
        s.lastTick = now;
    }
    if (!s.init) {
        s.init = true;
        s.lastTick = now;
        s.lastSpeed = t.speed;
    }

    // gear changes between forward gears
    if (c.shiftBlip && t.gear >= 2 && s.lastGear >= 2 && t.gear != s.lastGear && speed > 1.f)
        s.blipUntil = now + (ULONGLONG)c.shiftBlipMs;
    s.lastGear = t.gear;

    bool idle = speed < 0.5f && t.throttle < 0.05f;
    if (frozen || idle) {
        s.thrRes = s.brkRes = 0;
        s.thrLevel = s.brkLevel = 0;
        s.spinK = s.lockK = 0;
        s.spin = s.lock = s.limiter = Latch{};
        o.why = frozen ? "paused" : "idle";
        return;
    }

    // slip ratios outside -1..1 only appear during crashes/spins: clamp them
    float slip[4];
    for (int i = 0; i < 4; ++i) slip[i] = std::isfinite(t.slip[i]) ? clampf(t.slip[i], -1.f, 1.f) : 0.f;
    float maxSpin = 0;
    for (int i = 0; i < 4; ++i) maxSpin = std::fmax(maxSpin, slip[i]);
    // brake lock: front wheels only (rear lock is usually the handbrake)
    float maxLock = std::fmax(0.f, std::fmax(-slip[0], -slip[1]));
    const float alpha = clampf(c.smoothing / 100.f, 0.01f, 1.f);
    float accelFwd = std::fmax(0.f, s.accel), decel = std::fmax(0.f, -s.accel);
    s.thrRes += alpha * (mapf(accelFwd, 0.f, (float)c.throttleFullAccel, (float)c.throttleMin, (float)c.throttleMax) - s.thrRes);
    s.brkRes += alpha * (mapf(decel, 0.f, (float)c.brakeFullDecel, (float)c.brakeMin, (float)c.brakeMax) - s.brkRes);

    bool impactNow = now < s.impactUntil, blip = now < s.blipUntil;
    bool impact = impactNow && c.collisionTriggers;  // trigger jolt (rumble uses impactNow)
    const float spinT = c.wheelspinSlip / 100.f, lockT = c.brakeLockSlip / 100.f;
    const float limitT = t.redline * (float)c.revLimiterStart / 100.f;
    bool spinning = c.wheelspin &&
        s.spin.update(t.throttle > 0.2f && maxSpin > spinT, t.throttle > 0.1f && maxSpin > spinT * 0.5f, now, c.effectHoldMs);
    bool locking = c.brakeLock &&
        s.lock.update(speed > 3.f && s.accel < -1.f && maxLock > lockT, speed > 2.f && maxLock > lockT * 0.5f, now, c.effectHoldMs);
    bool limiter = c.revLimiter &&
        s.limiter.update(t.rpm >= limitT && t.throttle > 0.5f, t.rpm >= limitT * 0.96f && t.throttle > 0.3f, now, c.effectHoldMs);

    // intensities glide instead of jumping
    s.spinK += 0.15f * ((spinning ? mapf(maxSpin, spinT, 1.f, 0.f, 1.f) : 0.f) - s.spinK);
    s.lockK += 0.25f * ((locking ? mapf(maxLock, lockT, 1.f, 0.f, 1.f) : 0.f) - s.lockK);

    // --- R2 (throttle) ----------------------------------------------------------
    if (impact) {
        o.r2 = effVibration(0, (int)std::lround(mapf(s.impact, 0.f, 1.f, 4.f, 8.f)), 40);
        o.why = "impact";
    } else if (blip) {
        o.r2 = effVibration(0, c.shiftBlipStrength, c.shiftBlipHz);
        o.why = "shift";
    } else if (spinning && c.wheelspin == 2) {
        // vibration mode: amplitude/frequency quantised coarsely so the motor isn't restarted constantly
        int amp = 2 + 2 * (int)std::lround(s.spinK * 2.f);
        int hz = c.wheelspinMinHz + (int)std::lround(s.spinK * 2.f) * (c.wheelspinMaxHz - c.wheelspinMinHz) / 2;
        o.r2 = effVibration(2, amp, hz);
        o.why = "wheelspin";
    } else if (limiter) {
        o.r2 = effVibration(4, c.revLimiterStrength, c.revLimiterHz);
        o.why = "limiter";
    } else {
        float target = s.thrRes + (spinning && c.wheelspin == 1 ? s.spinK * (float)c.wheelspinExtra : 0.f);
        if (std::fabs(target - (float)s.thrLevel) > 0.65f) s.thrLevel = clampi((int)std::lround(target), 0, 8);
        o.r2 = effFeedback(1, s.thrLevel);
        o.why = spinning ? "wheelspin" : "drive";
    }

    // --- L2 (brake) -------------------------------------------------------------
    if (impact) {
        o.l2 = effVibration(0, (int)std::lround(mapf(s.impact, 0.f, 1.f, 4.f, 8.f)), 40);
    } else if (locking && c.brakeLock == 2) {
        // ABS pulse, quantised coarsely so the motor isn't restarted constantly
        int step = (int)std::lround(s.lockK * 2.f);
        o.l2 = effVibration(3, 4 + 2 * step, c.brakeLockMinHz + step * (c.brakeLockMaxHz - c.brakeLockMinHz) / 2);
    } else {
        // brake resistance, rising towards WheelLockResistance as the front wheels lock
        float target = s.brkRes;
        if (c.brakeLock == 1) target += s.lockK * std::fmax(0.f, (float)c.brakeLockMax - s.brkRes);
        if (std::fabs(target - (float)s.brkLevel) > 0.65f) s.brkLevel = clampi((int)std::lround(target), 0, 8);
        o.l2 = effFeedback(1, s.brkLevel);
    }

    // --- rumble motors ------------------------------------------------------------
    if (c.rumble) {
        float master = clampf(c.rumbleStrength / 100.f, 0.f, 2.f);
        float left = 0, right = 0;
        if (impactNow) {
            float fade = (float)(s.impactUntil - now) / (float)std::max(1, c.collisionMs);
            left = std::fmax(left, (0.5f + 0.5f * s.impact) * fade * c.rumbleCollision / 100.f);
            right = std::fmax(right, (0.3f + 0.7f * s.impact) * fade * c.rumbleCollision / 100.f);
        }
        if (blip) left = std::fmax(left, 0.6f * c.rumbleShift / 100.f);
        if (spinning)
            right = std::fmax(right, mapf(s.spinK, 0.f, 1.f, 0.2f, 0.8f) * c.rumbleWheelspin / 100.f);
        if (locking && ((now / 50) & 1)) left = std::fmax(left, 0.7f * c.rumbleAbs / 100.f);  // ~10 Hz on/off
        float rev = clampf((t.rpm - t.idle) / std::fmax(1.f, t.redline - t.idle), 0.f, 1.f);
        right = std::fmax(right, (0.05f + 0.25f * rev) * t.throttle * c.rumbleEngine / 100.f);
        o.motorLeft = (uint8_t)clampf(left * master * 255.f, 0.f, 255.f);
        o.motorRight = (uint8_t)clampf(right * master * 255.f, 0.f, 255.f);
    }
}

// ---------------------------------------------------------------- worker
DWORD WINAPI worker(LPVOID) {
    logf("NFSDualSenseTriggers %s started", NFSDST_VERSION);
    loadConfig();
    if (!g_cfg.enabled) {
        logf("disabled in NFSDualSenseTriggers.ini");
        return 0;
    }
    DualSense ds;
    State st;
    Effect curR2 = effOff(), curL2 = effOff();
    uint8_t curML = 0, curMR = 0;
    const char* lastWhy = "";
    bool haveCar = false, sentOnce = false;
    uintptr_t block = 0;
    int chainUsed = -1;
    ULONGLONG lastSend = 0, lastFind = 0, lastResolve = 0, lastTelemetryLog = 0;
    int sendFailures = 0;
    const DWORD sleepMs = (DWORD)(1000 / clampi(g_cfg.updateHz, 10, 250));

    for (;;) {
        ULONGLONG now = GetTickCount64();
        if (ds.h == INVALID_HANDLE_VALUE && now - lastFind > 3000) {
            lastFind = now;
            if (!ds.open()) {
                static bool warned = false;
                if (!warned) logf("no DualSense found yet (retrying every 3 s; Steam Input must be off for this game)");
                warned = true;
            } else {
                sentOnce = false;
            }
        }

        Telemetry t{};
        bool ok = block && readTelemetry(block, t);
        if (!ok && now - lastResolve > 500) {
            lastResolve = now;
            block = 0;
            for (int i = 0; i < (int)(sizeof(kChains) / sizeof(kChains[0])); ++i) {
                uintptr_t e = resolve(kChains[i]);
                if (e && readTelemetry(e, t)) {
                    block = e;
                    if (chainUsed != i) logf("car data found via chain %d at %p (idle %.0f, redline %.0f)", i, (void*)e, t.idle, t.redline);
                    chainUsed = i;
                    ok = true;
                    break;
                }
            }
        }
        if (ok != haveCar) {
            logf(ok ? "car data available" : "no car data (menu/loading): triggers released");
            haveCar = ok;
            st = State{};
        }

        Output out;
        out.r2 = effOff();
        out.l2 = effOff();
        out.why = "no car";
        if (ok) computeEffects(t, st, out);
        if (strcmp(out.why, lastWhy) != 0 && (!strcmp(out.why, "idle") || !strcmp(out.why, "paused") ||
                                               !strcmp(out.why, "no car") || !strcmp(lastWhy, "idle") ||
                                               !strcmp(lastWhy, "paused") || !strcmp(lastWhy, "no car"))) {
            logf("state: %s", out.why);
        }
        lastWhy = out.why;

        if (g_cfg.logTelemetry && ok && now - lastTelemetryLog > 500) {
            lastTelemetryLog = now;
            logf("%-9s %3.0f km/h rpm %4.0f/%4.0f gear %u thr %.2f acc %+5.1f slip %+.2f %+.2f %+.2f %+.2f -> R2 %02X/%u L2 %02X/%u rumble %u/%u",
                 out.why, t.speed * 3.6f, t.rpm, t.redline, t.gear, t.throttle, st.accel,
                 t.slip[0], t.slip[1], t.slip[2], t.slip[3], out.r2.b[0], out.r2.b[3], out.l2.b[0], out.l2.b[3],
                 out.motorLeft, out.motorRight);
        }

        // send on change, plus a keep-alive every second
        bool changed = out.r2 != curR2 || out.l2 != curL2 || out.motorLeft != curML || out.motorRight != curMR;
        if (ds.h != INVALID_HANDLE_VALUE && (!sentOnce || changed || now - lastSend > 1000)) {
            if (ds.sendTriggers(out.r2, out.l2, g_cfg.rumble != 0, out.motorLeft, out.motorRight)) {
                if (!sentOnce) logf("first report sent");
                curR2 = out.r2;
                curL2 = out.l2;
                curML = out.motorLeft;
                curMR = out.motorRight;
                lastSend = now;
                sentOnce = true;
                sendFailures = 0;
            } else if (++sendFailures >= 10) {
                logf("writes to the controller keep failing (error %lu); reconnecting", GetLastError());
                ds.close();
                sendFailures = 0;
            }
        }
        Sleep(sleepMs);
    }
}

bool g_started = false;

void start() {
    if (g_started) return;
    g_started = true;
    wchar_t logPath[MAX_PATH];
    swprintf(logPath, MAX_PATH, L"%lsNFSDualSenseTriggers.log", g_dir);
    g_log = _wfopen(logPath, L"w");
    HANDLE th = CreateThread(nullptr, 0, worker, nullptr, 0, nullptr);
    if (th) CloseHandle(th);
}

}  // namespace

extern "C" __declspec(dllexport) void InitializeASI() { start(); }

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(inst);
        GetModuleFileNameW(inst, g_dir, MAX_PATH);
        wchar_t* slash = wcsrchr(g_dir, L'\\');
        if (slash) slash[1] = 0;
    }
    return TRUE;
}
