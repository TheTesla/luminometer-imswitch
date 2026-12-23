# Giga-Firmware: giga_voltage_server.ino

## Übersicht

Die Firmware für den Arduino Giga R1 WiFi (STM32H747) realisiert die
komplette Signalaufnahme und stellt sie über eine REST-API im eigenen
WLAN-Access-Point bereit. Sie läuft vollständig autonom (kein
USB-Anschluss nötig, Stromversorgung über USB-Netzteil/VIN ausreichend).

## Datennahme

| Stufe | Konfiguration |
|---|---|
| ADC | 16 bit (`AN_RESOLUTION_16`), 1000 S/s, Pin A0 |
| Digitaler Tiefpass | Blockmittel über 20 Rohsamples (Boxcar, −3 dB bei ~22 Hz → deckt die 20-Hz-Bandbreite des PDF10A2 ab) |
| Netto-Abtastrate | **50 Hz** (eine Ausgabe pro 20 Rohsamples) |
| Speicherung | uint16-Rohwerte (kompakt, 2 Byte) im Ringpuffer im **externen 8-MB-SDRAM** |
| Ringpuffer | 131 072 Samples ≈ 43,7 min (per `RING_SIZE` bis ~4 Mio. Samples ≈ 23 h skalierbar) |
| Sample-Counter | Fortlaufende Nummer jedes 50-Hz-Samples seit Boot, einschließlich verlorener, zählt unabhängig von Abfragen, nie Reset |

Der Ringpuffer ist **nicht-verzehrend**: Abfragen entnehmen nichts, sie
sind idempotent — eine verlorene HTTP-Antwort kann einfach wiederholt
werden.

## REST-Protokoll (Pull-by-Nummer)

```
GET /voltage?first=<sample_no>&n=<max>
```

Antwort:

```json
{"n": 25,
 "first_sample": 476,
 "last_sample": 500,
 "counter": 8405,
 "oldest_available": 7334,
 "overrun": false,
 "lost_total": 0,
 "lost_before": 0,
 "boot_id": 2745344416,
 "fs_hz": 50,
 "samples_v": [1.234567, ...]}
```

Fallunterscheidungen:

| Fall | Verhalten |
|---|---|
| `first` weggelassen | Lieferung ab dem ältesten verfügbaren Sample (Bootstrap) |
| `oldest_available ≤ first ≤ counter` | `n = min(n_max, counter − first + 1)` Werte ab `first`; sind mindestens `n_max` im Puffer, genau `n_max`. Ausnahme: Vor einer Verlustlücke endet die Antwort früher |
| `first` liegt in einer Verlustlücke | Lieferung ab dem ersten Sample hinter der Lücke, `first_sample > first`, `overrun` bleibt `false`; `lost_before` nennt die übersprungenen Samples |
| `first < oldest_available` (überschrieben) | `"overrun": true`, Lieferung ab `oldest_available`; die Lücke ist unwiederbringlich verloren |
| `first > counter` (noch nicht erfasst) | `"n": 0` — der Client wartet und fragt erneut |

Semantik: `counter − last_sample` = Anzahl noch ungelesener Samples im
Ringpuffer; `first_sample(heute) = last_sample(vorher) + 1` im
lückenlosen Normalbetrieb.

### Datenverlust und Neustart erkennen

Blockiert `loop()` länger als etwa 600 ms (30 freie ADC-Puffer zu je
20 ms), überschreibt die Bibliothek *Arduino_AdvancedAnalog* Messdaten,
ohne einen Fehler zu melden. Die Firmware erkennt das am Abstand der
Puffer-Zeitstempel und meldet es in drei Feldern, die in jeder Antwort
von `/voltage` stehen, auch bei `"n": 0`:

| Feld | Typ | Bedeutung |
|---|---|---|
| `lost_total` | Ganzzahl | Seit dem Start in der ADC-Stufe verlorene 50-Hz-Samples; 0 = kein Verlust |
| `lost_before` | Ganzzahl | Verlorene Samples, die diese Antwort vor `first_sample` übersprungen hat |
| `boot_id` | Ganzzahl (32 bit) | Zufallszahl, bei jedem Start neu. Ändert sie sich, wurde das Board neu gestartet und die Nummern beginnen wieder bei 1. 0 = nicht verfügbar |

