<#
Verbindung zur Finanzbuchhaltung von ADDISON über "ADDISON Connect". Muss in der 32-Bit-PowerShell laufen.

  -Aktion Lesen   -Mandant 10023 -Tag 2026-12-01 -Ziel d.json                   Wirtschaftsjahr, Konten und Steuerschlüssel
  -Aktion Verlauf -Mandant 10023 -Tag 2026-12-01 -Konten 70010,70011 -Ziel ...   bisherige Buchungen dieser Konten
  -Aktion Treiber -Ziel d.json                                                   Texte aus den Importbausteinen, sucht den Treibernamen
  -Aktion Test    -Mandant 10023 -Tag 2026-12-01 -Ziel Testergebnis.txt          Bericht ohne Namen, Nummern und Beträge
  -Aktion Buchen  -Mandant 10023 -Tag 2026-12-01 -Datei EXTF_x.csv -Stapel ".." -Treiber ".." -Variante .. -Ziel ...

Nur "Buchen" ändert etwas in ADDISON: Es legt einen neuen, offenen Buchungsstapel an.
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet('Lesen', 'Verlauf', 'Treiber', 'Test', 'Buchen')][string]$Aktion,
    [int]$Mandant = 0,
    [string]$Tag = '',
    [string]$Konten = '',
    [string]$Datei = '',
    [string]$Stapel = '',
    [string]$Treiber = '',
    [string]$Variante = 'Extension',
    [Parameter(Mandatory = $true)][string]$Ziel,
    [string]$Protokoll = '',  # hier schreibt jeder Schritt sofort eine Zeile
    [string]$Nachbau = ''  # nur für die Tests
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$script:Halten = @()
$script:Kultur = [Globalization.CultureInfo]::InvariantCulture

# Alle Befehle, die dieses Programm an ADDISON schicken darf
$script:Lesen = 'Connect', 'Close', 'IsOpen', 'GetMandant', 'm_Name', 'AttachMandantenNr', 'SearchFibuWJ', 'GetWJDate', 'GetWJPos', 'GetLastWJ', 'GetFibuProject', 'm_Beginn', 'm_Ende',
    'm_Kontenrahmen', 'm_Sachkonten', 'm_Kreditorkonten', 'm_Debitorkonten', 'GetFirst', 'GetNext', 'm_KontoNr', 'm_SteuerSL', 'm_Gesperrt',
    'HasBuchungen', 'CreateSteuerSlContainer', 'm_Nummer', 'm_Bezeichnung', 'm_ProzentSatz', 'm_SteuerartText', 'LoadBuchungen', 'Seek',
    'm_Gegenkonto', 'm_Betrag', 'm_BelegNr', 'm_BelegDatum', 'm_Buchungstext', 'm_IsABBuchung', 'IsStornoBuchung',
    'getBuchungsstapelWJ', 'm_Count', 'Get', 'AnzahlBuchungen', 'GetBuchung', 'SeekKontierZeile', 'm_Konto', 'm_Steuerbetrag', 'm_Steuerschluessel', 'm_Belegnummer1',
    'SetFilterOnOffeneBuchStapel', 'AnzahlImportierteBuchungen', 'm_Abbruchposition', 'FirstErrorDescription', 'NextErrorDescription', 'Results', 'Count', 'Item', 'Status', 'DatensatzNummer'
$script:Schreiben = 'StartImport'
$script:Setzen = 'strImportDatei', 'str_ImportVariante', 'strTreiberName', 'b_AktSumme', 'b_DosFormat', 'b_KontenModus',
    'm_SichernUndLoeschen', 'DefaultBuchungsstapelName', 'str_BuchungsText', 'b_AnhaengenAnDefaultStapelname'

function Write-Schritt([string]$Text) {
    if (-not $Protokoll) { return }
    try { [IO.File]::AppendAllText($Protokoll, "$(Get-Date -Format 'dd.MM.yyyy HH:mm:ss')    ADDISON: $Text`r`n", (New-Object Text.UTF8Encoding $false)) } catch { }
}

