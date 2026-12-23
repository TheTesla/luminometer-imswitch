# Luminometer ImSwitch — PDF10A2 Lumineszenz-Detektor-Auslesung

[TOC]

## Beschreibung

Dieses Repository dokumentiert und implementiert die Auslesung eines
Thorlabs-Photodetektors **PDF10A2** (Si, 320–1100 nm, DC–20 Hz, fW-NEP,
analoger BNC-Ausgang 0–10 V) für Lumineszenz-Messungen in der
Lumineszenzchemie. Die Anregungsquelle wird über **ImSwitch**
([openUC2](https://github.com/openUC2/ImSwitch)) gesteuert, das
Detektorsignal wird von einem **Arduino Giga R1 WiFi** (STM32H747) mit
16-bit-ADC digital tiefpassgefiltert, auf 50 Hz Netto-Abtastrate
dekimiert und über eine REST-API im eigenen WLAN-Access-Point
bereitgestellt. Ein Python-Logger auf dem PC zeichnet den
Spannungsverlauf auf, visualisiert ihn live und referenziert
Anregungs-Ein-/Ausschaltzeitpunkte über gemeinsame Sample-Nummern.

Das System ist als offene Alternative zu proprietären
Leistungsmessern/Voltmetern mit Datenerfassung konzipiert und folgt den
Empfehlungen des [OSH-Guides](https://github.com/IIoTTestBed/osh-guide)
der HTW Dresden (OSHOP-Projekt).

## Systemarchitektur

```
PDF10A2 (BNC, 0-10 V, Hi-Z only!)
  -> OpAmp-Spannungsfolger (Impedanzwandler, Pflicht: Hi-Z-Last)
  -> Spannungsteiler 3:1 auf 0-3,3 V
  -> Arduino Giga R1 WiFi, ADC A0 (16 bit, 1 kS/s)
       Blockmittel über 20 Rohsamples (Boxcar, -3 dB ~22 Hz)
       -> 50 Hz netto, uint16, Ringpuffer (SDRAM, 128k Samples ~ 44 min)
       -> WiFi-Access-Point "PDF10A2" + REST-API (Pull-by-Nummer)
  -> PC: Python-Logger (requests, matplotlib)
       Live-Plot, CSV, Lückenerkennung, Marken
  -> ImSwitch (optional): Anregungs-LED per REST schalten (Taste 'e')
```

## Status

Funktionsfähiger Prototyp (TRL 4–5): Firmware kompiliert (arduino-cli,
`arduino:mbed_giga:giga`), Logger mit ImSwitch-Anbindung getestet. Die
Signalanpassungs-Elektronik (OpAmp-Frontend) ist als Schaltungsbeschreibung
dokumentiert, aber noch nicht als PCB-Design umgesetzt.

## Repository-Struktur

Struktur nach OSH-Guide / oshop-e-testing-module:

```
├── doc/                # Technische Dokumentation
│   ├── signal_chain.md #   Signalkette & Frontend-Elektronik (Hi-Z, Teiler)
│   ├── firmware.md     #   Giga-Firmware: Filterung, Ringpuffer, REST-Protokoll
│   ├── logger.md       #   PC-Logger: Bedienung, Protokoll-Client, ImSwitch-Kopplung
│   └── imswitch.md     #   ImSwitch-Installation & API-Besonderheiten
├── src/
│   ├── firmware/       # giga_voltage_server.ino (Arduino Giga R1 WiFi)
│   └── software/       # pdf10a2_logger.py (Python 3.10+, requests/matplotlib)
├── tests/              # Logger-Tests gegen simulierten Giga und ImSwitch
├── res/                # Ergebnisse, Beispieldaten
│   └── example_measurement.csv
├── LICENSES/           # REUSE/SPDX-Lizenztexte
├── LICENSE.md          # Lizenzübersicht
└── README.md
```

## Inbetriebnahme (Kurzübersicht)

1. **Firmware**: `src/firmware/giga_voltage_server.ino` in der Arduino IDE
   (Board-Paket *Arduino Mbed OS Giga Boards*, Bibliothek
   *Arduino_AdvancedAnalog*) kompilieren und auf den Giga übertragen.
   Zugangsdaten des Access-Points oben im Sketch anpassen.
2. **Verbinden**: PC mit dem WLAN `PDF10A2` verbinden (feste Adresse
   `http://192.168.4.1`), Prüfung mit `curl http://192.168.4.1/health`.
3. **Logger**: `src/software/pdf10a2_logger.py` (benötigt `pip install
   requests matplotlib numpy`) starten:
   `python pdf10a2_logger.py --ip 192.168.4.1`
4. **ImSwitch (optional)**: `pip install ImSwitchUC2` und
   `python -m imswitch --headless --http-port 8001 --no-ssl` (Details:
   `doc/imswitch.md`), dann Logger mit
   `--imswitch http://localhost:8001` starten — Taste `e` schaltet die
   Anregung, jede Schaltung wird als Marke mit Sample-Nummer in Plot und
   CSV dokumentiert.

Details: [doc/](doc/).

## Kalibrierung

Die Umrechnung ADC-Spannung → Detektorspannung → optische Leistung im
Logger (`DIVIDER`, `GAIN_V_PER_A`, `RESP_A_PER_W`) ist auf
Datenblatt-Nennwerte gesetzt und muss gegen eine Referenzquelle
kalibriert werden, wenn absolute Leistungswerte benötigt werden.

## Standards & Werkzeuge

- Versionsverwaltung: Git, Semantic Versioning
- Lizenzverwaltung: [REUSE](https://reuse.software/) nach
  `ISO IEC 5692:2021 (SPDX)`
- Dokumentation: Markdown (`README.md`, `doc/`)
- Mikrocontroller-Toolchain: Arduino CLI / IDE, Mbed OS Giga Board-Paket

## Lizenz

- Software & Firmware: `GPL-3.0-or-later`
- Dokumentation: `CC-BY-4.0`
- Hardware-Beschreibung (Schaltungsdesign): `CERN-OHL-S-2.0`

Siehe [LICENSE.md](LICENSE.md) und [LICENSES/](LICENSES/) (REUSE/SPDX).

## Finanzierung

Entwickelt im Rahmen des [OSHOP-Projekts](https://www.oshop-network.de/)
(Open Source Hardware Innovation Platform) der HTW Dresden, gefördert vom
Bundesministerium für Forschung, Technologie und Raumfahrt (BMFTR) als
Teil der T!Raum-Initiative.
