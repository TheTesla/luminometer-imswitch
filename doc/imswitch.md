# ImSwitch-Installation & API-Besonderheiten

## Installation (Windows, Python 3.13)

```
python -m pip install ImSwitchUC2 imswitchclient
```

## Start (headless — nur API-Server, keine Qt-GUI)

```
python -m imswitch --headless --http-port 8001 --no-ssl
```

Die Web-GUI läuft danach im Browser unter
`http://localhost:8001/imswitch/index.html` (Root-URL leitet dorthin).
Die interaktive API-Doku liegt unter `http://localhost:8001/docs`.

Als Setup beim ersten Start das **Virtual Microscope** wählen bzw.
`example_virtual_microscope.json` — der Simulator liefert virtuelle
Kamera und virtuelle Laser (LED, LASER), so dass die Anregungssteuerung
ohne Hardware getestet werden kann.

## Getestete Hürden (Version 2.1.85) und Lösungen

| Problem | Lösung |
|---|---|
| GUI-Crash `DarkPalette.COLOR_BACKGROUND_5` | Headless starten (überspringt Qt komplett) |
| `TypeError: interpreted classes cannot inherit from compiled` (psygnal-Cython-Signal) | `pip uninstall psygnal && pip install --no-binary :all: psygnal` (projektseitig dokumentierter Workaround) |
| `ModuleNotFoundError: pkg_resources` | setuptools 81+ hat `pkg_resources` entfernt → `pip install "setuptools<81"` |
| Virtual-Microscope-Setup erwartet `imagePath`, liefert `imagePath_` | In `ImSwitchConfig/imcontrol_setups/example_virtual_microscope.json` auf `{"imagePath": "astigmatism"}` setzen (reiner NumPy-Simulator, keine Bilddateien nötig) |

## API-Pfad-Besonderheit

Diese Build-Version serviert die Controller-Routen **an der Wurzel**
ohne `/imswitch/api`-Präfix:

```
http://localhost:8001/LaserController/getLaserNames   -> ["LED","LASER"]
http://localhost:8001/LaserController/setLaserActive?laserName=LED&active=true
http://localhost:8001/LaserController/setLaserValue?laserName=LED&value=512
```

Neuere Builds dokumentieren `/imswitch/api/...` — Client-Code sollte
beide Pfade probieren (der Logger tut das). `imswitchclient` 0.3.0
besteht auf dem Präfix und kann sich mit diesem Build nicht verbinden;
der Logger umgeht das per direktem REST.

## Architekturentscheidung

Der Detektor-Pfad (Giga → Logger) ist bewusst **außerhalb** von ImSwitch
implementiert: ImSwitch steuert die Anregung über seine REST-API, das
Detektorsignal läuft über die Giga-API in den Logger, der beide Welten
orchestriert. Ein eigener `DetectorManager` im ImSwitch-Quellcode (Fork)
wäre möglich, bedeutet aber Fork-Pflege bei jedem ImSwitch-Update; das
offizielle Plugin-SDK ist noch nicht gefroren. Die externe Orchestrierung
ist update-sicher und für die Lumineszenz-Kinetik im Sekundenbereich
völlig ausreichend (die 20-Hz-Detektorbandbreite gibt das Tempo vor).