- Verlorene Samples **behalten ihre Nummer**. `sample_no / 50 Hz` bleibt
  dadurch auch nach einem Verlust die richtige Zeit. Eine Antwort reicht
  nie über eine Lücke hinweg.
- **Abwärtskompatibel**: Alle bisherigen Felder bleiben unverändert. Ein
  Logger ohne Kenntnis der neuen Felder sieht `first_sample > prev_last + 1`
  und schreibt seine gewohnte `GAP`-Zeile. Einen Neustart erkennt er
  dagegen nur, wenn er `boot_id` oder den zurückgesprungenen `counter`
  auswertet.
- `overrun` meldet weiterhin nur, dass der **Ringpuffer** überschrieben
  wurde, der Client also zu spät gefragt hat.
- Die Nummerierung beginnt erst, wenn das Netzwerk läuft; Samples aus der
  Startphase werden verworfen.
- Der Messwert ist auf 65534 von 65535 Stufen begrenzt (3,29995 V am
  ADC), weil 65535 im Ringpuffer ein verlorenes Sample markiert.
- Grenze: Eine einzelne Blockade von mehr als 71 Minuten wird zu klein
  gezählt, weil der 32-bit-Zeitstempel überläuft.

## Netzwerk

- **AP-Modus (Standard)**: eigener Access-Point (SSID/Passwort oben im
  Sketch), feste Board-Adresse `192.168.4.1` — kein Router, keine
  IT-Anmeldung, keine wechselnde IP.
- **STA-Modus (optional)**: zusätzliches Einloggen in ein bestehendes
  Netz, wenn `WIFI_SSID` gesetzt wird (DHCP-Adresse im Serial-Monitor).

## Race-Condition-Sicherheit

- `loop()` ist single-threaded; zusätzlich laufen alle
  Ringpuffer-Schreib- und Lesevorgänge (Werte + Zähler gemeinsam) in
  kurzen kritischen Sektionen (`noInterrupts()`).
- Die JSON-Formatierung erfolgt **außerhalb** der kritischen Sektion aus
  den kopierten Werten → kein "torn read" möglich; Zählerstand und
  gelieferte Werte passen immer zusammen.

## Kompilieren & Flashen

Der Sketch liegt im Repository direkt unter
`src/firmware/giga_voltage_server.ino`. `arduino-cli` verlangt aber einen
Sketch-Ordner, der genauso heißt wie die `.ino`-Datei. Deshalb die Datei
vor dem Bauen in einen solchen Ordner kopieren (PowerShell, im
Hauptordner des Repositorys; `build/` wird von Git ignoriert):

```
mkdir build\giga_voltage_server
copy src\firmware\giga_voltage_server.ino build\giga_voltage_server\
arduino-cli compile --fqbn arduino:mbed_giga:giga build\giga_voltage_server
arduino-cli upload  --fqbn arduino:mbed_giga:giga -p <COM-PORT> build\giga_voltage_server
```

Nach jeder Änderung am Sketch erneut kopieren.

Benötigt: Board-Paket *Arduino Mbed OS Giga Boards*, Bibliothek
*Arduino_AdvancedAnalog* (SDRAM-Bibliothek `Portenta_SDRAM` ist im
Board-Paket enthalten).

Beispiel-Build-Report (März-Konfiguration, 128k-Samples-Ring im SDRAM):

```
Der Sketch verwendet 293164 Bytes (14%) des Programmspeicherplatzes.
Globale Variablen verwenden 64648 Bytes (12%) des dynamischen Speichers,
458976 Bytes für lokale Variablen verbleiben (Ringpuffer liegt im SDRAM).
```

## Bekannte Eigenschaften

- Kein USB-Serial nötig: Ohne `while(!Serial)` startet der Sketch auch
  an einem reinen USB-Netzteil; Serial-Ausgaben werden dann verworfen.
- Kein Hardware-Watchdog / kein automatischer WLAN-Reconnect (geplant
  für unbeaufsichtigten Dauerbetrieb).
- Im IDE-/CLI-Build wird `ADC_VREF` vom Giga-Core als PinName belegt —
  die Referenzspannung heißt daher `VREF_VOLTS`.
