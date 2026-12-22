# Lizenzübersicht

Dieses Repository nutzt Komponentenlizenzen je nach Inhaltstyp
(REUSE/SPDX-Konvention, siehe [LICENSES/](LICENSES/)):

| Inhalt | Lizenz | Lizenztext |
|---|---|---|
| Software & Firmware (`src/`) | GPL-3.0-or-later | [LICENSES/GPL-3.0-or-later.txt](LICENSES/GPL-3.0-or-later.txt) |
| Dokumentation (`README.md`, `doc/`, `res/`) | CC-BY-4.0 | [LICENSES/CC-BY-4.0.txt](LICENSES/CC-BY-4.0.txt) |
| Hardware-Beschreibung / Schaltungsdesign (`doc/signal_chain.md`) | CERN-OHL-S-2.0 | [LICENSES/CERN-OHL-S-2.0.txt](LICENSES/CERN-OHL-S-2.0.txt) |

Begründung: Die Aufteilung folgt der Praxis im OSH-Guide der HTW Dresden —
Software unter Copyleft (GPL), Dokumentation unter einer offenen
Inhaltslizenz (CC-BY), Hardware-Designs unter einer anerkannten
Hardware-Lizenz (CERN-OHL-S-2.0, stark kopyleft).

Eine Kompatibilitätsprüfung der gewählten Lizenzen ist dokumentiert:
GPL-3.0 und CC-BY-4.0 können nebeneinander für unterschiedliche
Inhaltstypen gelten; CERN-OHL-S-2.0 ist für Hardware-Designs konzipiert
und wird nicht auf Software angewendet.
