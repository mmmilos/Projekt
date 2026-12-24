# Handoff: WD My Cloud EX2100 → Debian + OpenMediaVault

Stand: 2026-12-16, ca. 22:55 Europe/Vienna. **Kernziel erreicht.**

## Ergebnis

Dual Boot ohne UART und ohne irgendetwas zu flashen:

- **USB-Taste vorne beim Einschalten halten** (Stick steckt) → Debian 12 + OMV 7.7
- **Ohne Taste** → originale WD-Firmware

Beides am Gerät getestet. NAND (mtd0–mtd7) ist unverändert. Der Nutzer findet den
Stand so perfekt; vollautomatischer Boot ohne Taste ist nicht gewünscht.

## Wie es funktioniert

- U-Boot prüft beim Start die USB-Taste (GPIO1 Bit 12, Code bei `0x87BC0`). Ist sie
  gedrückt, lautet der `bootcmd`:
  `usb reset; fatload usb 0:1 0xa00000 /boot/uImage; fatload usb 0:1 0xf00000 /boot/uRamdisk; bootm 0xa00000 0xf00000`
- Zwischen 0xa00000 und 0xf00000 sind nur 5 MB, der Debian-Kernel hat 6 MB. Deshalb:
  `/boot/uImage` ist ein 1-KB-Starter (Ladeadresse 0x09000000), `/boot/uRamdisk`
  enthält Kernel und Initrd. Der Starter verschiebt beide, setzt die ATAGs
  (`console=ttyS0,115200 root=LABEL=debian rootwait`) und springt nach 0x8000.
- Bauskript: `tools/ex2100-usb-starter/build.py`
- Stick: Partition 1 FAT (alte `uImage`/`uInitrd` im Root unverändert, neue Dateien
  in `/boot/`), Partition 2 ext4 mit Label `debian`.

## Wichtig zu wissen

- **Nie einen Ordner `EX2100` mit `u-boot.bin` auf den Stick legen.** Im Tastenmodus
  kann U-Boot diese Datei nach einem Kernel-Ladefehler automatisch als Bootloader flashen.
- **Kernel-Hold ist seit 2026-12-24 geloest.** `ex2100-uboot-update` laeuft bei jedem Kernel- und
  Initrd-Update automatisch. `build.py` wird nur noch fuer den Starter gebraucht.
- Dieses U-Boot hat **kein `saveenv`**; das Environment wird bei jedem Start aus
  eingebauten Werten gesetzt. Alle früheren Pläne mit `saveenv`, Env-Offset,
  mtd0-/mtd2-Patch und RP2040-Bridge sind hinfällig.
- **mtd3 nie verändern:** WDs `chk_image` löscht bei falscher mtd3-Prüfsumme mtd1 (Kernel).
- Bad Blocks im NAND sind bekannt, in mtd0–mtd2 gibt es keine; WDs Meldungen dazu sind normal.
- `md127` mit `[2/1] [U_]` ist WDs 2-GB-Spiegel für zwei Platten, bei einer Platte normal.
- WD und Debian nutzen dieselbe IP (192.168.178.42) mit verschiedenen SSH-Hostkeys.
  Nach einem Wechsel am PC: `ssh-keygen -R 192.168.178.42`.

## Offen (alles optional)

- **Copy-Taste korrigiert (2026-12-24, am NAS getestet):** gleicher Name mit anderem Inhalt wird als
  `Name (2).ext` gespeichert; Medien ohne Label bekommen einen Ordner mit ihrer UUID; Ziel ist die
  Platte, auf der `COPY_FOLDER` schon existiert.
- **`ex2100-uboot-update` baut jetzt `boot/uRamdisk` (2026-12-24, Neustart mit neu gebauter Datei am NAS getestet, echtes Kernel-Update noch nicht):** die vorher
  gebootete Datei bleibt als `boot/uRamdisk.prev`. `uImage`/`uInitrd` im Root bleiben unveraendert
  (nur UART).
- **Wochen-Backup (2026-12-24, am NAS getestet):** `ex2100-backup.timer` prueft stuendlich, ob seit
  Sonntag 12:00 ein Backup fehlt, und holt es nach. Der Auftrag ist `/etc/ex2100/backup-job` (Kopie des
  OMV-Jobs, nicht im Repo); der OMV-Job selbst (`@weekly`) ist deaktiviert. Nachholen nach Ausfall am Sonntag noch nicht beobachtet.
- **Ruhezustand der HDD (2026-12-24, am NAS getestet):** `ex2100-hw.py` las alle 15 s die Temperatur,
  das setzt bei manchen Platten den Schlaf-Timer zurueck. Mit `SPINDOWN_MINUTES` in
  `/etc/default/ex2100` schickt der Dienst HDDs selbst schlafen und fragt sie dann nicht mehr ab.
  Braucht das Paket `hdparm` (war auf dem NAS nicht installiert, muss ins neue Image).
- **Uhrzeit von FAT-/exFAT-Karten (2026-12-24, Test am NAS offen):** wird als Ortszeit umgerechnet.

- User `milo` hat in Debian kein Home-Verzeichnis (`/home/milo` fehlt, Meldung beim SSH-Login).
- README (EN) und MIT-Lizenz sind seit 2026-12-24 im Repo. Vor dem Image-Release: Quelle (DTS) zu `ex2100.dtb` beilegen.
- Reverse Engineering des Weltrend-MCU-Daemons: Status unklar.

- **Power-LED blinkt beim Hochfahren blau (2026-12-24, am NAS getestet):** `ex2100-hw.service` startet
  dafuer schon vor `sysinit.target`; dauerhaft blau = systemd ist fertig gestartet.

## Wo liegt was

- Skripte und Dienste vom NAS (Stand 2026-12-24): `rootfs/`, gleiche Pfade wie auf dem Gerät
- Original-NAND-Backup: Google Drive, `Linux/ex2100-backup/` (md5.txt liegt dabei)
- Original-`printenv`: `docs/uboot-env-backup-2026-12-16.txt` (nur noch Referenz)

## Arbeitsregeln des Nutzers

- Deutsch. Kein Code in Antworten außer auf Wunsch; Befehle in Codeboxen.
- Vor dem Bauen von Code/Firmware fragen. Ein Schritt nach dem anderen.
- Bei jedem Befehl dazuschreiben: SSH oder UART, und "Ausgabe nötig" /
  "keine Ausgabe nötig" / "sag Bescheid wenn fertig". Bei "Ausgabe nötig" nur diesen Schritt.
- Eine offene SSH-Sitzung (`sudo -i`). Herunterfahren per Power-Taste.
- Kein aufwendiges Sandbox-Testen; er testet am NAS. Änderungen sammeln, einmal bauen.
