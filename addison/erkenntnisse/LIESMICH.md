# Erkenntnisse zur Anbindung an ADDISON

Stand: 29.12.2026, untersucht an ADDISON 10.18 (Arbeitsplatz mit Windows 11, Programme auf einem Server).

Jede Aussage ist gekennzeichnet:

- **Geprüft**: am echten ADDISON ausprobiert.
- **Gefunden**: Der Befehl ist im Programm vorhanden, aber noch nicht ausprobiert.
- **Vermutet**: aus Namen oder Beschreibungen geschlossen.

## Kurzfassung

| Aufgabe | Weg | Stand |
|---|---|---|
| Anmelden, Mandant öffnen | ADDISON Connect | Geprüft |
| Name, Anrede, Ehegatte, Kinder | ADDISON Connect | Geprüft |
| Bankverbindungen aus den Stammdaten | ADDISON Connect | Geprüft |
| Zahl aller Mandanten | ADDISON Connect | Geprüft |
| Verbindung über den internen Baustein | rconnect | Geprüft |
| Mandant, Kinder und Konten darüber lesen | rconnect | Kontext ergänzt, Lauf am echten ADDISON steht aus |
| Unbearbeitete Eingänge aus ADDISON Direkt | rconnect | Programm fertig, Lauf am echten ADDISON steht aus |
| Buchungen importieren | ADDISON Connect | Gefunden |
| Posteingang mit Dokument anlegen | ADDISON Connect | Gefunden |
| Belege ins Portal hochladen | Portal-Dienste | Gefunden, braucht Portal-Zugangsdaten |
| Belege in ADDISON Direkt umbenennen und verschieben | keine Schnittstelle gefunden | geht über die Webseite, siehe `steuerakte/` |

## Weg 1: ADDISON Connect (empfohlen)

Die vom Hersteller für andere Programme vorgesehene Schnittstelle, Technik COM.

- Einstieg: `Abasic.AddBOManager`. Nur für **32 Bit** registriert, das aufrufende Programm muss also mit 32 Bit laufen, zum Beispiel über `%SystemRoot%\SysWOW64\WindowsPowerShell\v1.0\powershell.exe`. (Geprüft)
- Ablauf: `Connect` → `IsOpen` muss ungleich 0 sein → `GetMandant(Nummer)` → lesen → `Close`. (Geprüft)
- `Connect` dauert etwa 0,5 bis 3,5 Sekunden, einzelne Felder wenige Millisekunden. Laut Handbuch kann ein Anmeldefenster erscheinen.

### Mandant lesen

| Befehl | Ergebnis |
|---|---|
| `m_Name`, `m_Name2` | Bei Privatpersonen Nachname und Vorname getrennt (Geprüft) |
| `m_pPrivatMandant`, `m_pFirmenMandant`, `m_pEhegatte` | Person oder Firma mit `m_Name1` (Nachname), `m_Name2` (Vorname), `m_Anrede`; leer, wenn es sie nicht gibt (Geprüft) |
| `m_pKinder` | `FirstKind`, dann `KindVorname` / `KindFamilienname`, dann `NextKind` (Geprüft) |
| `BankverbindungenCount`, `Bankverbindung(i)` | Zählt ab 0; `Bankbezeichnung`, `IBAN`, `Kontonummer`, `Zweck` (Geprüft) |
| `m_IsAktiv`, `IsTypPrivat`, `IsTypFirma` | 1 oder 0 (Geprüft) |

Stolperstellen:

- `NextKind` liefert 1, solange es ein weiteres Kind gibt, und 0 am Ende. Danach stehen noch die Werte des letzten Kindes da.
- `KindFamilienname` kann leer sein. Zum Zuordnen genügt der Vorname.
- Viele Felder lassen sich auch schreiben. `addison.ps1` erlaubt deshalb nur eine feste Liste von Lesebefehlen.

### Gefunden, noch nicht ausprobiert

- Buchungsimport: `RwBuchungsImport` in `AFibu.dll`, Start mit `StartImport(Mandant, Datei)`. Nennt je Buchung Erfolg oder Fehler. **Achtung:** Laut Beschreibung wird die Importdatei standardmäßig gesichert und gelöscht (`m_SichernUndLoeschen`).
  - Format: Laut Anleitungen anderer Anbieter liest ADDISON DATEV-Buchungsstapel (EXTF) ein, von Hand über Rechnungswesen → weitere → Datenübernahme → Datev. (Gefunden)
  - Für DATEV-Dateien vermutlich `str_ImportVariante = Extension` und in `strTreiberName` der Name des Treibers aus `boext\DTVIMPEX.dll`. Der genaue Name ist offen. (Vermutet)
  - `../buchen/` nutzt diesen Weg. `Verbindung-testen.bat` dort sucht den Treibernamen.
