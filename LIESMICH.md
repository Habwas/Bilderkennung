# Bilderkennung

Voneinander unabhängige Programme:

| Ordner | Wofür | Start |
|---|---|---|
| `steuerakte/` | Belege in ADDISON Direkt erkennen, umbenennen und verschieben, samt Edge-Erweiterung | `Steuerakte-Einrichten.bat`, danach `Steuerakte-Start.bat` |
| `dokument_auslesen/` | Einzelne Dokumente mit Ollama auslesen, samt Paket `rechnungsassistent` | `Oberflaeche.pyw` oder `python auslesen.py Datei.pdf` |
| `addison/api_erkunden/` | Findet auf einem Rechner mit ADDISON alle ansprechbaren Schnittstellen und Befehle | `start.bat` |
| `addison/anbindung/` | Liest einen Mandanten direkt aus ADDISON (Name, Ehegatte, Kinder, Konten), ändert nichts | `Test-starten.bat` |
| `addison/buchen/` | Belege mit lokaler KI lesen, kontieren und als offenen Stapel in ADDISON buchen (am echten ADDISON noch ungeprüft) | `Buchen-Einrichten.bat`, danach `Buchen-Start.bat` |
| `addison/erkenntnisse/` | Was über die Anbindung an ADDISON bekannt, geprüft und noch offen ist | `LIESMICH.md` lesen |
| `addison/webseite_aufnehmen/` | Zeichnet auf, wie die Webseite ADDISON Direkt bedient wird | `start.bat` |

Jeder dieser Ordner lässt sich allein auf einen anderen Rechner kopieren. Befehle wie `python -m pytest tests` immer im jeweiligen Ordner ausführen.

`tresor.py` liegt in `steuerakte/` als Kopie aus `dokument_auslesen/rechnungsassistent/`. Ein Test prüft, dass beide gleich sind. Ebenso liegen `schrift.py` und `schrift.ps1` aus `steuerakte/` als Kopie in `addison/buchen/`.

Die Belegprüfung liegt als eigenes Projekt daneben, unter `../belegpruefung`.
