# ADDISON-Schnittstellen erkunden

Findet heraus, über welche Befehle sich die installierte ADDISON-Software ansteuern lässt. Es wird nur gelesen: ADDISON wird nicht gestartet, die Datenbank nicht geöffnet, nichts wird verändert oder verschickt.

1. Den ganzen Ordner `api_erkunden` auf den Rechner mit ADDISON kopieren. Es muss nichts installiert werden.
2. `start.bat` doppelklicken und warten, bis „Fertig“ erscheint. Das kann einige Minuten dauern. Jeder Schritt zeigt an, woran er gerade arbeitet, und bricht nach 5 Minuten von selbst ab. Mehr Zeit geben: `start.bat -Minuten 20`.
3. In die Dateien kurz hineinsehen, ob Namen oder Nummern von Mandanten darin stehen.
4. Die Zip-Datei `Ergebnis ….zip` zurückbringen.

Findet das Programm ADDISON nicht, den Ordner angeben: `start.bat -Ordner "D:\Pfad\zu\ADDISON"`

Laufwerk `N:` wird nie angefasst. Liegt ADDISON dort, steht das unter „Probleme“ in `00_Zusammenfassung.txt`.

| Datei | Inhalt |
|---|---|
| `00_Zusammenfassung.txt` | Das Wichtigste und alle Probleme |
| `03_COM_Klassen.txt` | Registrierte COM-Klassen, 32 oder 64 Bit |
| `06_COM_Befehle.txt` | Alle COM-Befehle mit Parametern |
| `07_DLL_Funktionen.txt` | Funktionen der DLLs |
| `08_NET_Befehle.txt` | .NET-Klassen und Methoden |
| `09_…` | Server-Adressen, API-Pfade, Startschalter |
| `10_Einstellungen.txt` | Aufbau der Einstellungsdateien ohne vertrauliche Werte |
| `11_Definitionen` | Header, XSD und WSDL der Software |
| `12_…` | Ports und gefundene API-Beschreibungen |

Kennwörter, Benutzer-, Rechner- und Servernamen werden beim Schreiben ersetzt. Das ist eine Hilfe, keine Garantie.

Herstellerhandbuch zur COM-Schnittstelle: [ADDISON Connect (2006)](http://www.addison-update.de/adswupdate/_WK-DVD/22018/Doku/ADDISON/Weitere/Schnittstellen/aconnect.pdf)