- Kostenrechnung: `KostBuchungsImport` in `AKost.dll`.
- Postbuch: `KanzPostbuch` in `Akanzlei.dll` mit `NewEntry`, `ValidateEntry`, `StoreEntry`; Dokumente über `AddDokument`.
- Lohn: `ALohn.dll`.

## Weg 2: rconnect (interner Baustein)

.NET-Bausteine, die ADDISON selbst benutzt: `rconnect.dll` im Programmordner und `assemblies\rconnect.definitions.dll`. Kann mehr als Connect, ist aber nicht für andere Programme beschrieben und kann sich mit jedem Update ändern.

Ablauf, wie er sich aus den Testläufen ergeben hat:

1. Programmordner aus der Registry lesen: `HKLM\SOFTWARE\ADDISON\Setup\Destinations`, Wert `ZMIS` (32-Bit-Teil). (Geprüft)
2. `rconnect.definitions.dll` laden und fehlende Bausteine aus dem Programmordner und `assemblies` nachladen. (Geprüft)
3. `ResourceConnection.CurrentConnectionType = ADDISON` setzen, sonst: „CurrentConnectionType ist null“. (Geprüft)
4. `ResourceConnection.ConnectToLibrary()` ohne Angaben, danach `IsOpen()`. Dauert etwa 6 Sekunden. (Geprüft)
5. `Lock()` legt den Kontext an, sonst: „Kein Kontext angelegt“. (Fehler geprüft, Lösung vermutet)
6. Lesen, danach `UnLock()` und `Close()`.

Der Modus `DisabledAuthentication` umgeht die Anmeldung und wird bewusst nicht benutzt.

Technisch wichtig: Die Klasse `Bankverbindung` hat `Kontoinhaber` und `KontoInhaber`. PowerShell unterscheidet keine Großschreibung, deshalb werden Felder über Reflection gelesen.

### Eingänge aus ADDISON Direkt

`GetPortalNachrichtenVerwaltung().GetPortalNachrichten(Nummer, istKanzlei)` liefert die Nachrichten **eines** Mandanten. Eine Abfrage für alle auf einmal wurde nicht gefunden. (Gefunden)

- Felder: `Typ`, `Beschreibung`, `Notiz`, `Empfangen`, `IsVerarbeitet`, `Ersteller`, `Bearbeiter`, `Sachgebiet`
- Datei speichern: `ExtractToFileSystem`, `Save`
- `Update(...)` setzt den Bearbeitet-Status und **ändert damit ADDISON**.
- Offen: ob das genau die Liste „Neue Nachrichten“ im Themenmanager ist und unter welchem `Typ` hochgeladene Dateien laufen.

## Weg 3: Dienste und Portal

- ADDISON spricht mit einem Dienst im Haus über Port 6001. (Geprüft)
- In den Einstellungen stehen weitere Dienste auf den Ports 8080, 8090, 8100 und 8110. (Gefunden)
- `SDNReceiptApiAccessor` kennt `UploadReceipt` und weitere Belegbefehle, `ConversationHelper` lädt Unterhaltungen mit Anhängen. Beide verlangen Portal-Zugangsdaten. (Gefunden)

## ADDISON Direkt im Browser

- Die Mandantennummer war beim Test auf der geöffneten Seite nicht zu finden. Ob sie auf anderen Seiten steht, ist offen. Zum sicheren Erkennen des Mandanten reicht sie dort also bisher nicht.
- Kinder, Konten und Objekte liest die Steuerakte aus der Liste „Verschieben“.

## Offene Punkte

1. `Neue-Eingaenge.bat` am echten ADDISON laufen lassen und mit dem Themenmanager vergleichen.
2. Klären, wie die Steuerakte den offenen Mandanten seiner Nummer zuordnet.
3. Danach Name, Ehegatte, Kinder und Konten über ADDISON Connect in die Steuerakte übernehmen.

## Programme dazu

| Ordner | Wofür |
|---|---|
| `../api_erkunden/` | Listet alle Schnittstellen und Befehle eines Rechners mit ADDISON auf |
| `../buchen/` | Belege mit lokaler KI kontieren und buchen |
| `../anbindung/` | Liest Mandanten und Eingänge, mit Tests an einem nachgebauten ADDISON |
