# Verbindung zu ADDISON

Liest einen Mandanten über „ADDISON Connect“ aus: Name, Ehegatte, Kinder und Konten. In ADDISON wird nichts geändert.

## Testen

1. ADDISON auf dem Rechner starten und anmelden.
2. `Test-starten.bat` doppelklicken und eine Mandantennummer eingeben, am besten einen Testmandanten mit Ehegatte, Kind und Bankverbindung.
3. Falls ADDISON nach der Anmeldung fragt, dort anmelden. Das Fenster kann hinter anderen liegen.
4. Den Inhalt von `Testergebnis.txt` schicken. Darin stehen statt der Namen nur W1, W2 … und statt Nummern die Zahl der Ziffern.

Danach läuft ein zweiter Test (`-Voll`). Er liest Kinder und Konten über `rconnect.dll`, ADDISONs eigenen Baustein, weil ADDISON Connect nicht alle nennt. Dieser Baustein ist vom Hersteller nicht für andere Programme beschrieben und kann sich mit jedem Update ändern.

Das Fenster zeigt am Ende die echten Namen, damit man sie vergleichen kann. Davon bitte kein Bild weitergeben.

Dauert ein Schritt mehrere Minuten, das Fenster schließen: Der letzte Schritt steht trotzdem in der Datei.

## Neue Eingänge

`Neue-Eingaenge.bat` geht alle Mandanten durch und schreibt die Nummern derer mit unbearbeiteten Eingängen aus ADDISON Direkt in `Neue-Eingaenge.txt`, getrennt nach Art. Nichts wird als bearbeitet markiert. `Testergebnis-Eingaenge.txt` enthält denselben Lauf ohne Namen und Nummern, zum Weitergeben.

## Aus einem anderen Programm

    %SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe -NoProfile -ExecutionPolicy Bypass -File addison.ps1 -Mandant 10023

Ausgabe ist eine Zeile JSON (UTF-8). Bei Fehlern steht der Grund auf der Fehlerausgabe, der Rückgabewert ist dann nicht 0.
