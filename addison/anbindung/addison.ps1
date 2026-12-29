<#
Verbindung zu ADDISON über "ADDISON Connect". Liest nur, ändert nichts in ADDISON.

  -Mandant 10023          gibt den Mandanten als JSON aus (Name, Ehegatte, Kinder, Konten) - für andere Programme
  -Mandant 10023 -Test    probiert jeden Lesebefehl einzeln und schreibt Testergebnis.txt ohne Namen und Nummern
  -Mandant 10023 -Voll    zweiter Test, hängt an Testergebnis.txt an: Kinder und Konten über ADDISONs eigenen Baustein
                          rconnect.dll. Der ist nicht für Fremde beschrieben, kennt aber mehr als ADDISON Connect.

  -Eingaenge              listet die Mandanten mit unbearbeiteten Eingängen aus ADDISON Direkt in Neue-Eingaenge.txt auf.
                          Markiert nichts als bearbeitet und speichert keine Datei daraus.

Muss in der 32-Bit-PowerShell laufen; Test-starten.bat sorgt dafür.
#>
param(
    [int]$Mandant = 0,
    [switch]$Test,
    [switch]$Voll,
    [switch]$Eingaenge,
    [string]$Liste = (Join-Path $PSScriptRoot 'Neue-Eingaenge.txt'),
    [string]$Ziel = (Join-Path $PSScriptRoot 'Testergebnis.txt'),
    [string]$Nachbau = '',  # nur für die Tests: Skriptdatei, die ADDISON nachahmt
    [string]$Zmis = ''      # Programmordner von ADDISON; ohne Angabe aus der Registry
)
$ErrorActionPreference = 'Stop'
if ($Voll -or $Eingaenge) { $Test = $true }
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false

# Die einzigen Befehle, die dieses Programm an ADDISON schickt. Alle lesen nur, außer Connect/Close (An- und Abmelden).
$script:Erlaubt = 'Connect', 'Close', 'IsOpen', 'GetMandant', 'GetMandanten', 'Count',
    'm_Name', 'm_Name1', 'm_Name2', 'm_Name3', 'm_Name4', 'm_Anrede', 'm_AnredeEheleute', 'm_IsAktiv', 'IsTypPrivat', 'IsTypFirma',
    'm_pPrivatMandant', 'm_pFirmenMandant', 'm_pEhegatte', 'm_pKinder', 'FirstKind', 'NextKind', 'KindVorname', 'KindFamilienname',
    'BankverbindungenCount', 'Bankverbindung', 'Bankbezeichnung', 'IBAN', 'Kontonummer', 'Zweck', 'GetNextLine',
    'Item', 'm_MandantenNr'

function Invoke-Addison($Objekt, [string]$Befehl, [object[]]$Werte = @()) {
    if ($script:Erlaubt -cnotcontains $Befehl) { throw "Der Befehl $Befehl ist hier nicht erlaubt." }
    try {
        $w = [System.__ComObject].InvokeMember($Befehl, [Reflection.BindingFlags]'GetProperty,InvokeMethod', $null, $Objekt, $Werte)
        if ($null -eq $w -or $w -is [DBNull]) { return $null }
        return , $w
    }
    catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; throw $e }
}

# --- Bericht ohne Namen: jedes Wort wird zu W1, W2 ..., gleiche Wörter bekommen die gleiche Nummer ---
$script:Worte = @{}
$script:Offen = 'und', 'u', 'herr', 'herrn', 'frau', 'eheleute', 'familie', 'gmbh', 'ug', 'kg', 'gbr', 'ag', 'ohg', 'dr'

