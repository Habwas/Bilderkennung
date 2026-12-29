# Belege buchen mit lokaler KI

Liest Belege eines Mandanten, schlägt die Buchungen vor und legt sie nach Ihrer Freigabe als offenen Stapel in ADDISON an. Die KI läuft über Ollama auf diesem Rechner oder einem anderen im eigenen Netz. Belege gehen nicht ins Internet.

**Stand:** Am echten ADDISON noch nicht ausprobiert, bisher nur an einem Nachbau. Zuerst mit einem Testmandanten arbeiten.

## Einrichten

1. Diesen Ordner auf den Rechner mit ADDISON kopieren. Nötig sind Python ab 3.11 und [Ollama](https://ollama.com/download).
2. `Buchen-Einrichten.bat` doppelklicken. Lädt einmalig die Pakete und das KI-Modell (etwa 7 GB).
3. ADDISON starten und anmelden, dann `Verbindung-testen.bat` mit einem Testmandanten. Das bucht nichts. `Testergebnis-Buchen.txt` enthält keine Namen, Nummern oder Beträge und kann weitergegeben werden.

## Benutzen

1. `Buchen-Start.bat`, Mandantennummer eingeben, **Öffnen**.
2. **Belegordner lesen**: ein Ordner mit PDF, Fotos oder E-Rechnungen (XML) dieses einen Mandanten.
3. Gelbe und rote Zeilen ansehen, berichtigen, **Geprüft, übernehmen**. Doppelklick öffnet den Beleg.
4. **Bereite buchen**: bucht nur die grünen, nach einer Rückfrage.

| Farbe | Bedeutung |
|---|---|
| Grün | Alles passt, das Konto stammt aus früheren Buchungen oder Ihren Korrekturen, oder Sie haben den Beleg geprüft |
| Gelb | Bitte ansehen, zum Beispiel weil die KI das Konto gewählt hat |
| Rot | Lässt sich so nicht buchen; oder „ungeklärt“: Der Import brach ab, bitte in ADDISON nachsehen |

Das Sachkonto kommt zuerst aus Ihren Korrekturen, dann aus den bisherigen Buchungen des Kreditors, erst zuletzt von der KI. Je mehr Sie prüfen, desto mehr wird von selbst grün.

## Der Importtreiber

Unter **Einstellungen** steht zuerst kein Importtreiber. Dann entsteht nur eine DATEV-Datei in `daten/<Mandant>/stapel`. Sie lässt sich in ADDISON von Hand einlesen: Rechnungswesen → weitere → Datenübernahme → Datev.

Für das direkte Buchen braucht ADDISON den Namen seines DATEV-Treibers. Die Auswahlliste zeigt mögliche Namen aus den ADDISON-Dateien; der richtige ist noch nicht bekannt. Nur mit einem Testmandanten ausprobieren.

## Was das Programm in ADDISON tut

- Es legt nur neue, offene Stapel mit dem Namen „KI Monat …“ an. Es schreibt nichts fest, ändert keine Konten und legt keine Kreditoren an.
- Nach dem Import liest es den Stapel zurück und meldet abweichende Beträge und Steuern.
- Belege mit gleicher Belegnummer beim selben Kreditor sperrt es, auch wenn sie schon in ADDISON stehen.

Von Hand zu buchen: Fremdwährung, § 13b und EU-Lieferungen, andere Steuersätze als 0, 7 und 19 %. Skonto, Zahlungen, Kontoauszüge, Kostenstellen und die Verknüpfung des Belegbilds macht es nicht.

`daten/` enthält Mandantendaten und bleibt auf diesem Rechner. Den Ordner nicht löschen, darin steht, was schon gebucht ist.

## Tests

`python -m pytest tests` läuft gegen ein nachgebautes ADDISON.
