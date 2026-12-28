# Belegprüfung (lokal)

Liest exportierte Belege (PDF, PNG, JPG), prüft Beträge und Pflichtangaben und schreibt je Beleg einen Bericht. Die Originale werden nur gelesen. Im Betrieb ist kein Internet nötig, gebucht wird nichts.

## Einrichten

1. **Ordner kopieren:** Den ganzen Ordner auf den Rechner in der Kanzlei kopieren, ohne `.venv`.
2. **`setup.bat` starten:** Richtet alles ein und zeigt, ob Ollama, das Modell und Tesseract gefunden wurden. Dabei wird einmal Internet gebraucht.
3. **`config.env` prüfen:** Bei Bedarf Pfade anpassen, vor allem `WATCH_DIR` und `TESSERACT_CMD`.
4. **`start.bat` starten:** Das Fenster offen lassen. Beenden mit Strg+C.

## Ordner

| Ordner | Inhalt |
|---|---|
| `belege_eingang/` | Exportierte Belege, am besten `Mandant\Jahr\Datei.pdf`. Hier wird nie etwas geändert. |
| `berichte/` | Je Beleg eine Checkliste (`.md`) und die Daten (`.json`) |
| `geprueft/`, `fehler/` | Arbeitskopien nach der Prüfung |
| `logs/` | `pipeline.log` und das Verzeichnis der verarbeiteten Belege |

## Gut zu wissen

- **Nur ein Hilfsmittel:** Die KI kann sich verlesen. Jeder Bericht muss mit dem Original verglichen werden.
- **Verdacht Differenzenkonto:** „Ja“ heißt, dass Netto, Umsatzsteuer und Brutto nicht zusammenpassen, die E-Rechnung einen anderen Betrag nennt oder der Beleg selbst eine Differenz erwähnt.
- **Duplikate:** Gleiche Dateien eines Mandanten werden übersprungen. Gleiche Rechnungsnummer beim gleichen Lieferanten wird gemeldet.
- **Fehlgeschlagene Belege** werden beim nächsten Start noch einmal versucht. Fehlt Ollama oder Tesseract, wartet das Programm.
- **Vertrauliche Daten:** `geprueft/`, `fehler/`, `berichte/` und `logs/` enthalten Mandantendaten. Zugriffsrechte und Löschfristen legt die Kanzlei fest.

## Einrichten ohne Internet

Auf einem Rechner mit Internet, gleicher Python-Version und gleicher Windows-Art (64 Bit) im Projektordner ausführen und den Ordner `pakete` mitkopieren:

```
python -m pip download -r requirements.txt -d pakete
```
