#!/usr/bin/env python3
# WD My Cloud EX2100 - hardware service
# Controls the fan, power LED, bay LEDs and the power button through the
# on-board microcontroller (serial port /dev/ttyS1, 115200 baud).
#
# Frame format (7 bytes): FA <b1> <b2> <b3> <b4> <b5> FB, sent byte by byte.
# The microcontroller answers with the acknowledge frame FA 30 00 00 00 00 FB.
import os
import re
import sys
import time
import glob
import termios
import signal
import subprocess

# Optional setting in /etc/default/ex2100 (KEY=VALUE lines):
#   SPINDOWN_MINUTES=20   put hard disks in the bays to sleep after 20 minutes without access
#                         (default 0 = never; SSDs are not touched)

PORT = '/dev/ttyS1'
BAUD = termios.B115200
POLL = 15                       # seconds between two main loop runs
# main() uses time.monotonic(): the clock may jump when the network time is set after the start

# --- fan -------------------------------------------------------------
FAN_LEVELS = [80, 110, 150, 200, 255]   # fan value (0-255) per level
DISK_UP = [38, 42, 46, 50]              # disk temperature (C) at which the next level starts
SOC_UP = [58, 66, 74, 82]               # processor temperature (C) at which the next level starts
HYST = 3                                # degrees below the threshold before going down again
SAFE_FAN = 200                          # fan value if no temperature can be read
SMART_POLL = 600                        # seconds between two SMART checks
SMART_RETRY = 15                        # seconds until a new disk is asked again if SMART gave no answer yet
SMART_RETRIES = 6                       # how often to ask again after a bay changed

# --- power button ----------------------------------------------------
BUTTON_LONG = 250                       # frames (about 100 per second) = long press, about 2.5 s

# --- power LED thresholds (degrees C) ---------------------------------
DISK_WARN, DISK_CRIT, DISK_SHUTDOWN = 50, 57, 62
SOC_WARN, SOC_CRIT, SOC_SHUTDOWN = 85, 95, 105
SHUTDOWN_COUNT = 3                      # consecutive checks above the shutdown threshold
FAN_MIN_RPM = 800
FILL_WARN, FILL_ERROR = 90, 98          # data disk usage in percent
SLOW_EVERY = 4                          # monit, network and usage are checked every n-th run
NET_COUNT = 2                           # slow checks without link before the LED warns
BOOT_GRACE = 120                        # seconds after boot in which monit problems are ignored (services are still starting)
BOOT_MAX = 300                          # stop the start-up blinking after this many seconds at the latest
RESOURCE_MIN = 300                      # seconds a monit load / memory limit must last before the LED warns

BACKUP_FLAG = '/run/ex2100-backup-running'    # create this file while a backup runs (LED green)
UPDATE_FLAG = '/run/ex2100-update-running'    # created by apt while packages are installed
UPDATE_MAX_AGE = 7200                         # ignore the flag after two hours
UPDATE_COLORS = ['blue', 'green', 'orange', 'red']
UPDATE_STEP = 1.0                             # seconds per color while updating

MONIT_OK = ('ok', 'running', 'accessible', 'online', 'status ok', 'not monitored',
            'waiting', 'initializing', 'monitored')

# power LED colors: (red, green, blue) channel mode, 0 = off, 1 = on, 2 = blinking
COLORS = {
    'blue': (0, 0, 1),
    'blue_blink': (0, 0, 2),        # starting up or shutting down
    'green': (0, 1, 0),
    'orange': (1, 1, 0),
    'red': (1, 0, 0),
    'red_blink': (2, 0, 0),
}

# microcontroller bay number -> SATA port (bay 1 = number 1, bay 2 = number 0)
BAYS = {1: 'platform-f10a8000.sata-ata-2', 0: 'platform-f10a8000.sata-ata-1'}


def log(*a):
    print(*a, flush=True)


def spindown_minutes():
    try:
        for line in open('/etc/default/ex2100'):
            k, _, v = line.partition('=')
            if k.strip() == 'SPINDOWN_MINUTES':
                return int(v.strip().strip('"\''))
    except (OSError, ValueError):
        pass
    return 0


