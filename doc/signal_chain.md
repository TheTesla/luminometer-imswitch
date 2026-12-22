# Signalkette & Frontend-Elektronik

## Detektor: Thorlabs PDF10A2

| Eigenschaft | Wert |
|---|---|
| Typ | Si-Fotodetektor, fixe Verstärkung |
| Wellenlängenbereich | 320–1100 nm |
| Bandbreite | DC – 20 Hz |
| Empfindlichkeit (NEP) | 3,0 × 10⁻³ pW/√Hz |
| Transimpedanz (Hi-Z-Last) | 1 × 10¹² V/A |
| Ausgang | BNC, 0–10 V, **nur Hi-Z-Last erlaubt** |
| Offset | < 75 mV |

Der PDF10A2 ist ein rein analoges Gerät ohne USB/Seriell-Schnittstelle —
er kann nicht angesteuert, sondern nur sein Ausgangsspannungsverlauf
gelesen werden.

## Kritische Anforderungen an die Signalanpassung

1. **Hi-Z-Lastpflicht**: Das Datenblatt erlaubt nur hochohmige Lasten
   (20-Hz-Gerät). Jede niederohmige Last (ADC-Eingang, Spannungsteiler
   mit kΩ-Widerständen) verfälscht die Messung erheblich.
2. **Spannungsbereich**: 0–10 V Detektorausgang vs. 0–3,3 V ADC-Eingang
   des Giga. Direkte Verbindung zerstört den ADC.

## Empfohlene Frontend-Schaltung

```
PDF10A2 (BNC)
   │  doppelt geschirmtes Kabel
   ▼
┌──────────────────────┐     ┌─────────────────────┐
│ OpAmp-Spannungsfolger│     │ Spannungsteiler 3:1 │
│ (Impedanzwandler,    │────▶│ z. B. 20 kΩ / 10 kΩ │────▶ Giga A0 (0-3,3 V)
│  z. B. OPA2277,      │     │ nach dem Follower   │
│  Spannungsversorgung │     └─────────────────────┘
│  ±12 V)              │
└──────────────────────┘
```

- Der **Spannungsfolger** stellt die Hi-Z-Bedingung an den Detektor
  sicher (OpAmp-Eingangsimpedanz ≫ 10 MΩ) und treibt den nachfolgenden
  Teiler niederohmig an.
- Der **Teiler 3:1** skaliert 0–10 V auf 0–3,33 V.
- Zusammen mit der digitalen Filterung (siehe
  [firmware.md](firmware.md)) ergibt sich eine effektive Messbandbreite
  von ~20 Hz, passend zur Detektorbandbreite.
- Für Präzisionsmessungen im fW-Bereich ist die ADC-Qualität des Giga
  (16 bit im Modus `AN_RESOLUTION_16`) ausreichend; das Rauschlimit wird
  hier durch die Detektor-NEP und das Frontend bestimmt, nicht durch den
  ADC.

## Offene Punkte (Hardware)

- [ ] Frontend als PCB/Steckbrett-Aufbau mit dokumentiertem Schaltplan
      (z. B. KiCad) und BOM ergänzen
- [ ] Abschirmung/Erdungskonzept für das BNC-Kabel
- [ ] Kalibrierung gegen Referenzlichtquelle (siehe README)