function Hide-Text([string]$Text) {
    if (-not $Text) { return '(leer)' }
    $t = [regex]::Replace($Text, '[\p{L}\p{M}]+|\d+', {
        param($m) $w = $m.Value
        if ($w -match '^\d+$') { return "<$($w.Length) Ziffern>" }
        $k = $w.ToLowerInvariant()
        if ($script:Offen -contains $k) { return $w }
        if (-not $script:Worte.ContainsKey($k)) { $script:Worte[$k] = $script:Worte.Count + 1 }
        "W$($script:Worte[$k])" })
    "`"$t`""
}

function Hide-Meldung([string]$Text) {
    # Fehlermeldungen bleiben lesbar, nur Bekanntes und Pfade verschwinden
    $t = $Text -replace '\s+', ' '
    foreach ($w in @($env:USERNAME, $env:COMPUTERNAME, $env:USERDOMAIN) + @($script:Worte.Keys)) {
        if ($w -and $w.Length -gt 2) { $t = $t -replace "(?i)(?<!\p{L})$([regex]::Escape($w))(?!\p{L})", '<...>' }
    }
    $t = $t -replace '\\\\[^\s"'']+', '<Pfad>' -replace '(?i)\b[a-z]:\\[^\s"'']+', '<Pfad>' -replace '\b\d{1,3}(\.\d{1,3}){3}\b', '<Adresse>'
    $t = $t -replace "(?<!\d)$Mandant(?!\d)", '<Nummer>'
    $t -replace '(?<![0-9A-Fa-fx])\d{4,}(?![0-9A-Fa-f])', '<Nummer>'
}

function Write-Ergebnis([string]$Zeile) {
    # Sofort auf die Platte: stürzt ADDISON ab oder bleibt hängen, steht der letzte Schritt trotzdem da
    [IO.File]::AppendAllText($Ziel, "$Zeile`r`n", (New-Object Text.UTF8Encoding $true))
    Write-Host $Zeile
}

function Step([string]$Name, [scriptblock]$Tun, [switch]$Klar, [switch]$Zahl) {
    if (-not $Test) { try { return , (& $Tun) } catch { return $null } }
    [IO.File]::AppendAllText($Ziel, "$Name ... ", (New-Object Text.UTF8Encoding $true))
    $uhr = [Diagnostics.Stopwatch]::StartNew()
    try {
        $w = & $Tun
        $wie = if ($null -eq $w) { 'nichts' } elseif ($Zahl) { "$(@($w).Count) Stück" } elseif ([Runtime.InteropServices.Marshal]::IsComObject($w)) { 'Objekt' }
               elseif ($Klar) { "$w" } else { Hide-Text "$w" }
        Write-Ergebnis "OK  $wie  [$($uhr.ElapsedMilliseconds) ms]"
        return , $w
    } catch {
        # Der eigentliche Grund steckt oft in mehreren Hüllen
        $x = $_.Exception; while ($x.InnerException) { $x = $x.InnerException }
        Write-Ergebnis ('FEHLER 0x{0:X8} {1}: {2}  [{3} ms]' -f $x.HResult, $x.GetType().Name, (Hide-Meldung $x.Message), $uhr.ElapsedMilliseconds)
        if (($Voll -or $Eingaenge) -and $x.StackTrace) { Write-Ergebnis "    bei $(Hide-Meldung ((($x.StackTrace -split "`n") | Select-Object -First 3) -join ' | '))" }
        return $null
    }
}

function Connect-Addison {
    if ($Nachbau) { $bo = [Runtime.InteropServices.Marshal]::BindToMoniker("script:$Nachbau") }
    else { $bo = New-Object -ComObject 'Abasic.AddBOManager' }
    Invoke-Addison $bo 'Connect' | Out-Null
    return , $bo
}

function Read-Person($p, [string]$Wer) {
    $namen = foreach ($n in 1..4) { Step "$Wer m_Name$n" { Invoke-Addison $p "m_Name$n" }.GetNewClosure() }
    Step "$Wer m_Anrede" { Invoke-Addison $p 'm_Anrede' }.GetNewClosure() | Out-Null
    return , @($namen | ForEach-Object { "$_".Trim() })
}

