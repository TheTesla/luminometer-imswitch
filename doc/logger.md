# PC-Logger: pdf10a2_logger.py

## Funktion

- Holt die 50-Hz-Samples vom Giga per Pull-by-Nummer
  (`first = last_sample + 1`, `n = 60`, Poll alle 200 ms — deckt den
  Stream vollständig ab)
- **Lückenerkennung**: `first_sample > prev_last + 1` → `GAP`-Zeile in
  der CSV und Unterbrechung (NaN) der Plotlinie; `overrun`-Antworten
  werden gemeldet
- Zeitachse = `sample_no / 50 Hz` → jitterfrei, unabhängig vom
  PC-Timing
- Live-Plot (matplotlib), fortlaufende CSV
- **Wartende Verbindung**: Beim Start wird auf den Giga gewartet
  (Retry alle 3 s), statt beim Fehlen der WLAN-Verbindung abzustürzen
- Bei Ausfällen während der Messung wird dieselbe Anfrage wiederholt;
  der Giga-Ringpuffer (~44 min) überbrückt längere Ausfälle

## Bedienung

```
python pdf10a2_logger.py --ip 192.168.4.1
                         [--csv messung1.csv]
                         [--imswitch http://localhost:8001]
```

Tasten im Plotfenster:

| Taste | Funktion |
|---|---|
| `m` | Manuelle Marke (rote Linie im Plot, Zeile in der CSV mit Sample-Nummer) |
| `e` | Anregung via ImSwitch umschalten (an/aus); die Schaltung wird automatisch als Marke `excitation on`/`excitation off` mit Sample-Nummer dokumentiert |
| `q` | Beenden (CSV wird geschlossen, Anregung sicher ausgeschaltet) |

## CSV-Format

```csv
sample_no,t_s,v_detector_v,power_w,mark
8401,168.020,0.012345,2.058e-14,
8402,168.040,0.012340,2.057e-14,
GAP:8420-8455,,,,gap
8456,169.120,0.023456,3.910e-14,excitation on
```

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

## ImSwitch-Kopplung

- Verwendet `imswitchclient`, wenn verfügbar; die Klasse fängt
  Verbindungs-/Kompatibilitätsfehler ab und fällt automatisch auf
  direkte REST-Aufrufe zurück.
- ImSwitch-Versionen unterscheiden sich im API-Pfad (neuere Builds
  unter `/imswitch/api`, ältere an der Wurzel) — der Logger probiert
  beides.
- Beim Beenden wird die Anregung immer ausgeschaltet (auch bei
  Fenster-Schließen).