function Invoke-Com($Objekt, [string]$Befehl, [object[]]$Werte = @(), [switch]$Zurueck) {
    if ($script:Lesen -cnotcontains $Befehl -and -not ($Aktion -eq 'Buchen' -and $script:Schreiben -ccontains $Befehl)) { throw "Der Befehl $Befehl ist hier nicht erlaubt." }
    $art = [Reflection.BindingFlags]'GetProperty,InvokeMethod'
    try {
        if ($Zurueck) {  # Werte, die ADDISON selbst füllt
            $m = New-Object Reflection.ParameterModifier $Werte.Count
            for ($i = 0; $i -lt $Werte.Count; $i++) { $m.Item($i) = $true }
            $w = [System.__ComObject].InvokeMember($Befehl, $art, $null, $Objekt, $Werte, [Reflection.ParameterModifier[]]@($m), $null, $null)
        }
        else { $w = [System.__ComObject].InvokeMember($Befehl, $art, $null, $Objekt, $Werte) }
        if ($null -eq $w -or $w -is [DBNull]) { return $null }
        return , $w
    }
    catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; throw "$($Befehl): $($e.Message)" }
}

function Set-Com($Objekt, [string]$Feld, $Wert) {
    if ($Aktion -ne 'Buchen' -or $script:Setzen -cnotcontains $Feld) { throw "Das Feld $Feld darf hier nicht gesetzt werden." }
    try { [void][System.__ComObject].InvokeMember($Feld, [Reflection.BindingFlags]'SetProperty', $null, $Objekt, @($Wert)) }
    catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; throw "$Feld lässt sich nicht setzen: $($e.Message)" }
}

function New-Com([string]$Klasse) {
    if ($Nachbau) { return , [Runtime.InteropServices.Marshal]::BindToMoniker("script:$Nachbau#$($Klasse.Split('.')[1])") }
    return , (New-Object -ComObject $Klasse)
}

function Read-Zahl($Wert) { if ($null -eq $Wert) { return $null }; ([decimal]$Wert).ToString('0.00', $script:Kultur) }
function Read-Tag($Wert) { try { ([datetime]$Wert).ToString('yyyy-MM-dd') } catch { '' } }

function Write-Json($Daten) {
    [IO.File]::WriteAllText($Ziel, (ConvertTo-Json $Daten -Depth 6 -Compress), (New-Object Text.UTF8Encoding $false))
}

function Get-Spanne($wj) {
    # Beginn und Ende, oder nichts, wenn ADDISON ein leeres Jahr geliefert hat
    if ($null -eq $wj) { return $null }
    try { $a = [datetime](Invoke-Com $wj 'm_Beginn'); $b = [datetime](Invoke-Com $wj 'm_Ende') } catch { return $null }
    if ($a.Year -lt 1950 -or $b -lt $a) { return $null }
    return @{ von = $a.Date; bis = $b.Date; text = "$($a.ToString('dd.MM.yyyy')) bis $($b.ToString('dd.MM.yyyy'))" }
}

function Find-Jahr($p, [datetime]$Am) {
    # Mehrere Wege, denn SearchFibuWJ findet am echten ADDISON nicht immer etwas. Es gilt nur ein Jahr, in dem der Tag liegt.
    $wege = [ordered]@{ 'SearchFibuWJ' = @([int]$Am.Month, [int]$Am.Year); 'GetWJDate' = @($Am); 'GetLastWJ' = @() }
    $da = @{}
    foreach ($weg in $wege.Keys) {
        try { $wj = Invoke-Com $p $weg $wege[$weg] } catch { Write-Schritt "$weg geht nicht: 0x$('{0:X8}' -f $_.Exception.HResult)"; continue }
        $s = Get-Spanne $wj
        Write-Schritt "$weg findet $(if ($s) { $s.text } elseif ($null -eq $wj) { 'nichts' } else { 'ein Jahr ohne Daten' })"
        if ($s) { $da[$s.von] = $s.text; if ($Am.Date -ge $s.von -and $Am.Date -le $s.bis) { return @{ wj = $wj; da = $da } } }
    }
    foreach ($i in 0..60) {  # ob ab 0 oder ab 1 gezählt wird, ist nicht beschrieben
        try { $wj = Invoke-Com $p 'GetWJPos' @([int]$i) } catch { $wj = $null }
        $s = Get-Spanne $wj
        if (-not $s) { if ($i -ge 1) { break } else { continue } }
        $da[$s.von] = $s.text
        if ($Am.Date -ge $s.von -and $Am.Date -le $s.bis) { Write-Schritt "GetWJPos findet $($s.text)"; return @{ wj = $wj; da = $da } }
    }
    return @{ wj = $null; da = $da }
}