function Read-Mandant($bo, [int]$Nr) {
    $m = Step 'GetMandant' { Invoke-Addison $bo 'GetMandant' @($Nr) }.GetNewClosure()
    if ($null -eq $m) { return $null }
    $e = [ordered]@{ nummer = $Nr; name = "$(Step 'm_Name' { Invoke-Addison $m 'm_Name' }.GetNewClosure())".Trim()
                     name2 = "$(Step 'm_Name2' { Invoke-Addison $m 'm_Name2' }.GetNewClosure())".Trim()
                     person = @(); firma = @(); ehegatte = @(); kinder = @(); konten = @() }
    foreach ($b in 'm_IsAktiv', 'IsTypPrivat', 'IsTypFirma') { Step $b { Invoke-Addison $m $b }.GetNewClosure() -Klar | Out-Null }
    Step 'm_AnredeEheleute' { Invoke-Addison $m 'm_AnredeEheleute' }.GetNewClosure() | Out-Null
    foreach ($paar in @('person', 'm_pPrivatMandant'), @('firma', 'm_pFirmenMandant'), @('ehegatte', 'm_pEhegatte')) {
        $befehl = $paar[1]
        $p = Step $befehl { Invoke-Addison $m $befehl }.GetNewClosure()
        if ($null -ne $p) { $e[$paar[0]] = Read-Person $p "  $($paar[0])" }
    }
    $k = Step 'm_pKinder' { Invoke-Addison $m 'm_pKinder' }.GetNewClosure()
    if ($null -ne $k) {
        # Was FirstKind/NextKind zurückgeben, ist nicht beschrieben. Deshalb zählt der Vorname; Wiederholungen beenden die Suche.
        $weiter = Step '  FirstKind' { Invoke-Addison $k 'FirstKind' }.GetNewClosure() -Klar
        $da = @{}
        for ($i = 1; $i -le 15 -and $null -ne $weiter; $i++) {
            $vor = "$(Step "  Kind $i KindVorname" { Invoke-Addison $k 'KindVorname' }.GetNewClosure())".Trim()
            $nach = "$(Step "  Kind $i KindFamilienname" { Invoke-Addison $k 'KindFamilienname' }.GetNewClosure())".Trim()
            if (-not $vor -or $da.ContainsKey("$vor $nach")) { break }
            $da["$vor $nach"] = 1
            $e.kinder += "$vor $nach".Trim()
            $weiter = Step '  NextKind' { Invoke-Addison $k 'NextKind' }.GetNewClosure() -Klar
        }
    }
    $zahl = Step 'BankverbindungenCount' { Invoke-Addison $m 'BankverbindungenCount' }.GetNewClosure() -Klar
    for ($i = 0; $i -lt [Math]::Min([int]$zahl, 20); $i++) {
        $b = Step "  Bankverbindung $($i + 1)" { Invoke-Addison $m 'Bankverbindung' @([int]$i) }.GetNewClosure()
        if ($null -eq $b) { continue }
        $bank = "$(Step '    Bankbezeichnung' { Invoke-Addison $b 'Bankbezeichnung' }.GetNewClosure())".Trim()
        $iban = "$(Step '    IBAN' { Invoke-Addison $b 'IBAN' }.GetNewClosure())" -replace '\s'
        $konto = "$(Step '    Kontonummer' { Invoke-Addison $b 'Kontonummer' }.GetNewClosure())" -replace '\s'
        $zweck = "$(Step '    Zweck' { Invoke-Addison $b 'Zweck' }.GetNewClosure())".Trim()
        $ganz = if ($iban) { $iban } else { $konto }
        # Zum Zuordnen genügen die letzten vier Stellen
        $e.konten += [pscustomobject]@{ bank = $bank; ende = $ganz.Substring([Math]::Max(0, $ganz.Length - 4)); zweck = $zweck }
    }
    return [pscustomobject]$e
}

# --- Zweiter Weg: rconnect.dll ---

function Get-Feld([string]$Typ, $Objekt, [string]$Feld) {
    # Über die Schnittstelle statt mit Punkt: PowerShell kommt mit "Kontoinhaber" neben "KontoInhaber" nicht zurecht
    $t = $script:Definitionen.GetType("RConnect.Definitions.$Typ", $true)
    , $t.GetProperty($Feld).GetValue($Objekt, $null)
}

