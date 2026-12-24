# Debian 12 + OpenMediaVault 7 on the WD My Cloud EX2100

Run a current Linux system on the WD My Cloud EX2100 from a USB stick, **without flashing
anything, without soldering and without a serial console**. The original WD firmware stays
untouched and is always one restart away.

| At power-on | What starts |
|---|---|
| Hold the front USB copy button, stick plugged in | Debian 12 + OpenMediaVault 7 |
| Do nothing | Original WD firmware |

> [!WARNING]
> **Never put a folder named `EX2100` containing a file `u-boot.bin` on the stick.** In button
> mode the boot loader may write that file over itself, which can brick the NAS.

> [!NOTE]
> A ready-made image is in preparation and not available yet. For now this repository contains the
> scripts, services and boot files.

## What works

- Dual boot with the USB button; the internal flash memory is not changed
- Fan control based on disk and processor temperature
- Power LED, bay LEDs and power button (hold for about 2.5 seconds to shut down)
- One-touch copy from the front USB port
- Hard disks go to sleep when they are not used
- Weekly backup that is made up for if the NAS was off
- Kernel updates, with the previous boot file kept as a fallback

### Power LED

| LED | Meaning |
|---|---|
| Blinking blue | Starting up |
| Blue | Ready |
| Green | Backup is running |
| Changing colors | Packages are being installed, do not unplug |
| Orange | Warning: warm, disk over 90 % full, no network, or a service has a problem |
| Red | Disk almost full, or a file system problem |
| Blinking red | Critical: too hot, or the fan failed |

The NAS shuts down by itself if it stays too hot.

### Copy button

Plug a stick or card reader into the front port. When the copy LED is blue, press the button.

| LED | Meaning |
|---|---|
| Blue | Medium found, ready |
| Blinking blue | Copying |
| Blue for 10 seconds, then off | Done, new files copied |
| Blinking violet | Done, nothing new |
| Blinking red | Error |

Every medium gets its own folder, named after its label. Existing files are never overwritten: a
different file with the same name is saved as `name (2).jpg`.

## Settings

`/etc/default/ex2100`:

| Setting | Meaning |
|---|---|
| `COPY_FOLDER=USB Import` | Target folder for the copy button |
| `DATA_MOUNT=/srv/dev-disk-by-uuid-...` | Target disk for the copy button |
| `SPINDOWN_MINUTES=20` | Send unused hard disks to sleep after 20 minutes (needs `hdparm`; default `0` = never) |

The weekly backup runs the executable script `/etc/ex2100/backup-job`. Without that file, nothing
is backed up.

## If Debian does not start after a kernel update

1. Plug the stick into a computer and open the folder `boot`.
2. Delete `uRamdisk` and rename `uRamdisk.prev` to `uRamdisk`.
3. Start the NAS again with the USB button held.

Without the button, the original WD firmware starts as usual.

## How it works

While the USB button is held, WD's boot loader loads two files from the first partition (FAT) of
the USB stick: `boot/uImage` and `boot/uRamdisk`. It leaves only 5 MB of space for the first one,
which is too small for a Debian kernel. So `boot/uImage` is a tiny starter of about 1 KB, and
`boot/uRamdisk` holds the kernel and the initrd. The starter moves both to the right place in
memory and starts Debian.

## Repository

| Path | Content |
|---|---|
| `rootfs/` | Scripts and services, in the same paths as on the NAS |
| `tools/ex2100-usb-starter/` | Build script for the starter |
| `docs/` | Working notes, in German |

## Good to know

- WD firmware and Debian use different SSH keys, so SSH warns you after switching between them.
  `ssh-keygen -R <address of the NAS>` removes the old key.
- If Debian does not start, unplug all other USB storage. The boot loader only looks at the first
  device it finds.
- Debian 12 receives security updates for this processor type (armhf) until 30 June 2028.
- Problems with the hardware support belong in the issues here. Please report general problems
  with OpenMediaVault or Debian to those projects.

## Disclaimer

Tested on one device. Use it at your own risk and back up your data first. This is a private
hobby project and is not affiliated with Western Digital, Debian or OpenMediaVault. All product
names belong to their owners.

Developed with the help of Claude, an AI assistant by Anthropic.

## License

The scripts in this repository are released under the [MIT License](LICENSE). Debian,
OpenMediaVault and the Linux kernel, including the device tree file `ex2100.dtb`, have their own
licenses.
