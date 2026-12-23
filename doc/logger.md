# PC-Logger: pdf10a2_logger.py

## Funktion

- Holt die 50-Hz-Samples vom Giga per Pull-by-Nummer
  (`first = last_sample + 1`, `n = 200`, Poll alle 200 ms). Bei
  Rückstand fragt er fast ohne Wartezeit weiter, bis er aufgeholt hat
- **Eigener Thread** für Abruf und CSV: Ein langsames oder blockiertes
  Plotfenster hält die Aufzeichnung nicht auf. Die CSV wird nach jedem
  Datenblock in die Datei geschrieben
- **Lückenerkennung**: `first_sample > prev_last + 1` → `GAP`-Zeile in
  der CSV und Unterbrechung (NaN) der Plotlinie; `overrun`-Antworten
  werden gemeldet
- Zeitachse = `sample_no / 50 Hz` → jitterfrei, unabhängig vom
  PC-Timing
- Live-Plot (matplotlib), fortlaufende CSV
- **Wartende Verbindung**: Beim Start wird auf den Giga gewartet
  (Retry alle 3 s), statt beim Fehlen der WLAN-Verbindung abzustürzen
- **WLAN-Ausfall**: wird in der Konsole und im Plottitel gemeldet; der
  Logger wiederholt die Anfrage jede Sekunde. Der Giga-Ringpuffer
  (~44 min) überbrückt den Ausfall ohne Lücke