function Import-Rconnect {
    $wo = $Zmis
    if (-not $wo) { $wo = (Get-ItemProperty 'HKLM:\SOFTWARE\ADDISON\Setup\Destinations').ZMIS }
    if (-not $wo) { throw 'Der Programmordner von ADDISON steht nicht in der Registry.' }
    Add-Type -TypeDefinition @'
using System; using System.IO; using System.Reflection; using System.Runtime.InteropServices;
public static class Bausteine {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool SetDllDirectory(string pfad);
    static string[] ordner;
    public static void Suchen(string zmis) {
        ordner = new[] { zmis, Path.Combine(zmis, "assemblies") };
        SetDllDirectory(zmis);
        AppDomain.CurrentDomain.AssemblyResolve += delegate(object s, ResolveEventArgs a) {
            string name = new AssemblyName(a.Name).Name;
            if (name.EndsWith(".resources")) return null;
            foreach (Assembly da in AppDomain.CurrentDomain.GetAssemblies())
                if (string.Equals(da.GetName().Name, name, StringComparison.OrdinalIgnoreCase)) return da;
            foreach (string o in ordner) { string d = Path.Combine(o, name + ".dll"); if (File.Exists(d)) return Assembly.UnsafeLoadFrom(d); }
            return null;
        };
    }
    public static Assembly Laden(string zmis) { return Assembly.UnsafeLoadFrom(Path.Combine(zmis, "assemblies", "rconnect.definitions.dll")); }
}
'@
    [Bausteine]::Suchen($wo)
    $script:Definitionen = [Bausteine]::Laden($wo)
    return "$($script:Definitionen.GetName().Version)"
}

function Select-Rconnect {
    # Sagt nur diesem Vorgang, dass ADDISON gemeint ist (und nicht Akte oder SBS). In ADDISON ändert das nichts.
    $t = $script:Definitionen.GetType('RConnect.Definitions.ResourceConnection', $true)
    $art = [Enum]::Parse($script:Definitionen.GetType('RConnect.Definitions.ResourceConnection+ConnectionType', $true), 'ADDISON')
    $t.GetProperty('CurrentConnectionType').SetValue($null, $art, $null)
    return "$($t.GetProperty('CurrentConnectionType').GetValue($null, $null))"
}

function Open-Rconnect([switch]$Bestehend) {
    $t = $script:Definitionen.GetType('RConnect.Definitions.ResourceConnection', $true)
    # Ohne Angaben: normale Anmeldung mit den Rechten des Benutzers
    if (-not $Bestehend) { return , $t.GetMethod('ConnectToLibrary', [Type[]]@()).Invoke($null, @()) }
    # Die Verbindung mitbenutzen, bei der sich der Benutzer in diesem Vorgang schon angemeldet hat
    $art = $script:Definitionen.GetType('RConnect.Definitions.Enums+OpenMode', $true)
    return , $t.GetMethod('ConnectToLibrary', [Type[]]@($art)).Invoke($null, @([Enum]::Parse($art, 'UseEmbedded')))
}

function Show-Konten($Liste, [string]$Wer) {
    $i = 0
    foreach ($b in $Liste) {
        $i++
        foreach ($f in 'Bankbezeichnung', 'IBAN', 'Konto') { Step "  $Wer Konto $i $f" { Get-Feld 'Bankverbindung' $b $f }.GetNewClosure() | Out-Null }
        foreach ($f in 'Kontoinhaber', 'Privat') { Step "  $Wer Konto $i $f" { Get-Feld 'Bankverbindung' $b $f }.GetNewClosure() -Klar | Out-Null }
    }
    Write-Ergebnis "$Wer Konten gesamt: $i"
}