function Open-Jahr($bo, [datetime]$Am) {
    Write-Schritt 'Mandant öffnen'
    $m = Invoke-Com $bo 'GetMandant' @($Mandant)
    if ($null -eq $m) { throw "ADDISON hat den Mandanten $Mandant nicht gefunden." }
    $p = New-Com 'Afibu.AddFibuProjectImp'
    [void](Invoke-Com $p 'AttachMandantenNr' @($Mandant))
    Write-Schritt 'Wirtschaftsjahr öffnen'
    $f = Find-Jahr $p $Am; $wj = $f.wj
    if ($null -eq $wj) {
        $grund = "Für $($Am.ToString('MM.yyyy')) gibt es bei diesem Mandanten kein Wirtschaftsjahr in der Finanzbuchhaltung."
        if ($f.da.Count) { throw "$grund Vorhanden: $((@($f.da.Keys | Sort-Object -Descending | Select-Object -First 5 | ForEach-Object { $f.da[$_] })) -join ', '). Bitte oben einen Tag aus einem dieser Jahre eingeben oder das neue Jahr in ADDISON anlegen." }
        $leer = $false
        try { $leer = $null -eq (Invoke-Com $m 'GetFibuProject') } catch { }
        throw "$grund $(if ($leer) { 'Er hat in ADDISON gar keine Finanzbuchhaltung.' } else { 'ADDISON nennt auch kein anderes Jahr.' })"
    }
    $script:Halten += , @($m, $p)  # sonst räumt .NET das Projekt weg, während seine Konten noch gelesen werden
    return @{ mandant = $m; wj = $wj }
}

function Read-Konten($wj, [string]$Sammlung, [string]$Art, [datetime]$Am) {
    Write-Schritt "$($Sammlung.Substring(2)) lesen"
    $liste = Invoke-Com $wj $Sammlung
    $gesehen = @{}
    if ($null -eq $liste) { return }
    $k = Invoke-Com $liste 'GetFirst'
    while ($null -ne $k) {
        $nr = "$(Invoke-Com $k 'm_KontoNr')".Trim()
        if (-not $nr -or $gesehen.ContainsKey($nr)) { break }
        $gesehen[$nr] = 1
        $e = [ordered]@{ nr = $nr; name = "$(Invoke-Com $k 'm_Name')".Trim(); art = $Art; gesperrt = [bool][int](Invoke-Com $k 'm_Gesperrt') }
        if ($Art -eq 'S') {
            $e.steuer = [int](Invoke-Com $k 'm_SteuerSL' @($Am))
            $e.benutzt = [bool][int](Invoke-Com $k 'HasBuchungen')
        }
        [pscustomobject]$e
        $k = Invoke-Com $liste 'GetNext'
    }
}

function Read-Steuer($wj) {
    Write-Schritt 'Steuerschlüssel lesen'
    $c = Invoke-Com $wj 'CreateSteuerSlContainer'
    $gesehen = @{}
    if ($null -eq $c) { return }
    $s = Invoke-Com $c 'GetFirst'
    while ($null -ne $s) {
        $nr = [int](Invoke-Com $s 'm_Nummer')
        if ($gesehen.ContainsKey($nr)) { break }
        $gesehen[$nr] = 1
        [pscustomobject]@{ nr = $nr; name = "$(Invoke-Com $s 'm_Bezeichnung')".Trim(); satz = Read-Zahl (Invoke-Com $s 'm_ProzentSatz'); art = "$(Invoke-Com $s 'm_SteuerartText')".Trim() }
        $s = Invoke-Com $c 'GetNext'
    }
}

function Read-Blatt([string]$Konto, [datetime]$Beginn) {
    $b = New-Com 'Afibu.RwKontenblatt'
    Write-Schritt 'Kontenblatt lesen'
    [void](Invoke-Com $b 'LoadBuchungen' @($Mandant, $Konto, $Beginn, 1, 15))
    for ($i = 0; $i -lt 3000 -and [int](Invoke-Com $b 'Seek' @([int]$i)) -eq 0; $i++) {
        if ([int](Invoke-Com $b 'm_IsABBuchung') -or [int](Invoke-Com $b 'IsStornoBuchung')) { continue }
        [pscustomobject]@{ konto = $Konto; gegenkonto = "$(Invoke-Com $b 'm_Gegenkonto')".Trim(); betrag = Read-Zahl (Invoke-Com $b 'm_Betrag')
                           beleg = "$(Invoke-Com $b 'm_BelegNr')".Trim(); datum = Read-Tag (Invoke-Com $b 'm_BelegDatum'); text = "$(Invoke-Com $b 'm_Buchungstext')".Trim() }
    }
}