- **Neustart des Giga**: wird erkannt, gemeldet und in der CSV vermerkt
  (siehe [Neustart](#neustart-des-giga)); die Aufzeichnung läuft weiter
- Schreibfehler (z. B. Platte voll) beenden die Aufzeichnung und stehen
  als `RECORDING STOPPED` im Plottitel

## Bedienung

```
python pdf10a2_logger.py --ip 192.168.4.1
                         [--csv messung1.csv]
                         [--imswitch http://localhost:8001]
                         [--stream [--stream-host 0.0.0.0]]
```

| Option | Bedeutung |
|---|---|
| `--ip` | Adresse des Giga (Pflicht) |
| `--csv` | Name der CSV-Datei; Standard: `pdf10a2_<Datum>_<Uhrzeit>.csv` im aktuellen Ordner. Eine vorhandene Datei wird nicht überschrieben, der Logger bricht dann ab |
| `--imswitch` | Basis-URL eines laufenden ImSwitch-Servers; aktiviert die Taste `e` |
| `--stream` | Spannungsverlauf zusätzlich als MJPEG-Bild auf `http://localhost:8030/stream.mjpg` bereitstellen, damit ImSwitch ihn als Kamera anzeigen kann (Einrichtung: [imswitch.md](imswitch.md)) |
| `--stream-host` | Adresse, auf der der Stream lauscht. Standard `127.0.0.1` (nur dieser PC); `0.0.0.0` gibt ihn ohne Zugangsschutz im ganzen Netz frei |

Der Stream (Port 8030) bedient mehrere Betrachter gleichzeitig, z. B.
ImSwitch und einen Browser.

Tasten im Plotfenster:

| Taste | Funktion |
|---|---|
| `m` | Manuelle Marke (rote Linie im Plot, eigene Zeile in der CSV mit Sample-Nummer) |
| `e` | Anregung via ImSwitch umschalten (an/aus); die Schaltung wird automatisch als Marke mit Sample-Nummer dokumentiert (Text der Marke: siehe [CSV-Format](#csv-format)) |
| `q` | Beenden (CSV wird geschlossen, Anregung sicher ausgeschaltet) |

## CSV-Format

```csv
sample_no,t_s,v_detector_v,power_w,mark
8401,168.020,0.012345,2.058e-14,
8402,168.040,0.012340,2.057e-14,
GAP:8403-8455,,,,gap
8456,169.120,0.023456,3.909e-14,
8457,169.140,0.023460,3.910e-14,
8457,169.140,,,excitation on
```

- **Messzeilen** haben immer eine leere Spalte `mark`.
- **Marken** stehen in einer eigenen Zeile ohne Spannung und Leistung.
  Texte: `mark`, `excitation on`, `excitation off` oder
  `excitation error` (ImSwitch hat das Schalten nicht bestätigt).
  Ihre Nummer ist die des Samples, das beim Tastendruck gerade
  aufgenommen wurde, auch wenn der Logger noch Rückstand aufholt. Sie
  wird aus der letzten Antwort und der PC-Uhr berechnet. Beim Auswerten
  über `sample_no` zuordnen, nicht über die Zeilenposition.
- **Lücken** stehen als `GAP:<erstes>-<letztes fehlendes Sample>` in der
  Spalte `sample_no`.

### Neustart des Giga

```csv
RESTART:9001,,,,restart
GAP:8458-9000,,,,gap
9001,180.020,0.012345,2.058e-14,
```

Nach einem Neustart zählt der Giga wieder ab 1. Der Logger zählt in der
CSV weiter, damit `sample_no` und `t_s` nicht zurückspringen. Die Nummer
des ersten neuen Samples schätzt er aus der PC-Uhr; der zeitliche Abstand
zwischen den Abschnitten vor und nach einem `RESTART` ist deshalb nur
eine Schätzung. Innerhalb der Abschnitte bleibt die Zeit jitterfrei.

Erkannt wird der Neustart an `boot_id`. Ältere Firmware sendet dieses
Feld nicht; dann zählt der zurückgesprungene `counter`, und nach langen
Ausfällen der Vergleich mit der PC-Uhr. Ohne `boot_id` kann ein Neustart
unbemerkt bleiben, wenn der Giga erst kurz lief und danach lange nicht
erreichbar war.

## Konfiguration (Konstanten oben in der Datei)

| Konstante | Bedeutung | Default |
|---|---|---|
| `DIVIDER` | Teilerfaktor Frontend (Detektor-V → ADC-V) | 3.0 |
| `GAIN_V_PER_A` | Transimpedanz des Detektors | 1e12 (PDF10A2 Hi-Z) |
| `RESP_A_PER_W` | Photodioden-Responsivity | 0.6 A/W @ 960 nm |
| `LED_NAME` | Name der ImSwitch-Lichtquelle | `"LED"` |
| `LED_INTENSITY` | Anregungsintensität (0–1023) | 512 |

Für absolute Leistungswerte gegen eine Referenzquelle kalibrieren
(siehe README).

## Dunkelabgleich

Der Logger zieht **keinen** Dunkelwert ab. Er rechnet die gesamte
Spannung in Leistung um:

```
P = v_detector_v / (GAIN_V_PER_A · RESP_A_PER_W) = v_detector_v / (6·10¹¹ V/W)
```

In `res/example_measurement.csv` liegt die Spannung durchgehend bei etwa
0,129 V (Median 0,129159 V). Nachgerechnet:

| Größe | Wert |
|---|---|
| Spannung am ADC (÷ 3) | 0,0431 V (≈ 855 von 65 535 Stufen) |
| Ausgegebene Leistung | 0,129159 V / 6·10¹¹ V/W = **2,15·10⁻¹³ W** (215 fW) |
| Davon höchstens durch den Detektor-Offset erklärbar (< 75 mV, siehe [signal_chain.md](signal_chain.md)) | < 1,25·10⁻¹³ W |

> **Annahme, nicht getestet:** Die 0,129 V sind eine Grundspannung aus
> Detektor-Offset, Frontend und ADC und kein Licht. Dafür spricht, dass
> der Wert auch in den Messungen vom 15. und 22.12.2026 bei 0,128 bis
> 0,129 V liegt. Eine Messung mit abgedecktem Detektor gibt es bisher
> nicht. Der Detektor-Offset allein reicht als Erklärung nicht aus.
> Stimmt die Annahme, sind alle Werte in `power_w` um rund
> 2,15·10⁻¹³ W zu hoch.

### Dunkelwert messen

1. Detektor lichtdicht abdecken, Anregung ausschalten. Kabel, Frontend
   und Versorgung so lassen wie bei der späteren Messung.
2. Den Giga neu starten. Sonst liefert er dem Logger zuerst den
   Ringpuffer mit bis zu 44 min alten Werten, die noch bei Licht
   entstanden sein können.
3. Logger mit eigener Datei starten und mindestens 5 min aufzeichnen:
   `python pdf10a2_logger.py --ip 192.168.4.1 --csv dunkel.csv`
4. Den Median von `v_detector_v` als Dunkelwert nehmen. Er ist
   unempfindlich gegen einzelne Ausreißer, etwa das erste Sample nach dem
   Start (0,229 V in der Beispielmessung).
5. Nach der eigentlichen Messung wiederholen. Der Unterschied zwischen
   beiden Dunkelwerten zeigt die Drift.

Sinkt die Spannung beim Abdecken deutlich unter 0,129 V, war ein Teil
davon Licht, und die Annahme oben ist falsch.

### Dunkelwert abziehen

Bis der Logger das selbst kann, nachträglich in der Auswertung:

```python
import csv
from statistics import median

V_PER_W = 1e12 * 0.6   # GAIN_V_PER_A * RESP_A_PER_W aus dem Logger

def messwerte(datei):
    with open(datei, newline="", encoding="utf-8") as f:
        return [(int(z["sample_no"]), float(z["v_detector_v"]))
                for z in csv.DictReader(f) if z["v_detector_v"]]

v_dunkel = median(v for _, v in messwerte("dunkel.csv"))
leistung = [(nr, (v - v_dunkel) / V_PER_W) for nr, v in messwerte("messung1.csv")]
```

Marken- und `GAP`-Zeilen haben keine Spannung und werden übersprungen.
Negative Werte nahe null sind nach dem Abzug normal (Rauschen) und
sollten nicht abgeschnitten werden. Der Abgleich ersetzt keine
Kalibrierung: Er korrigiert den Nullpunkt, nicht den Umrechnungsfaktor.

## ImSwitch-Kopplung

- Verwendet `imswitchclient`, wenn verfügbar; die Klasse fängt
  Verbindungs-/Kompatibilitätsfehler ab und fällt automatisch auf
  direkte REST-Aufrufe zurück.
- ImSwitch-Versionen unterscheiden sich im API-Pfad (neuere Builds
  unter `/imswitch/api`, ältere an der Wurzel) — der Logger probiert
  beides.
- Als geschaltet gilt die Anregung nur, wenn ImSwitch das ohne
  HTTP-Fehler bestätigt. Scheitert das Ausschalten, gilt sie weiter als an.
- Beim Beenden (auch bei Fenster-Schließen) schaltet der Logger eine
  eingeschaltete Anregung aus, mit bis zu drei Versuchen. Gelingt das
  nicht, warnt er: `excitation 'LED' may still be ON`.

## Tests

```
python -m unittest discover -s tests -v
```

`tests/fake_giga.py` simuliert Giga und ImSwitch, es ist keine Hardware
nötig. Abgedeckt sind Marken, WLAN-Ausfall, Neustart, Anregungsfehler,
Rückstand, Überlauf, Schreibfehler und Stream.