function Connect-Rconnect {
    if (-not (Step 'rconnect laden' { Import-Rconnect } -Klar)) { return $null }
    Step 'Verbindungsart' { Select-Rconnect } -Klar | Out-Null
    $lib = Step 'ConnectToLibrary' { Open-Rconnect }
    $offen = $null -ne $lib -and (Step 'IsOpen' { $lib.IsOpen() }.GetNewClosure() -Klar)
    $bo = $null
    if (-not $offen) {
        Write-Ergebnis 'Noch einmal, vorher über ADDISON Connect angemeldet:'
        $bo = Step 'Connect' { Connect-Addison }
        if ($null -eq $bo -or -not (Step 'IsOpen' { Invoke-Addison $bo 'IsOpen' }.GetNewClosure() -Klar)) { return $null }
        $lib = Step 'ConnectToLibrary mit bestehender Anmeldung' { Open-Rconnect -Bestehend }
        $offen = $null -ne $lib -and (Step 'IsOpen' { $lib.IsOpen() }.GetNewClosure() -Klar)
        if (-not $offen) {
            $lib = Step 'ConnectToLibrary' { Open-Rconnect }
            $offen = $null -ne $lib -and (Step 'IsOpen' { $lib.IsOpen() }.GetNewClosure() -Klar)
        }
        if (-not $offen) { Step 'Close' { Invoke-Addison $bo 'Close' }.GetNewClosure() | Out-Null; return $null }
    }
    # Ohne diesen Kontext lehnt rconnect jeden Zugriff ab. Er sammelt die geladenen Objekte dieses Vorgangs, bis UnLock sie freigibt.
    $kontext = Step 'Kontext anlegen' { , $lib.Lock() }.GetNewClosure() -Klar
    return @{ lib = $lib; bo = $bo; kontext = $kontext }
}

function Close-Rconnect($Verbindung) {
    $lib = $Verbindung.lib; $bo = $Verbindung.bo
    if ($null -ne $Verbindung.kontext) { Step 'Kontext freigeben' { $lib.UnLock() }.GetNewClosure() -Klar | Out-Null }
    if ($null -eq $bo) { Step 'Close' { $lib.Close() }.GetNewClosure() -Klar | Out-Null }
    else { Step 'Close' { Invoke-Addison $bo 'Close' }.GetNewClosure() | Out-Null }
}

function Get-Nummern($lib) {
    # Alle Mandantennummern; kann rconnect sie nicht aufzählen, dann über ADDISON Connect
    $nummern = Step 'Mandanten über rconnect' {
        $alle = $lib.GetMandanten($false)
        if ($alle -isnot [Collections.IEnumerable]) { throw 'Die Mandanten lassen sich hier nicht aufzählen.' }
        , @(foreach ($m in $alle) { [int64](Get-Feld 'IMandant' $m 'MandantNr') })
    }.GetNewClosure() -Zahl
    if ($null -eq $nummern -or -not @($nummern).Count) {
        $nummern = Step 'Mandanten über ADDISON Connect' {
            $b = Connect-Addison
            $alle = Invoke-Addison $b 'GetMandanten'
            $anzahl = [int](Invoke-Addison $alle 'Count')
            , @(foreach ($i in 0..$anzahl) {  # ob ab 0 oder ab 1 gezählt wird, ist nicht beschrieben
                try { $m = Invoke-Addison $alle 'Item' @([int]$i) } catch { continue }
                if ($null -eq $m) { continue }
                if ([Runtime.InteropServices.Marshal]::IsComObject($m)) { [int64](Invoke-Addison $m 'm_MandantenNr') } else { [int64]$m }
            })
        } -Zahl
    }
    return , @($nummern | Where-Object { $_ -gt 0 } | Sort-Object -Unique)
}