function Read-Stapel($wj, [string]$Name) {
    # Zur Kontrolle: Was steht nach dem Import wirklich im Stapel?
    $alle = Invoke-Com $wj 'getBuchungsstapelWJ'
    [void](Invoke-Com $alle 'SetFilterOnOffeneBuchStapel')
    $anzahl = [int](Invoke-Com $alle 'm_Count')
    foreach ($i in 0..$anzahl) {  # ob ab 0 oder ab 1 gezählt wird, ist nicht beschrieben
        try { $s = Invoke-Com $alle 'Get' @([int]$i) } catch { continue }
        if ($null -eq $s -or "$(Invoke-Com $s 'm_Name')".Trim() -ne $Name) { continue }
        foreach ($j in 0..([int](Invoke-Com $s 'AnzahlBuchungen'))) {
            try {
                $b = Invoke-Com $s 'GetBuchung' @([int]$j)
                if ($null -eq $b) { continue }
                [void](Invoke-Com $b 'SeekKontierZeile' @(0))
                [pscustomobject]@{ konto = "$(Invoke-Com $b 'm_Konto')".Trim(); gegenkonto = "$(Invoke-Com $b 'm_Gegenkonto')".Trim(); betrag = Read-Zahl (Invoke-Com $b 'm_Betrag')
                                   steuer = Read-Zahl (Invoke-Com $b 'm_Steuerbetrag'); schluessel = "$(Invoke-Com $b 'm_Steuerschluessel')".Trim(); beleg = "$(Invoke-Com $b 'm_Belegnummer1')".Trim() }
            } catch { continue }
        }
        return
    }
}

function Start-Buchen {
    $e = [ordered]@{ gestartet = $false; rueckgabe = $null; gebucht = 0; meldungen = @(); ergebnisse = @(); stapel = @(); abbruch = 0 }
    $i = New-Com 'Afibu.RwBuchungsImport'
    # Erst alles einstellen; geht davon etwas nicht, wird nicht gebucht
    Set-Com $i 'm_SichernUndLoeschen' ([int]0)      # sonst löscht ADDISON die Importdatei
    Set-Com $i 'b_AktSumme' ([int]0)                # Stapel bleibt offen und wird nicht sofort aktualisiert
    Set-Com $i 'b_DosFormat' ([int]0)
    Set-Com $i 'b_KontenModus' ([int]1)             # bestehende Konten nie ändern
    Set-Com $i 'b_AnhaengenAnDefaultStapelname' ([int]0)
    Set-Com $i 'DefaultBuchungsstapelName' $Stapel
    Set-Com $i 'str_ImportVariante' $Variante
    Set-Com $i 'strTreiberName' $Treiber
    Set-Com $i 'strImportDatei' $Datei
    Write-Schritt 'Import beginnt'
    $e.gestartet = $true
    Write-Json $e  # bricht ADDISON ab, weiß das Programm trotzdem, dass der Import begonnen hatte
    $e.rueckgabe = "$(Invoke-Com $i 'StartImport' @($Mandant, $Datei))"
    $e.gebucht = [int](Invoke-Com $i 'AnzahlImportierteBuchungen')
    Write-Schritt "Import beendet, $($e.gebucht) Buchungen"
    try { $e.abbruch = [int](Invoke-Com $i 'm_Abbruchposition') } catch { }
    try {
        $z = "$(Invoke-Com $i 'FirstErrorDescription' @('', 0) -Zurueck)"
        for ($n = 0; $z.Trim() -and $n -lt 200; $n++) { $e.meldungen += $z.Trim(); $z = "$(Invoke-Com $i 'NextErrorDescription' @('', 0) -Zurueck)" }
    } catch { $e.meldungen += "Protokoll nicht lesbar: $($_.Exception.Message)" }
    try {
        $r = Invoke-Com $i 'Results'
        $anzahl = [int](Invoke-Com $r 'Count')
        for ($n = 0; $n -lt $anzahl; $n++) {
            $x = Invoke-Com $r 'Item' @([int]$n)
            $e.ergebnisse += [pscustomobject]@{ status = [int](Invoke-Com $x 'Status'); satz = [int](Invoke-Com $x 'DatensatzNummer') }
        }
    } catch { $e.meldungen += "Einzelergebnisse nicht lesbar: $($_.Exception.Message)" }
    return $e
}