class Sleeper:
    # Reading the temperature resets the sleep timer inside many hard disks, so they never sleep by
    # themselves. This class looks at the real reads and writes and sends the disk to sleep.
    # A sleeping disk is not asked for its temperature or SMART state. Any access wakes it.
    CHECK = 600                 # seconds between two looks whether something woke the disk

    def __init__(self, minutes):
        self.limit = minutes * 60
        self.disks = {}         # name -> [sectors, time of last access, asleep, next check]

    @staticmethod
    def sectors(name):
        f = open('/sys/block/%s/stat' % name).read().split()
        return int(f[2]) + int(f[6])

    @staticmethod
    def hdparm(option, name):
        try:
            r = subprocess.run(['hdparm', option, '/dev/' + name], capture_output=True, text=True, timeout=60)
        except Exception as e:
            log('hdparm failed:', e)
            return None
        return r.stdout if r.returncode == 0 else None

    def asleep(self, name):
        return name in self.disks and self.disks[name][2]

    def update(self, devs):
        if self.limit <= 0:
            return
        now = time.monotonic()
        names = set()
        for dev in devs.values():
            if not dev:
                continue
            name = os.path.basename(dev)
            try:
                if open('/sys/block/%s/queue/rotational' % name).read().strip() != '1':
                    continue
                count = self.sectors(name)
            except (OSError, ValueError, IndexError):
                continue
            names.add(name)
            d = self.disks.setdefault(name, [count, now, False, 0])
            if count != d[0]:
                if d[2]:
                    log('Disk', name, 'woke up,', count - d[0], 'sectors read or written')
                d[0], d[1], d[2] = count, now, False
            elif d[2]:
                if now >= d[3]:
                    d[3] = now + self.CHECK
                    if 'active' in (self.hdparm('-C', name) or ''):
                        log('Disk', name, 'is running without any read or write')
                        d[1], d[2] = now, False
            elif now - d[1] >= self.limit:
                if self.hdparm('-y', name) is not None:
                    log('Disk', name, 'not used, going to sleep')
                    d[2], d[3] = True, now + self.CHECK
                else:
                    log('Disk', name, 'could not be sent to sleep')
                    d[1] = now
        for name in set(self.disks) - names:
            del self.disks[name]


def read_temps(sleeper=None):
    disks = []
    soc = None
    for d in sorted(glob.glob('/sys/class/hwmon/hwmon*')):
        try:
            name = open(d + '/name').read().strip()
            if name == 'drivetemp' and sleeper and any(
                    sleeper.asleep(b) for b in os.listdir(d + '/device/block')):
                continue
            t = int(open(d + '/temp1_input').read()) / 1000.0
        except Exception:
            continue
        if name == 'drivetemp':
            disks.append(t)
        elif name.endswith('.thermal'):
            soc = t
    return disks, soc