function Read-Eingaenge {
    $v = Connect-Rconnect
    if ($null -eq $v) { return $false }
    $lib = $v.lib
    try {
        $nummern = Get-Nummern $lib
        if (-not $nummern.Count) { return $false }
        $post = Step 'GetPortalNachrichtenVerwaltung' { , $lib.GetPortalNachrichtenVerwaltung() }.GetNewClosure() -Klar
        if ($null -eq $post) { return $false }
        $funde = New-Object Collections.ArrayList; $gesehen = @{}; $fehler = @{}; $erledigt = 0; $beispiel = @{}
        $uhr = [Diagnostics.Stopwatch]::StartNew(); $i = 0
        foreach ($nummer in $nummern) {
            $i++
            if ($i % 100 -eq 0) { Write-Host "  $i von $($nummern.Count) Mandanten, $($funde.Count) offene Eingänge ..." }
            foreach ($kanzlei in $false, $true) {
                try { $nachrichten = $post.GetPortalNachrichten([uint32]$nummer, $kanzlei) }
                catch {
                    $x = $_.Exception; while ($x.InnerException) { $x = $x.InnerException }
                    $fehler["Kanzlei=$kanzlei $($x.GetType().Name): $((Hide-Meldung $x.Message) -replace "(?<!\d)$nummer(?!\d)", '<Nummer>')"]++
                    continue
                }
                foreach ($n in $nachrichten) {
                    try {
                        $kennung = "$(Get-Feld 'IPortalNachrichtDaten' $n 'Id')$(Get-Feld 'IPortalNachrichtDaten' $n 'Referenz')"
                        if ($kennung) { if ($gesehen.ContainsKey($kennung)) { continue }; $gesehen[$kennung] = 1 }
                        if (Get-Feld 'IPortalNachricht' $n 'IsVerarbeitet') { $erledigt++; continue }
                        $art = "$(Get-Feld 'IPortalNachrichtDaten' $n 'Typ')"
                        [void]$funde.Add([pscustomobject]@{ nummer = $nummer; art = $art; wann = [datetime](Get-Feld 'IPortalNachricht' $n 'Empfangen') })
                        if (-not $beispiel.ContainsKey($art)) {
                            $beispiel[$art] = "Beschreibung $(Hide-Text (Get-Feld 'IPortalNachricht' $n 'Beschreibung')), Notiz $(Hide-Text (Get-Feld 'IPortalNachrichtDaten' $n 'Notiz')), Sachgebiet $(Get-Feld 'IPortalNachrichtDaten' $n 'Sachgebiet')"
                        }
                    } catch {
                        $x = $_.Exception; while ($x.InnerException) { $x = $x.InnerException }
                        $fehler["Nachricht $($x.GetType().Name): $((Hide-Meldung $x.Message) -replace "(?<!\d)$nummer(?!\d)", '<Nummer>')"]++
                    }
                }
            }
        }
        Write-Ergebnis "Durchsucht: $i Mandanten in $([int]$uhr.Elapsed.TotalSeconds) s; offen: $($funde.Count), schon bearbeitet: $erledigt"
        foreach ($f in $fehler.Keys) { Write-Ergebnis "FEHLER $($fehler[$f]) mal: $f" }
        $arten = @($funde | Group-Object art | Sort-Object Count -Descending)
        foreach ($g in $arten) { Write-Ergebnis "Art `"$($g.Name)`": $($g.Count) Eingänge, Beispiel: $($beispiel[$g.Name])" }

        $zeilen = @("Unbearbeitete Eingänge aus ADDISON Direkt, Stand $(Get-Date -Format 'dd.MM.yyyy HH:mm')", '')
        if ($fehler.Count) { $zeilen += 'ACHTUNG: Nicht alles war lesbar, die Liste kann unvollständig sein.', '' }
        $je = @($funde | Group-Object nummer | Sort-Object { [int64]$_.Name })
        $zeilen += "Mandanten mit offenen Eingängen: $($je.Count)"
        $zeilen += ($je | ForEach-Object { $_.Name }) -join ', '
        foreach ($g in $arten) {
            $zeilen += '', "--- $(if ($g.Name) { $g.Name } else { 'ohne Art' }) ($($g.Count)) ---"
            foreach ($h in @($g.Group | Group-Object nummer | Sort-Object { [int64]$_.Name })) {
                $neu = ($h.Group | Measure-Object wann -Maximum).Maximum
                $zeilen += "$($h.Name): $($h.Count), neuester vom $($neu.ToString('dd.MM.yyyy'))"
            }
        }
        [IO.File]::WriteAllText($Liste, ($zeilen -join "`r`n") + "`r`n", (New-Object Text.UTF8Encoding $true))
        return $fehler.Count -eq 0
    } finally { Close-Rconnect $v }
}

function Test-Rconnect([int]$Nr) {
    $v = Connect-Rconnect
    if ($null -eq $v) { return $false }
    $lib = $v.lib
    try {
        $m = Step 'GetMandant' { , $lib.GetMandant([uint32]$Nr, $false) }.GetNewClosure() -Klar
        if ($null -eq $m) { return $false }
        $d = Step 'GetMandantenInterface' { , $m.GetMandantenInterface([Nullable[DateTime]](Get-Date)) }.GetNewClosure() -Klar
        if ($null -eq $d) { return $false }
        $i = 0
        $kinder = Step 'GetKinder' { , $d.GetKinder() }.GetNewClosure() -Klar
        foreach ($k in $kinder) {
            $i++
            $kontakt = Step "  Kind $i Kontakt" { Get-Feld 'IKind' $k 'Kontakt' }.GetNewClosure() -Klar
            if ($null -eq $kontakt) { continue }
            foreach ($f in 'Name', 'Name2') { Step "  Kind $i $f" { Get-Feld 'IKontakt' $kontakt $f }.GetNewClosure() | Out-Null }
            $person = Step "  Kind $i PersonDaten" { Get-Feld 'IKontakt' $kontakt 'PersonDaten' }.GetNewClosure() -Klar
            if ($null -eq $person) { continue }
            foreach ($f in 'Vorname', 'Name') { Step "  Kind $i Person $f" { Get-Feld 'IKontaktPerson' $person $f }.GetNewClosure() | Out-Null }
        }
        Write-Ergebnis "Kinder gesamt: $i"
        Show-Konten (Step 'Bankverbindungen' { Get-Feld 'IMandantenDaten' $d 'Bankverbindungen' }.GetNewClosure() -Klar) 'Mandant'
        $art = [Enum]::Parse($script:Definitionen.GetType('RConnect.Definitions.Enums+KontaktType', $true), 'Ehegatte')
        $eheg = Step 'Ehegatte' { $d.GetKontaktInterface($art) }.GetNewClosure() -Klar
        if ($null -ne $eheg) { Show-Konten (Step '  Bankverbindungen' { Get-Feld 'IKontakt' $eheg 'Bankverbindungen' }.GetNewClosure() -Klar) 'Ehegatte' }
        return $true
    } finally { Close-Rconnect $v }
}

if ([IntPtr]::Size -ne 4 -and -not $Nachbau) {
    [Console]::Error.WriteLine('Bitte Test-starten.bat benutzen: ADDISON Connect braucht die 32-Bit-PowerShell.'); exit 2
}
if ($Mandant -le 0 -and -not $Eingaenge) { [Console]::Error.WriteLine('Bitte eine Mandantennummer angeben.'); exit 2 }

if ($Eingaenge) {
    [IO.File]::WriteAllText($Ziel, "Eingänge aus ADDISON Direkt, Bericht ohne Namen und Mandantennummern`r`n`r`n", (New-Object Text.UTF8Encoding $true))
    if (Test-Path $Liste) { Remove-Item $Liste }  # sonst sieht eine alte Liste wie eine neue aus
    Write-Host 'Falls ADDISON nach der Anmeldung fragt, bitte dort anmelden. Das Fenster kann verdeckt sein.' -ForegroundColor Yellow
    $gut = Read-Eingaenge
    Write-Ergebnis $(if ($gut) { 'FERTIG: Eingänge gelesen.' } else { 'FERTIG: Es hat nicht oder nicht vollständig geklappt.' })
    if (Test-Path $Liste) { Write-Host "`nNur hier und in Neue-Eingaenge.txt:`n" -ForegroundColor Cyan; Write-Host ([IO.File]::ReadAllText($Liste)) }
    exit $(if ($gut) { 0 } else { 1 })
}
if ($Voll) {
    Write-Ergebnis "`r`nZweiter Test: rconnect (W1, W2 ... zählen hier neu)"
    $gut = Test-Rconnect $Mandant
    Write-Ergebnis $(if ($gut) { 'FERTIG: rconnect gelesen.' } else { 'FERTIG: rconnect hat noch nicht geklappt.' })
    exit $(if ($gut) { 0 } else { 1 })
}
if ($Test) {
    [IO.File]::WriteAllText($Ziel, "ADDISON-Verbindungstest`r`nNamen stehen als W1, W2 ... da, gleiche Wörter haben die gleiche Nummer.`r`n`r`n", (New-Object Text.UTF8Encoding $true))
    Write-Ergebnis "PowerShell $($PSVersionTable.PSVersion), $([IntPtr]::Size * 8) Bit"
    Write-Host 'Falls ADDISON jetzt nach der Anmeldung fragt, bitte dort anmelden. Das Fenster kann verdeckt sein.' -ForegroundColor Yellow
}
$bo = $null; $ergebnis = $null; $verbunden = $false; $grund = 'ADDISON hat die Verbindung nicht geöffnet.'
try {
    if ($Test) { $bo = Step 'Connect' { Connect-Addison } }
    else { try { $bo = Connect-Addison } catch { $grund = $_.Exception.Message } }
    if ($null -ne $bo) {
        $verbunden = [bool](Step 'IsOpen' { Invoke-Addison $bo 'IsOpen' } -Klar)
        if ($verbunden) {
            $ergebnis = Read-Mandant $bo $Mandant
            if ($null -eq $ergebnis) { $grund = 'Den Mandanten hat ADDISON nicht gefunden.' }
            if ($Test) {
                $alle = Step 'GetMandanten' { Invoke-Addison $bo 'GetMandanten' }
                if ($null -ne $alle) { Step '  Count' { Invoke-Addison $alle 'Count' } -Klar | Out-Null }
            }
        }
    }
    if ($Test -and -not $verbunden) {
        # ADDISON sammelt seine Meldungen, statt sie anzuzeigen
        $p = if ($Nachbau) { $null } else { Step 'Meldungen von ADDISON' { New-Object -ComObject 'Abasic.AddProtokoll' } }
        for ($i = 0; $null -ne $p -and $i -lt 30; $i++) {
            try { $z = Invoke-Addison $p 'GetNextLine' } catch { break }
            if (-not $z) { break }
            Write-Ergebnis "  $(Hide-Meldung $z)"
        }
    }
} finally {
    if ($verbunden) { Step 'Close' { Invoke-Addison $bo 'Close' } | Out-Null }
}

if ($Test) {
    $gut = $verbunden -and $null -ne $ergebnis -and $ergebnis.name
    Write-Ergebnis $(if ($gut) { 'FERTIG: Verbindung steht, Mandant gelesen.' } else { 'FERTIG: Es hat noch nicht geklappt.' })
    if ($gut) {
        Write-Host "`nNur hier im Fenster, nicht in der Datei - stimmt das?" -ForegroundColor Cyan
        Write-Host "  Name:     $($ergebnis.name)"
        Write-Host "  Ehegatte: $(($ergebnis.ehegatte | Where-Object { $_ }) -join ' | ')"
        Write-Host "  Kinder:   $($ergebnis.kinder -join ', ')"
        Write-Host "  Konten:   $(($ergebnis.konten | ForEach-Object { "$($_.bank) $($_.ende)" }) -join ', ')"
    }
    exit $(if ($gut) { 0 } else { 1 })
}
if ($null -eq $ergebnis) { [Console]::Error.WriteLine($grund); exit 1 }
[Console]::Out.WriteLine(($ergebnis | ConvertTo-Json -Depth 4 -Compress))
exit 0
