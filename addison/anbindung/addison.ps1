<#
Verbindung zu ADDISON über "ADDISON Connect". Liest nur, ändert nichts in ADDISON.

  -Mandant 10023          gibt den Mandanten als JSON aus (Name, Ehegatte, Kinder, Konten) - für andere Programme
  -Mandant 10023 -Test    probiert jeden Lesebefehl einzeln und schreibt Testergebnis.txt ohne Namen und Nummern

Muss in der 32-Bit-PowerShell laufen; Test-starten.bat sorgt dafür.
#>
param(
    [int]$Mandant = 0,
    [switch]$Test,
    [string]$Ziel = (Join-Path $PSScriptRoot 'Testergebnis.txt'),
    [string]$Nachbau = ''   # nur für die Tests: Skriptdatei, die ADDISON nachahmt
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false

# Die einzigen Befehle, die dieses Programm an ADDISON schickt. Alle lesen nur, außer Connect/Close (An- und Abmelden).
$script:Erlaubt = 'Connect', 'Close', 'IsOpen', 'GetMandant', 'GetMandanten', 'Count',
    'm_Name', 'm_Name1', 'm_Name2', 'm_Name3', 'm_Name4', 'm_Anrede', 'm_AnredeEheleute', 'm_IsAktiv', 'IsTypPrivat', 'IsTypFirma',
    'm_pPrivatMandant', 'm_pFirmenMandant', 'm_pEhegatte', 'm_pKinder', 'FirstKind', 'NextKind', 'KindVorname', 'KindFamilienname',
    'BankverbindungenCount', 'Bankverbindung', 'Bankbezeichnung', 'IBAN', 'Kontonummer', 'Zweck', 'GetNextLine'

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

function Step([string]$Name, [scriptblock]$Tun, [switch]$Klar) {
    if (-not $Test) { try { return , (& $Tun) } catch { return $null } }
    [IO.File]::AppendAllText($Ziel, "$Name ... ", (New-Object Text.UTF8Encoding $true))
    $uhr = [Diagnostics.Stopwatch]::StartNew()
    try {
        $w = & $Tun
        $wie = if ($null -eq $w) { 'nichts' } elseif ([Runtime.InteropServices.Marshal]::IsComObject($w)) { 'Objekt' }
               elseif ($Klar) { "$w" } else { Hide-Text "$w" }
        Write-Ergebnis "OK  $wie  [$($uhr.ElapsedMilliseconds) ms]"
        return , $w
    } catch {
        Write-Ergebnis ('FEHLER 0x{0:X8} {1}  [{2} ms]' -f $_.Exception.HResult, (Hide-Meldung $_.Exception.Message), $uhr.ElapsedMilliseconds)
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

if ([IntPtr]::Size -ne 4 -and -not $Nachbau) {
    [Console]::Error.WriteLine('Bitte Test-starten.bat benutzen: ADDISON Connect braucht die 32-Bit-PowerShell.'); exit 2
}
if ($Mandant -le 0) { [Console]::Error.WriteLine('Bitte eine Mandantennummer angeben.'); exit 2 }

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