def smart_status(dev):
    # 0 = ok, 1 = warning values (bay LED solid red), 2 = test failed (bay LED blinks red),
    # None = unknown or disk in standby
    try:
        r = subprocess.run(['smartctl', '-n', 'standby', '-H', dev],
                           capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    if 'STANDBY' in r.stdout.upper() or 'STANDBY' in r.stderr.upper():
        return None
    rc = r.returncode
    if rc & 2 and not rc & 8:
        return None
    if rc & 8:
        return 2
    if rc & (16 | 32 | 64 | 128):
        return 1 if rc & (16 | 32) else 0
    return 0


def monit_state():
    # None = unknown, 0 = all ok, 1 = a service has a problem, 2 = a file system or mount has a problem
    try:
        r = subprocess.run(['monit', 'summary'], capture_output=True, text=True, timeout=20)
    except Exception:
        return None, []
    if r.returncode != 0:
        return None, []
    state = 0
    problems = []
    for line in r.stdout.splitlines():
        m = re.match(r'^\s*(\S+)\s+(.+?)\s{2,}(\S+)\s*$', line)
        if not m or m.group(1) == 'Service':
            continue
        name, status, kind = m.group(1), m.group(2).strip().lower(), m.group(3)
        if status.startswith(MONIT_OK):
            continue
        problems.append(name + ': ' + status)
        resource = kind.lower() == 'system' and 'resource limit' in status
        if kind.lower() == 'filesystem' or name.startswith('mountpoint_'):
            state = 2
        elif resource:
            if state == 0:
                state = 3       # only a load / memory limit: counts after RESOURCE_MIN seconds
        elif state in (0, 3):
            state = 1
    return state, problems


def uptime():
    try:
        with open('/proc/uptime') as f:
            return float(f.read().split()[0])
    except Exception:
        return 9999.0


def booting():
    # True until systemd has started everything (web interface, shares and so on)
    if uptime() > BOOT_MAX:
        return False
    try:
        r = subprocess.run(['systemctl', 'is-system-running'], capture_output=True, text=True, timeout=10)
    except Exception:
        return True
    return r.stdout.strip() not in ('running', 'degraded', 'maintenance', 'stopping')


def network_ok():
    for n in ('eth0', 'eth1'):
        try:
            if open('/sys/class/net/%s/carrier' % n).read().strip() == '1':
                return True
        except Exception:
            pass
    return False


def max_fill_percent():
    # highest usage of all mounted data disks, in percent
    highest = 0.0
    for line in open('/proc/mounts'):
        parts = line.split()
        if len(parts) > 1 and parts[1].startswith('/srv/dev-disk-by-'):
            try:
                v = os.statvfs(parts[1])
            except Exception:
                continue
            if v.f_blocks:
                used = v.f_blocks - v.f_bfree
                highest = max(highest, 100.0 * used / (used + v.f_bavail))
    return highest


def update_running():
    try:
        return time.time() - os.path.getmtime(UPDATE_FLAG) < UPDATE_MAX_AGE
    except OSError:
        return False


def bay_devices():
    result = {}
    for n, path in BAYS.items():
        p = '/dev/disk/by-path/' + path
        result[n] = os.path.realpath(p) if os.path.exists(p) else None
    return result


def next_index(value, ups, idx):
    while idx < len(ups) and value >= ups[idx]:
        idx += 1
    while idx > 0 and value < ups[idx - 1] - HYST:
        idx -= 1
    return idx


class Mcu:
    def __init__(self):
        self.fd = os.open(PORT, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        a = termios.tcgetattr(self.fd)
        a[0] = 0
        a[1] = 0
        a[3] = 0
        a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        a[4] = BAUD
        a[5] = BAUD
        a[6][termios.VMIN] = 0
        a[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW, a)
        self.chan = [None, None, None]      # last mode sent to the red, green and blue channel

    def send(self, frame):
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        for x in frame:
            os.write(self.fd, bytes([x]))
            time.sleep(0.0002)
        time.sleep(0.4)
        try:
            return os.read(self.fd, 64)
        except BlockingIOError:
            return b''

    def fan_set(self, value):
        r = self.send(bytes([0xfa, 0x02, 0x00, value, 0x00, 0x00, 0xfb]))
        return b'\xfa\x30' in r

    def fan_rpm(self):
        r = self.send(bytes([0xfa, 0x02, 0x01, 0x00, 0x00, 0x00, 0xfb]))
        if len(r) >= 7 and r[0] == 0xfa and r[1] == 0x02 and r[5] > 0:
            return int(300000 / r[5])
        return None

    def device_ready(self):
        # needed before the microcontroller reports power button frames
        r = self.send(bytes([0xfa, 0x03, 0x01, 0x00, 0x00, 0x00, 0xfb]))
        return b'\xfa\x30' in r

    def button_frames(self):
        # counts power button frames (FA 21 ... FB) that are waiting in the input
        try:
            r = os.read(self.fd, 1024)
        except BlockingIOError:
            return 0
        return r.count(bytes([0xfa, 0x21, 0x00, 0x00, 0x00, 0x00, 0xfb]))

    def power_led_blink_blue(self):
        r = self.send(bytes([0xfa, 0x03, 0x06, 0x02, 0x00, 0x02, 0xfb]))
        self.chan[2] = 2
        return b'\xfa\x30' in r

    def bay_led(self, n, v):
        # v: 0 = off, 1 = solid red, 2 = blinking red
        r = self.send(bytes([0xfa, 0x05, 0x01, n, 0x01, v, 0xfb]))
        return b'\xfa\x30' in r

    def power_led(self, name):
        # Every channel is a separate frame, so a color change always passes through a
        # mixed color for a moment. To keep that moment short and harmless, only channels
        # that really change are sent, and channels that switch on go before those that
        # switch off (a short white or cyan instead of a stray green or red).
        ok = True
        wanted = COLORS[name]
        order = sorted(range(3), key=lambda ch: wanted[ch] == 0)
        for ch in order:
            v = wanted[ch]
            if self.chan[ch] == v:
                continue
            r = self.send(bytes([0xfa, 0x03, 0x06, ch, 0x00, v, 0xfb]))
            if b'\xfa\x30' in r:
                self.chan[ch] = v
            else:
                ok = False
        return ok


def leds_demo():
    mcu = Mcu()
    try:
        for name in ('blue', 'green', 'orange', 'red', 'red_blink', 'blue'):
            log('Now:', name, mcu.power_led(name))
            time.sleep(6)
    finally:
        mcu.power_led('blue')
        log('Done, power LED is blue again')


def test():
    disks, soc = read_temps()
    log('Disks:', disks, 'Processor:', soc)
    for n, dev in sorted(bay_devices().items()):
        log('Bay number', n, 'device', dev, 'SMART', smart_status(dev) if dev else '-')
    log('Monit:', monit_state())
    log('Network link:', network_ok())
    log('Highest data disk usage: %.1f %%' % max_fill_percent())
    di = max([next_index(t, DISK_UP, 0) for t in disks] + [0])
    si = next_index(soc, SOC_UP, 0) if soc is not None else 0
    lvl = max(di, si)
    log('Disk level', di, 'processor level', si, '-> fan value', FAN_LEVELS[lvl])


def main():
    mcu = Mcu()

    def stop(sig, frm):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log('DeviceReady:', mcu.device_ready())
    starting = booting()
    led_now = 'blue_blink' if starting else 'blue'
    boot_check = 0
    log('Power LED', led_now + ':', mcu.power_led(led_now))
    sleeper = Sleeper(spindown_minutes())
    log('Hard disk sleep after minutes (0 = never):', sleeper.limit // 60)
    di = 0
    si = 0
    current_fan = None
    failures = 0
    loops = 0
    smart_last = -SMART_POLL
    bay_state = {}
    bays_seen = None
    fresh = set()
    retries = 0
    button = 0
    button_time = 0
    shutdown_count = 0
    fan_failures = 0
    in_update = False
    update_idx = 0
    update_next = 0
    slow = 0
    monit_st = 0
    monit_pr = []
    grace_over = False
    res_since = None
    net_down = 0
    fill = 0.0
    try:
        while True:
            devs = bay_devices()
            sleeper.update(devs)
            disks, soc = read_temps(sleeper)
            if not disks and soc is None:
                fan = SAFE_FAN
            else:
                di = next_index(max(disks), DISK_UP, di) if disks else 0
                si = next_index(soc, SOC_UP, si) if soc is not None else 0
                fan = FAN_LEVELS[max(di, si)]
            if devs != bays_seen:
                # a disk was inserted, removed or swapped: check it right away
                for n in devs:
                    if bays_seen is None or bays_seen.get(n) != devs[n]:
                        fresh.add(n)
                if bays_seen is not None:
                    log('Bays changed:', devs)
                bays_seen = devs
                smart_last = -SMART_POLL
                retries = SMART_RETRIES
            if time.monotonic() - smart_last >= SMART_POLL:
                smart_last = time.monotonic()
                unknown = False
                for n, dev in devs.items():
                    if dev and n in bay_state and sleeper.asleep(os.path.basename(dev)):
                        continue
                    st = smart_status(dev) if dev else 0
                    if st is None:
                        unknown = True
                        st = 0 if n in fresh else bay_state.get(n, 0)
                    else:
                        fresh.discard(n)
                    if bay_state.get(n) != st:
                        ok = mcu.bay_led(n, {0: 0, 1: 1, 2: 2}[st])
                        log('Bay', n, 'SMART state', st, 'LED set:', ok)
                        bay_state[n] = st
                if unknown and retries > 0:
                    # a new disk may not answer yet: ask again soon instead of in 10 minutes
                    retries -= 1
                    smart_last = time.monotonic() - SMART_POLL + SMART_RETRY
            if fan != current_fan or loops % 20 == 0:
                ok = mcu.fan_set(fan)
                if not ok:
                    failures += 1
                    log('Fan value not acknowledged:', fan)
                else:
                    failures = 0
                if fan != current_fan:
                    log('Fan', fan, 'disks', disks, 'processor', soc, 'rpm', mcu.fan_rpm())
                current_fan = fan
            loops += 1
            if loops % 4 == 0:
                rpm = mcu.fan_rpm()
                fan_failures = fan_failures + 1 if (rpm is None or rpm < FAN_MIN_RPM) else 0
            if not grace_over and uptime() >= BOOT_GRACE:
                grace_over = True
                slow = 0                # read monit right away when the grace time ends
            if slow % SLOW_EVERY == 0:
                st, pr = monit_state()
                if st == 3 and os.path.exists(BACKUP_FLAG):
                    # a running backup causes load for a long time: keep the LED green
                    st = 0
                    res_since = None
                elif st == 3:
                    # a short load peak is normal (copying, backup, transfers): warn only if it lasts
                    if res_since is None:
                        res_since = time.monotonic()
                    if time.monotonic() - res_since >= RESOURCE_MIN:
                        st = 1
                    else:
                        st = 0
                elif st is not None:
                    res_since = None
                if st is not None and grace_over:
                    monit_st, monit_pr = st, pr
                net_down = 0 if network_ok() else net_down + 1
                fill = max_fill_percent()
            slow += 1
            tmax = max(disks) if disks else 0
            smax = soc if soc is not None else 0
            too_hot_crit = tmax > DISK_CRIT or smax > SOC_CRIT or fan_failures >= 2
            shutdown_now = tmax > DISK_SHUTDOWN or smax > SOC_SHUTDOWN
            shutdown_count = shutdown_count + 1 if shutdown_now else 0
            if shutdown_count >= SHUTDOWN_COUNT:
                log('Too hot: disks', disks, 'processor', soc, '- shutting down')
                mcu.power_led('red_blink')
                subprocess.run(['systemctl', 'poweroff'])
                time.sleep(600)
            reasons = []
            if too_hot_crit:
                want = 'red_blink'
                reasons.append('critical: disks %s processor %s fan failures %d' % (disks, soc, fan_failures))
            elif fill > FILL_ERROR or monit_st == 2:
                want = 'red'
                if fill > FILL_ERROR:
                    reasons.append('data disk %.1f %% full' % fill)
                if monit_st == 2:
                    reasons.append('monit file system: %s' % monit_pr)
            elif (tmax > DISK_WARN or smax > SOC_WARN or fill > FILL_WARN or monit_st == 1
                  or net_down >= NET_COUNT):
                want = 'orange'
                if tmax > DISK_WARN or smax > SOC_WARN:
                    reasons.append('warm: disks %s processor %s' % (disks, soc))
                if fill > FILL_WARN:
                    reasons.append('data disk %.1f %% full' % fill)
                if monit_st == 1:
                    reasons.append('monit: %s' % monit_pr)
                if net_down >= NET_COUNT:
                    reasons.append('network link down')
            elif os.path.exists(BACKUP_FLAG):
                want = 'green'
            else:
                want = 'blue_blink' if starting else 'blue'
            if want != led_now:
                log('Power LED', want, '|'.join(reasons), mcu.power_led(want))
                led_now = want
            end = time.monotonic() + POLL
            while time.monotonic() < end:
                n = mcu.button_frames()
                if starting and time.monotonic() >= boot_check:
                    boot_check = time.monotonic() + 2
                    starting = booting()
                    if not starting:
                        log('Start-up finished after %d seconds' % uptime())
                        break
                if update_running():
                    if not in_update:
                        in_update = True
                        log('Package update running: power LED cycles colors, power button locked')
                    button = 0
                    if time.monotonic() >= update_next:
                        mcu.power_led(UPDATE_COLORS[update_idx % len(UPDATE_COLORS)])
                        update_idx += 1
                        update_next = time.monotonic() + UPDATE_STEP
                    time.sleep(0.05)
                    continue
                if in_update:
                    in_update = False
                    led_now = None
                    log('Package update finished')
                    break
                if n:
                    button += n
                    button_time = time.monotonic()
                    if button >= BUTTON_LONG:
                        log('Power button held, shutting down')
                        mcu.power_led_blink_blue()
                        subprocess.run(['systemctl', 'poweroff'])
                        time.sleep(600)
                elif button and time.monotonic() - button_time > 0.6:
                    log('Short power button press:', button, 'frames')
                    button = 0
                time.sleep(0.05)
    finally:
        try:
            mcu.fan_set(150)
        except Exception:
            pass


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--test':
        test()
    elif len(sys.argv) > 1 and sys.argv[1] == '--leds':
        leds_demo()
    else:
        main()
