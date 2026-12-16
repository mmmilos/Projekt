# Handoff: WD My Cloud EX2100 → Debian + OpenMediaVault

Stand: 2026-12-16, 21:42 Europe/Vienna. Für Fortsetzung in einem neuen Chat.

## Ziel des Projekts

Ein gebrauchter WD My Cloud EX2100 (Marvell Armada 385, armhf, ~1 GB RAM,
256 MB NAND) läuft mit Debian 12 (bookworm) + OpenMediaVault 7 statt der
originalen WD-Firmware. Endziel: das Gerät soll **ohne UART** (ohne serielle
Konsole, ohne manuellen Eingriff) automatisch Debian booten, wenn ein
USB-Stick mit dem Debian-System angesteckt ist, und **automatisch in die
originale WD-Firmware zurückfallen**, wenn kein Stick da ist – voll
reversibel, kein Brick-Risiko.

## Was fertig ist und funktioniert

- **Debian 12 (armhf) + OpenMediaVault 7** installiert und lauffähig, aktuell
  manuell gebootet über UART + USB-Stick (mit Rufus erstellt). OMV-Web-UI
  erreichbar unter `http://192.168.178.42`.
- **Komplettes NAND-Backup** aller 8 MTD-Partitionen (mtd0–mtd7) liegt in
  Google Drive, Ordner `Linux/ex2100-backup/`.
- **Echte native Partitionstabelle und echter original `bootcmd` bestätigt**
  (heute live über `printenv`/`mtdparts` am `Marvell>>`-Prompt ausgelesen,
  keine Vermutung mehr):
  ```
  mtdparts=armada-nand:5m(u-boot)ro,5m@5m(kernel),5m@10m(uRamdisk),441m@15m(image.cfs),15m@456m(rescue_fw),20m@471m(config),10m@491m(reserve1),10m@501m(reserve2)

  bootcmd=nand read.e 0xa00000 0x500000 0x500000;nand read.e 0xf00000 0xa00000 0x500000;bootm 0xa00000 0xf00000
  ```
  Der komplette `printenv`-Originaldump liegt in
  [`docs/uboot-env-backup-2026-12-16.txt`](uboot-env-backup-2026-12-16.txt) –
  das ist die **einzige** Sicherung des Original-Environments. Falls ein
  `saveenv` das Environment je beschädigt: jede Zeile daraus einzeln per
  `setenv` zurückspielen.
- **Neuer, bedingter `bootcmd` entworfen und LIVE getestet** (heute, am
  UART-Prompt, noch nicht gespeichert):
  ```
  usb start; if fatload usb 0:1 0x02000000 uImage; then if fatload usb 0:1 0x05000000 uInitrd; then setenv bootargs console=ttyS0,115200 root=LABEL=debian rootwait; bootm 0x02000000 0x05000000; else nand read.e 0xa00000 0x500000 0x500000;nand read.e 0xf00000 0xa00000 0x500000;bootm 0xa00000 0xf00000; fi; else nand read.e 0xa00000 0x500000 0x500000;nand read.e 0xf00000 0xa00000 0x500000;bootm 0xa00000 0xf00000; fi
  ```
  - Versucht zuerst USB-Boot (Debian).
  - Bei Fehlschlag (kein/kaputter Stick): fällt exakt auf den oben bestätigten
    **original** `bootcmd` zurück – unverändertes WD-Firmware-Verhalten.
  - Getestet und bestätigt: Verzweigungslogik korrekt (mit und ohne Stick),
    echter Boot mit Stick funktioniert Ende-zu-Ende (Debian bootet wirklich).
  - Der "kein Stick"-Zweig ruft 1:1 den schon heute laufenden Original-Befehl
    auf – der muss nicht separat live getestet werden.
  - **Noch nicht dauerhaft gespeichert** (nur `setenv`, nicht `saveenv` –
    übersteht keinen Reset).
- **Statische Flash-Analyse abgeschlossen**: Alle 8 MTD-Partitionen (mtd0–mtd7)
  wurden byteweise nach einem gültigen U-Boot-Environment-CRC-Block
  durchsucht (alle Erase-Block-Grenzen, beide Formate, alle plausiblen
  Blockgrößen inkl. der korrekten 512 KB) – **kein Treffer**. Das echte
  Environment ist live über `printenv` lesbar, aber sein physischer
  Flash-Offset lässt sich aus den Backup-Dateien nicht zuverlässig
  rekonstruieren (vermutlich Bad-Block-Remapping zwischen Linux-MTD-Backup
  und dem, was U-Boot roh sieht). **Deshalb**: Persistieren nur über U-Boots
  eigenen `saveenv`-Befehl am UART-Prompt – der kennt seinen eigenen
  Schreib-Offset selbst, kein Rätselraten nötig. **Nicht** über SSH +
  `fw_setenv`/`nandwrite` von Linux aus – das bräuchte genau diesen Offset,
  den wir nicht sicher kennen.