function Find-Treiber {
    # Der Name, unter dem sich ein Importbaustein anmeldet, steht als Text in seiner Datei. Die Dateien werden nur gelesen.
    $ordner = Join-Path ${env:ProgramFiles(x86)} 'ADDISON\Connect\boext'
    foreach ($d in 'DTVIMPEX.dll', 'fasciimp.dll') {
        $pfad = Join-Path $ordner $d
        if (-not (Test-Path $pfad)) { continue }
        $roh = [IO.File]::ReadAllBytes($pfad)
        foreach ($text in [Text.Encoding]::GetEncoding(1252).GetString($roh), [Text.Encoding]::Unicode.GetString($roh)) {
            foreach ($m in [regex]::Matches($text, '[\x20-\x7EäöüÄÖÜß]{4,60}')) {
                if ($m.Value -match '(?i)datev|self|ascii|import' -and $m.Value -notmatch '[\\@?%=<>{}]|\.(cpp|h|pdb|dll)\b') { [pscustomobject]@{ datei = $d; text = $m.Value.Trim() } }
            }
        }
    }
}

# --- Test: Bericht ohne Namen, Nummern und Beträge ---

function Write-Zeile([string]$Text) { [IO.File]::AppendAllText($Ziel, "$Text`r`n", (New-Object Text.UTF8Encoding $true)); Write-Host $Text }

function Step([string]$Name, [scriptblock]$Tun, [scriptblock]$Zeigen = { '' }) {
    $uhr = [Diagnostics.Stopwatch]::StartNew()
    try { $w = & $Tun; Write-Zeile "$Name ... OK  $(& $Zeigen $w)  [$($uhr.ElapsedMilliseconds) ms]"; return , $w }
    catch {
        $t = $_.Exception.Message -replace '\s+', ' ' -replace '\\\\[^\s"'']+', '<Pfad>' -replace '(?i)\b[a-z]:\\[^\s"'']+', '<Pfad>' -replace '(?<![0-9A-Fa-fx])\d{4,}(?![0-9A-Fa-f])', '<Nummer>'
        Write-Zeile ("$Name ... FEHLER 0x{0:X8} {1}  [{2} ms]" -f $_.Exception.HResult, ($t -replace "(?<!\d)$Mandant(?!\d)", '<Nummer>'), $uhr.ElapsedMilliseconds)
        return $null
    }
}

function Test-Fibu($bo, [datetime]$Am) {
    $j = Step 'Wirtschaftsjahr öffnen' { Open-Jahr $bo $Am }
    if ($null -eq $j) { return $false }
    $wj = $j.wj
    $beginn = Step 'Beginn und Ende' { [datetime](Invoke-Com $wj 'm_Beginn') } { param($w) "$($w.ToString('dd.MM.yyyy')) bis $(Read-Tag (Invoke-Com $wj 'm_Ende'))" }
    Step 'Kontenrahmen' { Invoke-Com $wj 'm_Kontenrahmen' } { param($w) "$w" } | Out-Null
    $s = Step 'Sachkonten' { , @(Read-Konten $wj 'm_Sachkonten' 'S' $Am) } { param($w) "$($w.Count) Stück, bebucht $(@($w | Where-Object benutzt).Count), mit Steuerschlüssel $(@($w | Where-Object steuer).Count), Stellen $((@($w | ForEach-Object { $_.nr.Length } | Sort-Object -Unique)) -join '/')" }
    $k = Step 'Kreditoren' { , @(Read-Konten $wj 'm_Kreditorkonten' 'K' $Am) } { param($w) "$($w.Count) Stück" }
    Step 'Debitoren' { , @(Read-Konten $wj 'm_Debitorkonten' 'D' $Am) } { param($w) "$($w.Count) Stück" } | Out-Null
    Step 'Steuerschlüssel' { , @(Read-Steuer $wj) } { param($w) (@($w | ForEach-Object { "$($_.nr)=$($_.name) ($($_.satz) %, $($_.art))" }) -join '; ') } | Out-Null
    foreach ($nr in @($k | Select-Object -First 3 | ForEach-Object nr)) {
        Step 'Kontenblatt eines Kreditors' { , @(Read-Blatt $nr $beginn) }.GetNewClosure() { param($w) "$($w.Count) Buchungen, mit Gegenkonto $(@($w | Where-Object gegenkonto).Count), Beträge über 0: $(@($w | Where-Object { [decimal]::Parse($_.betrag, $script:Kultur) -gt 0 }).Count)" } | Out-Null
    }
    Step 'Importbaustein anlegen (kein Import)' { [void](New-Com 'Afibu.RwBuchungsImport') } | Out-Null
    return $null -ne $s -and $s.Count -gt 0
}

