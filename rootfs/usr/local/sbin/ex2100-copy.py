#!/usr/bin/env python3
# WD My Cloud EX2100 - One Touch Copy
# Copies new files from a medium in the front USB port to "<data disk>/USB Import/<label>/"
# when the front copy button is pressed. The copy LED shows what is going on:
#   solid blue    = a medium was detected and the NAS is ready (press the button to copy)
#   blue blinking = copying
#   solid blue for 10 s, then off = done, new files copied
#   violet blinking for 10 s, then off = done, nothing new to copy
#   red blinking for 10 s, then off = error
# After a finished copy the LED stays off until the medium is removed and a medium is inserted.
#
# Optional settings in /etc/default/ex2100 (KEY=VALUE lines):
#   DATA_MOUNT=/srv/dev-disk-by-uuid-...   data disk to copy to (default: first one found)
#   COPY_FOLDER=USB Import                 folder on the data disk (default: USB Import)
import os
import sys
import time
import glob
import queue
import threading
import subprocess

FRONT = 'platform-f10f8000.usb3-usb'     # front USB port (hub)
MOUNT = '/mnt/usbcopy'
CHIP = 'gpiochip1'
BUTTON = '12'                            # GPIO 44 = chip 1 line 12 (input, active low)
LED_BLUE = '16'
LED_RED = '17'
RESULT_TIME = 10                         # seconds the result is shown on the LED
IDLE_POLL = 3                            # seconds between two looks for a medium in the front port
EXCLUDE = ['.DS_Store', '._*', 'System Volume Information', '$RECYCLE.BIN', '.Trashes',
           '.Trash-*', '.Spotlight-V100', '.fseventsd', '.TemporaryItems']


def log(*a):
    print(*a, flush=True)


def settings():
    s = {}
    try:
        for line in open('/etc/default/ex2100'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                s[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return s


def data_mount():
    s = settings()
    if s.get('DATA_MOUNT'):
        return s['DATA_MOUNT']
    for line in open('/proc/mounts'):
        parts = line.split()
        if len(parts) > 1 and parts[1].startswith('/srv/dev-disk-by-'):
            return parts[1]
    return None


def led(blue, red):
    subprocess.run(['gpioset', CHIP, LED_BLUE + '=' + str(blue), LED_RED + '=' + str(red)],
                   check=False)


class Blinker:
    def __init__(self, blue, red):
        self.blue = blue
        self.red = red
        self.stop = threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True)

    def run(self):
        on = True
        while not self.stop.is_set():
            led(self.blue if on else 0, self.red if on else 0)
            on = not on
            self.stop.wait(0.5)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.t.join()


def blkid(dev, field):
    r = subprocess.run(['blkid', '-s', field, '-o', 'value', dev],
                       capture_output=True, text=True)
    return r.stdout.strip()


def front_media():
    parts = {}
    for p in sorted(glob.glob('/dev/disk/by-path/' + FRONT + '*')):
        dev = os.path.realpath(p)
        if '-part' in p:
            parts[dev] = True
        else:
            parts.setdefault(dev, False)
    whole = [d for d, is_part in parts.items() if not is_part and not any(
        t != d and t.startswith(d) for t in parts)]
    partitions = [d for d, is_part in parts.items() if is_part]
    media = []
    for d in sorted(set(whole + partitions)):
        if blkid(d, 'TYPE'):
            media.append(d)
    return media


def copy_medium(dev, target_root, dry_run):
    name = blkid(dev, 'LABEL') or os.path.basename(dev)
    name = name.replace('/', '_')
    target = os.path.join(target_root, name)
    mp = os.path.join(MOUNT, os.path.basename(dev))
    os.makedirs(mp, exist_ok=True)
    r = subprocess.run(['mount', '-o', 'ro', dev, mp], capture_output=True, text=True)
    if r.returncode != 0:
        log('Mount failed', dev, r.stderr.strip())
        return False, 0
    try:
        os.makedirs(target, exist_ok=True)
        cmd = ['rsync', '-rt', '--ignore-existing', '--no-perms', '--no-owner',
               '--no-group', '--chmod=ugo=rwX', '--stats']
        if dry_run:
            cmd.append('-n')
        for a in EXCLUDE:
            cmd += ['--exclude', a]
        cmd += [mp + '/', target + '/']
        log('Copying', dev, '->', target, '(dry run)' if dry_run else '')
        r = subprocess.run(cmd, capture_output=True, text=True)
        count = 0
        for z in r.stdout.splitlines():
            if z.startswith('Number of regular files transferred') or z.startswith('Total transferred'):
                log(z)
            if z.startswith('Number of regular files transferred'):
                count = int(z.split(':')[1].replace(',', '').replace('.', '').strip())
        if r.returncode != 0:
            log('rsync error', r.returncode, r.stderr.strip()[-300:])
            return False, count
        return True, count
    finally:
        subprocess.run(['sync'], check=False)
        subprocess.run(['umount', mp], check=False)


def data_ready():
    mount = data_mount()
    return bool(mount and os.path.ismount(mount))


def run(dry_run):
    # returns the media that were handled (the LED stays off until they change), or None
    mount = data_mount()
    if not mount or not os.path.ismount(mount):
        log('No data disk mounted:', mount)
        with Blinker(0, 1):
            time.sleep(RESULT_TIME)
        led(0, 0)
        return None
    target_root = os.path.join(mount, settings().get('COPY_FOLDER', 'USB Import'))
    media = front_media()
    if not media:
        log('No medium in the front port')
        with Blinker(0, 1):
            time.sleep(3)
        led(0, 0)
        return None
    ok = True
    new = 0
    with Blinker(1, 0):
        for d in media:
            good, n = copy_medium(d, target_root, dry_run)
            new += n
            if not good:
                ok = False
    if not ok:
        with Blinker(0, 1):
            time.sleep(RESULT_TIME)
    elif new > 0:
        led(1, 0)
        time.sleep(RESULT_TIME)
    else:
        with Blinker(1, 1):
            time.sleep(RESULT_TIME)
    led(0, 0)
    log('Done', 'ok' if ok else 'with errors', 'new files:', new)
    return tuple(media)


def main():
    q = queue.Queue()

    def reader():
        p = subprocess.Popen(['gpiomon', '-b', '--falling-edge', CHIP, BUTTON],
                             stdout=subprocess.PIPE, text=True)
        for z in p.stdout:
            if 'FALLING' in z.upper():
                q.put(time.time())
    threading.Thread(target=reader, daemon=True).start()
    led(0, 0)
    log('Copy button ready')
    last = 0
    shown = False           # is the ready light (solid blue) on?
    quiet = None            # media of the last finished copy: no ready light until they change
    while True:
        try:
            t = q.get(timeout=IDLE_POLL)
        except queue.Empty:
            t = None
        if t is not None:
            if t - last < 1:
                continue
            log('Button pressed')
            quiet = run(False)
            while not q.empty():
                q.get_nowait()
            last = time.time()
            shown = False       # run() ends with the LED off
            continue
        media = tuple(front_media())
        if not media:
            quiet = None
        want = bool(media) and media != quiet and data_ready()
        if want != shown:
            led(1 if want else 0, 0)
            shown = want
            if want:
                log('Medium detected, ready:', media)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--dry-run':
        run(True)
    elif len(sys.argv) > 1 and sys.argv[1] == '--now':
        run(False)
    else:
        main()