- **GPL-Quellcode-Release** (Firmware-Version 5.33.103, exakt passend zum
  Gerät) besorgt und vollständig durchsucht: **enthält keinerlei
  U-Boot-/Bootloader-Quellcode**, nur Userspace-Pakete + Kernel. Es gibt also
  keine offizielle Referenz für den Bootloader – alles Wissen darüber kommt
  aus Live-Introspektion (`printenv`) und den Flash-Dumps.
- **RP2040-Hardware-Bridge gebaut und geliefert** als unabhängige
  Fallback-Lösung, die gar keine Bootloader-/Env-Änderung braucht:
  - Firmware (C, Raspberry Pi Pico SDK) überwacht UART1 des NAS (GPIO4=TX,
    GPIO5=RX, 115200), erkennt die Autoboot-Unterbrechungszeile, versucht den
    USB-Boot, und bei Fehlschlag: `reset` + bewusstes Nicht-Unterbrechen des
    nächsten Boot-Zyklus → NAS bootet unangetastet die Original-Firmware.
  - Fertig gebaut als `.uf2`-Datei, dem Nutzer bereits als Download
    geschickt (Drag-&-Drop-Flash via BOOTSEL, kein Terminal nötig).
  - **Noch nicht auf echter Hardware getestet.**
  - Quellcode/Build liegen aktuell **nur in der (flüchtigen) Sandbox**, noch
    nicht in diesem Repo – siehe "Offene Punkte".

## Offene Punkte

1. **Nächster konkreter Schritt** (siehe unten): den neuen `bootcmd` per
   `saveenv` dauerhaft machen und automatisches Verhalten (ohne manuelle
   Eingabe) in beiden Fällen (Stick da / kein Stick) verifizieren.
2. Entscheiden, ob die RP2040-Bridge als zweite Absicherung behalten wird,
   oder ob sie überflüssig ist, sobald der native `bootcmd`-Ansatz steht.
   Noch nicht besprochen/entschieden.
3. RP2040-Firmware-Quellcode und Build-Artefakt nur in der Sandbox
   (`/tmp/rp2040-build/`) – falls die RP2040-Lösung behalten wird, vor
   Sandbox-Ablauf noch ins Repo übernehmen (Quelle ist kurz, siehe unten wo
   sie liegt).
4. Aus früheren Sessions weiterhin offen, nicht angerührt in dieser Session:
   README (DE+EN), Lizenzwahl (MIT vs. GPL-3.0), "Known Issues"-Abschnitt,
   eventuell künftige `/etc/default/ex2100`-Konfigdatei für ein
   `ex2100-hw.py`-Skript (Details dazu nicht in dieser Session – im Repo/der
   Historie prüfen, falls relevant).
5. Ein separater, früherer Recherche-Strang (Reverse Engineering des
   proprietären Daemons, der den Weltrend-Mikrocontroller über ein serielles
   7-Byte-Protokoll steuert – Lüfter/LEDs/Power-Taste/RTC – in `mtd3.bin`,
   für ein eigenes Open-Source-Reimplementierungsprojekt) wurde in dieser
   Session nur als Hintergrund-Kontext erwähnt, ohne sichtbares Ergebnis.
   Status unklar – mit dem Nutzer klären, ob das noch weiterverfolgt wird.

## Nächster Schritt (konkret)

1. NAS von Debian aus neu starten (`sudo reboot`) oder Power-Taste.
2. Am UART wieder am `Marvell>>`-Prompt den obigen `setenv bootcmd '...'`
   erneut eingeben (gleicher String wie oben).
3. Diesmal **`saveenv`** statt `boot` eingeben, Erfolg prüfen.
4. Automatisches Verhalten testen, **ohne** manuell einzugreifen:
   - Reset mit Stick eingesteckt → sollte automatisch Debian booten.
   - Reset ohne Stick → sollte automatisch Original-WD-Firmware booten.
5. Bei Erfolg: Projekt-Kernziel ("ohne UART booten") erreicht.

## Wo liegt was

- **Google Drive**, Ordner `Linux/ex2100-backup/`: komplettes Original-NAND-
  Backup, `mtd0.bin` … `mtd7.bin` (für mtd4/mtd5 als Split-Teile
  `*.part.000/001`, je weil über dem 10-MB-Connector-Limit).
- **Dieses Repo** (`mmmilos/projekt`):
  - `docs/handoff-ex2100.md` – dieses Dokument
  - `docs/uboot-env-backup-2026-12-16.txt` – vollständiger Original-
    `printenv`-Dump (einzige Sicherung des Original-Environments)
- **Nur in der Sandbox, flüchtig** (vor Sandbox-Ende sichern, falls relevant):
  - `/tmp/ex2100-fw/` – alle 8 mtd*.bin-Dumps (diese Session erneut aus
    Drive geladen) plus ältere Extraktions-/Analyse-Artefakte
    (SquashFS-Mounts, binwalk-Output etc.)
  - `/tmp/envscan/` – `scan_env.py` / `scan_env_all.py`, die Skripte für die
    Environment-CRC-Suche über die Flash-Dumps
  - `/tmp/rp2040-build/` – geklonter `pico-sdk` + `src/main.c` +
    `src/CMakeLists.txt` + `src/build/ex2100_autoboot.uf2` (RP2040-Firmware)