if ([IntPtr]::Size -ne 4 -and -not $Nachbau) { [Console]::Error.WriteLine('ADDISON Connect braucht die 32-Bit-PowerShell.'); exit 2 }
$bo = $null; $offen = $false; $ende = 0
try {
    if ($Aktion -eq 'Treiber') { Write-Json @{ texte = @(Find-Treiber | Sort-Object datei, text -Unique) }; exit 0 }
    $am = [datetime]::ParseExact($Tag, 'yyyy-MM-dd', $script:Kultur)
    if ($Mandant -le 0) { throw 'Bitte eine Mandantennummer angeben.' }
    if ($Aktion -eq 'Test') { [IO.File]::WriteAllText($Ziel, "Test der Buchhaltungsanbindung, ohne Namen, Nummern und Beträge`r`n`r`n", (New-Object Text.UTF8Encoding $true)) }
    Write-Schritt "$Aktion, ADDISON Connect laden"
    $bo = New-Com 'Abasic.AddBOManager'
    Write-Schritt 'Anmelden. Geht es hier nicht weiter, wartet ADDISON wohl auf eine Anmeldung.'
    [void](Invoke-Com $bo 'Connect')
    Write-Schritt 'Angemeldet'
    $offen = [bool][int](Invoke-Com $bo 'IsOpen')
    if (-not $offen) { throw 'ADDISON hat die Verbindung nicht geöffnet. Ist ADDISON gestartet und angemeldet?' }
    if ($Aktion -eq 'Test') {
        $gut = Test-Fibu $bo $am
        Write-Zeile "`r`nMögliche Treibernamen:"
        foreach ($t in @(Find-Treiber | Sort-Object datei, text -Unique)) { Write-Zeile "  $($t.datei): $($t.text)" }
        Write-Zeile $(if ($gut) { 'FERTIG: Konten gelesen.' } else { 'FERTIG: Es hat noch nicht geklappt.' })
        if (-not $gut) { $ende = 1 }
    }
    else {
        $j = Open-Jahr $bo $am; $wj = $j.wj
        switch ($Aktion) {
            'Lesen' {
                $alleKonten = @(Read-Konten $wj 'm_Sachkonten' 'S' $am) + @(Read-Konten $wj 'm_Kreditorkonten' 'K' $am) + @(Read-Konten $wj 'm_Debitorkonten' 'D' $am)
                Write-Json ([ordered]@{ mandant = $Mandant; name = "$(Invoke-Com $j.mandant 'm_Name')".Trim(); beginn = Read-Tag (Invoke-Com $wj 'm_Beginn'); ende = Read-Tag (Invoke-Com $wj 'm_Ende')
                                        kontenrahmen = "$(Invoke-Com $wj 'm_Kontenrahmen')"; konten = $alleKonten; steuer = @(Read-Steuer $wj) })
            }
            'Verlauf' {
                $beginn = [datetime](Invoke-Com $wj 'm_Beginn')
                $zeilen = foreach ($nr in $Konten.Split(',') | Where-Object { $_ -match '^\d+$' }) {
                    Read-Blatt $nr $beginn
                    try { Read-Blatt $nr $beginn.AddYears(-1) } catch { }  # Vorjahr, falls es eines gibt
                }
                Write-Json @{ buchungen = @($zeilen) }
            }
            'Buchen' {
                if (-not (Test-Path -LiteralPath $Datei)) { throw 'Die Importdatei fehlt.' }
                if (-not $Treiber -or -not $Stapel) { throw 'Treibername oder Stapelname fehlt.' }
                $e = Start-Buchen
                try { $e.stapel = @(Read-Stapel (Open-Jahr $bo $am).wj $Stapel) } catch { $e.meldungen += "Der Stapel ließ sich nicht zur Kontrolle lesen: $($_.Exception.Message)" }
                Write-Json $e
            }
        }
    }
}
catch { [Console]::Error.WriteLine(($_.Exception.Message -replace '\s+', ' ')); $ende = 1 }
finally { if ($offen) { Write-Schritt 'Abmelden'; try { [void](Invoke-Com $bo 'Close') } catch { } } }
Write-Schritt "Fertig, Rückgabe $ende"
exit $ende