- **Direkt an den Nutzer geliefert** (nicht im Repo): `ex2100_autoboot.uf2`
  als Download in diesem Chat.
- **Beim Nutzer selbst**: Windows-PC,
  `C:\Users\milov\Downloads\WDMyCloud_GPL_v5.33.103_20261124.tar.gz` +
  entpackter Baum (bestätigt: kein Bootloader-Quellcode enthalten); macOS
  Mac mini M4 für UART-/SSH-Sitzungen.

## Arbeitsregeln des Nutzers (unbedingt einhalten)

- **Kein Code in Antworten**, außer explizit angefordert (Nutzer kann nicht
  programmieren, nutzt nur Copy-Paste).
- Terminal-Befehle immer in einer **Codebox** zum Kopieren.
- Mehrere Befehle wenn möglich mit `&&` verketten, damit nicht einzeln
  getippt werden muss.
- Bei Bastelprojekten (NAS-Firmware/Dienste): **nicht sofort Code oder
  fertige Firmware bauen** – vorher fragen, ob gebaut werden soll. Immer nur
  ein Schritt nach dem anderen.
- Bei NAS-Terminal-Anleitungen: Erklärsätze wie "das schreibt nur"/"das
  ändert nichts" weglassen (Effizienz). Bis zu 3 kleine Befehle auf einmal
  sind erlaubt, **wenn keine Ausgabe nötig ist**.
- **Immer dazuschreiben, ob ein Befehl per SSH oder UART eingegeben wird.**
  Lange Ausgaben/Befehle über SSH, nicht über UART.
- **Unter jedem Befehl ausdrücklich dazuschreiben**, was als Nächstes
  passiert: "Ausgabe nötig", "keine Ausgabe nötig" oder "sag Bescheid wenn
  fertig". Bei "Ausgabe nötig": **nur diesen einen Schritt geben**, alle
  folgenden Schritte weglassen, damit nichts übersprungen wird.
- Wenn keine Ausgabe nötig ist: mehrere Schritte zusammen geben statt
  einzeln nachzufragen. U-Boot-Boot-Befehle als eine Befehlskette.
  "In Debian booten" genügt als Anweisung (Taste 1 ist bekannt).
  Herunterfahren per Power-Taste statt `poweroff`-Befehl.
- Bei NAS-Arbeit: **eine offene SSH-Sitzung** nutzen (einmal einloggen, dann
  `sudo -i`), Befehle direkt dafür geben – nicht jeden Befehl einzeln per
  neuem `ssh` mit erneuter Passworteingabe.
- Bei Änderungen am NAS-Projekt (Skripte/Image/Zip): **Änderungen sammeln,
  Debugging erst ausführlich beenden**, Dateien/Image erst danach einmal
  bauen – nicht nach jeder einzelnen Änderung neu bauen und liefern.
- **Kein aufwendiges Sandbox-Testen/Simulieren** von Skripten – der Nutzer
  testet direkt auf dem NAS (Stick ist mehrfach gesichert; bei Problemen
  wird ein neuer Master-Stick gebaut).
- Neu diese Session: **sehr lange UART-Einzeiler können über die serielle
  Verbindung (115200, keine Flusskontrolle) verstümmelt/verschluckt
  werden.** Bei seltsamen Fehlern wie "Unknown command" zuerst
  Übertragungsfehler vermuten, nicht einen echten Firmware-Defekt – Befehl
  neu eingeben oder weiter aufteilen lassen.
- Sprache: Nutzer schreibt überwiegend Deutsch; Antworten auf Deutsch.

## Vorgeschlagene Skills für den nächsten Agenten

- Keiner der generischen Software-Skills (tdd, code-review,
  domain-modeling, …) passt gut – das ist ein Hardware-/Firmware-Hobby-
  projekt, kein klassisches Software-Repo.
- Falls das RP2040-Flashen oder die `saveenv`-Schritte für den Nutzer noch
  stärker geführt werden sollen: **`mattpocock-skills:wizard`** könnte ein
  interaktives Bash-Walkthrough-Skript dafür erzeugen – aber aktuell nicht
  nötig, der nächste Schritt ist ein einzelner UART-Befehl.
- Falls der Weltrend-MCU-Protokoll-Strang (siehe "Offene Punkte", Punkt 5)
  weiterverfolgt wird: **`reverse-engineering:reverse-engineering`**
  (bereits in dieser Session für statische Flash-Analyse genutzt) ist der
  richtige Skill dafür.
- Ansonsten reicht für den nächsten konkreten Schritt (saveenv) normale
  Terminal-Anleitung ohne Spezial-Skill.
