<#
Sammelt, wie sich die auf diesem Rechner installierte ADDISON-Software ansteuern lässt.

Liest nur. ADDISON wird nicht gestartet, die Datenbank nicht geöffnet, nichts wird verändert oder verschickt.
Kennwörter, Benutzer-, Rechner- und Servernamen werden beim Schreiben ersetzt. Datenordner werden übersprungen.
#>
param(
    [string[]]$Ordner = @(),          # zusätzliche Programmordner, falls ADDISON nicht gefunden wird
    [string[]]$OhneLaufwerk = @('N'), # diese Laufwerke werden nie angefasst
    [int]$Minuten = 5,                # Zeitgrenze je Abschnitt
    [string]$Ziel = '',               # wohin das Ergebnis kommt, sonst neben dieses Programm
    [switch]$OhneRegistry             # nur für Tests: allein die angegebenen Ordner ansehen
)
$ErrorActionPreference = 'Stop'
$hier = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($ExecutionContext.SessionState.LanguageMode -ne 'FullLanguage') {
    Write-Host "Auf diesem Rechner ist PowerShell eingeschränkt ($($ExecutionContext.SessionState.LanguageMode)). Bitte die IT fragen, ob das Programm laufen darf." -ForegroundColor Red
    exit 1
}
try { Add-Type -TypeDefinition ([IO.File]::ReadAllText("$hier\lesen.cs")) -ReferencedAssemblies System.Core }
catch { Write-Host "lesen.cs fehlt oder wird blockiert: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }

$MARKE = '(?i)addison|wolters|kluwer|\bzmis\b|tse[:_ .-]?nit|\b10it|cs[:_ ]?plus|schleupen|aconnect|akte_shared|fastobjects|\bpoet\b'
$MODUL = '(?i)^(abasic|afibu|akost|akanz|akanzlei|alohn)\.'
$DATENORDNER = '(?i)^(db\d*|daten.*|data|.*_daten|belege.*|mandant.*|archiv.*|backup.*|sicherung.*|te?mp|cache|logs?|post(aus|ein)gang|dokumente|scans?|export|import|updates?.*|downloads?|setups?|servicereleases?|rollback|vorlagen|formulare|node_modules|jre.*|jdk.*|\$recycle\.bin|system volume information)$'
$PROGRAMM = '(?i)\.(exe|dll|ocx|tlb|olb|ini|config|json|xml|xsd|wsdl|idl|h|chm|hlp|pdf|doc|docx|xls|xlsm|vbs|bas|cls|ps1|cmd|bat|reg|manifest)$'
$FREMD = '(?i)^(microsoft|system|mscor|devexpress|infragistics|telerik|newtonsoft|log4net|nlog|castle|autofac|mfc\d|msvc|vcruntime|ucrtbase|api-ms-|stdole|ssce|sql(ce|ite|srv)|icudt|qt\d|libcef|chrome|npgsql|itext|aspose|syncfusion|crystal|grapecity|leadtools)'
$FREMDFIRMA = '(?i)microsoft|developer express|devexpress|infragistics|telerik|progress software|apache|newtonsoft|syncfusion|aspose|sap |crystal|google|mozilla|oracle|postgres|intel|digia|qt company|grapecity|lead technologies'
$ANBINDUNG = '(?i)api|connect|client|service|interface|schnittst|import|export|portal|oneclick|direkt|contract|schema|sdk|abasic|afibu|alohn|akanz|akost|akte|beleg|dokument|scheduler|workflow|remote'
$GEHEIM = '(?i)pass|pwd|kennw|secret|geheim|token|apikey|api_key|key$|user|benutzer|login|uid|licen|lizenz|seriennr|serial|mandant|kunde|kanzlei|firma|company|owner|mail|tenant|clientid|thumbprint|cert|signature|hash|telefon|iban|ustid|steuernr|nummer'

# ---------- Ausgabe ----------
$stempel = Get-Date -Format 'yyyy-MM-dd HHmmss'
$raus = Join-Path $(if ($Ziel) { $Ziel } else { $hier }) "Ergebnis $stempel"
try { New-Item -ItemType Directory -Path $raus | Out-Null }
catch { $raus = Join-Path $env:TEMP "Ergebnis $stempel"; New-Item -ItemType Directory -Path $raus | Out-Null }
$script:puffer = @{}; $script:kurz = New-Object Collections.Generic.List[string]; $script:probleme = New-Object Collections.Generic.List[string]

$ersetzen = New-Object Collections.Generic.List[object]
foreach ($p in @(@($env:USERNAME, '<Benutzer>'), @($env:COMPUTERNAME, '<Rechner>'), @($env:USERDNSDOMAIN, '<Domaene>'), @($env:USERDOMAIN, '<Domaene>'))) {
    if ($p[0] -and $p[0].Length -ge 3) { $ersetzen.Add(@([regex]::new('(?i)(?<![A-Za-z0-9])' + [regex]::Escape($p[0]) + '(?![A-Za-z0-9])'), $p[1])) }
}
$ersetzen.Add(@([regex]::new('(?i)(?<=[\\/]Users[\\/]|Dokumente und Einstellungen\\)(?!Public|Default|All Users|<)[^\\/\r\n"]+'), '<Benutzer>'))
$ersetzen.Add(@([regex]::new('(?<![\\\w:])\\\\(?![.?<])[^\\\s"<>]+(?=\\)'), '\\<Server>'))
$ersetzen.Add(@([regex]::new('[\w.+-]+@[\w-]+\.[\w.-]+'), '<Mail>'))
$ersetzen.Add(@([regex]::new('S-1-5-21-[\d-]+'), '<SID>'))
function Saeubern([string]$t) { foreach ($e in $ersetzen) { $t = $e[0].Replace($t, [string]$e[1]) }; $t }
function Schreibe([string]$datei, $zeilen) {
    if (-not $script:puffer.ContainsKey($datei)) { $script:puffer[$datei] = New-Object Text.StringBuilder }
    foreach ($z in @($zeilen)) { [void]$script:puffer[$datei].AppendLine([string]$z) }
    if ($script:puffer[$datei].Length -gt 2MB) { Leeren }
}
function Leeren {
    foreach ($d in @($script:puffer.Keys)) {
        [IO.File]::AppendAllText("$raus\$d", (Saeubern $script:puffer[$d].ToString()), [Text.Encoding]::UTF8)
    }
    $script:puffer = @{}
}
function Kurzfassung([string]$t) { FortschrittWeg; $script:kurz.Add($t); Write-Host "   $t" }
function Problem([string]$t) { $script:probleme.Add($t) }

# Kennwörter in Befehlszeilen: /pwd:xyz, --token=xyz, Password xyz
function Befehlszeile([string]$t) { [regex]::Replace($t, '(?i)((?:pass\w*|pwd|kennwort|user\w*|benutzer|uid|login|token|secret|key)["'']?\s*[:= ]\s*)("[^"]*"|\S+)', '$1<geheim>') }

# Zeigt nur technische Werte. Alles andere wird durch seine Länge ersetzt.
function Wert([string]$name, $w) {
    $w = "$w".Trim()
    if (-not $w) { return '(leer)' }
    if ($w -match '^[a-z][a-z.+]*://') {
        $m = [regex]::Match($w, '^([a-z.+]+://)(?:[^/@]*@)?([^/?#]*)([^?#]*)')
        return $m.Groups[1].Value + $m.Groups[2].Value + $m.Groups[3].Value + $(if ($w -match '[?#]') { '?...' })
    }
    if ($name -match $GEHEIM) { return "<$($w.Length) Zeichen, nicht gezeigt>" }
    if ($w -match '^(true|false|yes|no|ja|nein|on|off|-?\d{1,5}|\d+(\.\d+){1,3})$' -and $w -notmatch '^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d+\.\d+') { return $w }
    if ($w -match '=.*;') {
        return 'Verbindung: ' + ((($w -split ';') | Where-Object { $_ -match '=' } | ForEach-Object {
            $k, $v = $_ -split '=', 2; if ($k.Trim() -match '(?i)^(provider|driver|integrated security|trusted_connection|encrypt|persist security info|providerName)$') { "$k=$v" } else { "$k=<...>" } }) -join ';')
    }
    if ($w -match '^([A-Za-z]:\\|\\\\|\.\.?\\)' -or $w -match '(?i)^[\w .-]+\.(exe|dll|ini|xml|config|ocx|tlb|xsd)$') { return $w }
    if ($w -match '^[A-Za-z_][\w+`]*(\.[A-Za-z_][\w+`]*)+(,.*)?$' -and $w -match "$MARKE|^System\.|^Microsoft\.") { return $w }
    if ($w -match '^(?i)(basicHttp|wsHttp|netTcp|netNamedPipe|webHttp|customBinding|mex)\w*$') { return $w }
    "<$($w.Length) Zeichen>"
}
function Schluesselname([string]$n) { [regex]::Replace($n, '\d{4,}', '<Zahl>') }

$sw = [Diagnostics.Stopwatch]::new()
# Eine Zeile, die sich selbst überschreibt, höchstens zweimal je Sekunde
$script:gezeigt = [Diagnostics.Stopwatch]::StartNew()
function Fortschritt([string]$t) {
    if ($script:gezeigt.ElapsedMilliseconds -lt 500) { return }
    $script:gezeigt.Restart(); $script:zeile = $true
    $t = "   $([int]$sw.Elapsed.TotalSeconds) s  $t"; if ($t.Length -gt 110) { $t = $t.Substring(0, 107) + '...' }
    Write-Host ("`r" + $t.PadRight(110)) -NoNewline -ForegroundColor DarkGray
}
function FortschrittWeg { if ($script:zeile) { Write-Host ("`r" + ' ' * 110 + "`r") -NoNewline; $script:zeile = $false } }
# Wartet auf Hintergrundarbeit, aber nie länger als die Zeitgrenze
function Warte($arbeit, [double]$minuten, [scriptblock]$text) {
    $uhr = [Diagnostics.Stopwatch]::StartNew()
    while (-not $arbeit.Fertig) {
        if ($uhr.Elapsed.TotalMinutes -gt $minuten) {
            $arbeit.Stopp(); FortschrittWeg
            Problem "Abgebrochen nach $minuten Minuten, Ergebnis unvollständig. Zuletzt: $(($arbeit.Gerade | Select-Object -First 3) -join ' ; ')"
            Write-Host "   Zeitgrenze erreicht, es geht mit dem bisherigen Stand weiter." -ForegroundColor Yellow; break
        }
        Fortschritt (& $text); Start-Sleep -Milliseconds 100
    }
    FortschrittWeg
    foreach ($p in @($arbeit.Probleme.ToArray()) | Select-Object -First 100) { Problem $p }
}
function ZeitUm { $sw.Elapsed.TotalMinutes -gt $Minuten }
$script:nr = 0
function Abschnitt([string]$titel, [scriptblock]$tun) {
    $script:nr++; $sw.Restart()
    Write-Host ("[{0,2}/13] {1}" -f $script:nr, $titel) -ForegroundColor Cyan
    try { & $tun } catch { Problem "$titel : $($_.Exception.Message) (Zeile $($_.InvocationInfo.ScriptLineNumber))"; Write-Host "   ging nicht: $($_.Exception.Message)" -ForegroundColor Yellow }
    FortschrittWeg
    if (ZeitUm) { Problem "$titel : Zeitgrenze von $Minuten Minuten erreicht, Ergebnis unvollständig" }
    Leeren
}

# ---------- Gesperrte Laufwerke ----------
$OhneLaufwerk = @($OhneLaufwerk | ForEach-Object { $_.Substring(0, 1).ToUpper() })
# Auch der Netzwerkname hinter dem gesperrten Laufwerk ist tabu. Die Registry verrät ihn, ohne das Laufwerk zu berühren.
$gesperrtUnc = @(foreach ($l in $OhneLaufwerk) { try { (Get-ItemProperty "HKCU:\Network\$l").RemotePath } catch {} }) | Where-Object { $_ }
function Erlaubt([string]$pfad) {
    if ($pfad -match '^([A-Za-z]):' -and $OhneLaufwerk -contains $Matches[1].ToUpper()) { return $false }
    foreach ($u in $gesperrtUnc) { if ($pfad.StartsWith($u, 'OrdinalIgnoreCase')) { return $false } }
    $true
}
function Gibt([string]$pfad) { if (-not (Erlaubt $pfad)) { return $false }; try { [IO.File]::Exists($pfad) -or [IO.Directory]::Exists($pfad) } catch { $false } }

# ---------- Registry ----------
function Wurzeln {
    foreach ($h in 'LocalMachine', 'CurrentUser') { foreach ($v in 'Registry64', 'Registry32') {
        [pscustomobject]@{ Name = "$(if ($h -eq 'LocalMachine') {'HKLM'} else {'HKCU'})-$($v.Substring(8))"; Key = [Microsoft.Win32.RegistryKey]::OpenBaseKey($h, $v) } } }
}
function Lies($key, [string]$unter, [string]$wert = '') { try { $k = $key.OpenSubKey($unter); if ($k) { try { "$($k.GetValue($wert))" } finally { $k.Close() } } } catch {} }
function Unter($key, [string]$unter) { try { $k = $key.OpenSubKey($unter); if ($k) { try { $k.GetSubKeyNames() } finally { $k.Close() } } } catch {} }
function Dateipfad([string]$befehl) {
    if (-not $befehl) { return '' }
    $b = [Environment]::ExpandEnvironmentVariables($befehl.Trim()) -replace '^file:///', '' -replace '/', '\'
    if ($b -match '^"([^"]+)"') { return $Matches[1] }
    if ($b -match '(?i)^(.+?\.(exe|dll|ocx|tlb|olb))') { return $Matches[1] }
    $b
}
$script:funde = New-Object Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
function Merke([string]$pfad) { if ($pfad -match '^([A-Za-z]:\\|\\\\)') { [void]$script:funde.Add($pfad) } }

Write-Host "`nADDISON-Schnittstellen erkunden. Es wird nur gelesen.`n"

Abschnitt 'Rechner und Voraussetzungen' {
    $os = Get-CimInstance Win32_OperatingSystem
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators')
    $z = @("Windows: $($os.Caption) $($os.Version) $($os.OSArchitecture)", "PowerShell: $($PSVersionTable.PSVersion), Prozess $(8*[IntPtr]::Size)-Bit, Administrator: $admin",
        "Terminalserver-Sitzung: $($env:SESSIONNAME -like 'RDP*')", "32-Bit-PowerShell vorhanden: $(Test-Path "$env:windir\SysWOW64\WindowsPowerShell\v1.0\powershell.exe")")
    $r = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64')
    $z += ".NET Framework 4 Release: $(Lies $r 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' 'Release')"
    $z += "Office: $(Lies $r 'SOFTWARE\Microsoft\Office\ClickToRun\Configuration' 'Platform') $(Lies $r 'SOFTWARE\Microsoft\Office\ClickToRun\Configuration' 'VersionToReport')"
    foreach ($w in Wurzeln) {
        foreach ($v in Unter $w.Key 'SOFTWARE\Python\PythonCore') { $z += "Python: $v ($($w.Name))" }
    }
    $z += "Gesperrte Laufwerke: $($OhneLaufwerk -join ', ')"
    Schreibe '01_Rechner.txt' $z
}

Abschnitt 'Installierte Programme, Dienste, Verknüpfungen' {
    if ($OhneRegistry) { return }
    $anzahl = 0
    foreach ($w in Wurzeln) { foreach ($k in Unter $w.Key 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall') {
        $u = "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$k"
        $name = Lies $w.Key $u 'DisplayName'; $firma = Lies $w.Key $u 'Publisher'; $ort = Lies $w.Key $u 'InstallLocation'; $icon = Lies $w.Key $u 'DisplayIcon'
        if ("$name|$firma|$ort" -match $MARKE) {
            $anzahl++; Schreibe '02_Programme_Dienste.txt' "PROGRAMM [$($w.Name)] $name | $(Lies $w.Key $u 'DisplayVersion') | $firma | $ort"
            if ($ort) { Merke $ort.Trim('"') }; if ($icon) { Merke (Dateipfad $icon) }
        }
    } }
    $script:dienste = @(Get-CimInstance Win32_Service | Where-Object { "$($_.Name)|$($_.DisplayName)|$($_.PathName)" -match $MARKE })
    foreach ($d in $script:dienste) {
        $konto = if ($d.StartName -match '^(LocalSystem|NT )') { $d.StartName } else { '<eigenes Konto>' }
        Schreibe '02_Programme_Dienste.txt' "DIENST $($d.Name) | $($d.DisplayName) | $($d.State) | $($d.StartMode) | $konto | $(Befehlszeile $d.PathName)"
        Merke (Dateipfad $d.PathName)
    }
    foreach ($p in Get-CimInstance Win32_Process) {
        if ("$($p.Name)|$($p.ExecutablePath)" -match $MARKE) {
            Schreibe '02_Programme_Dienste.txt' "PROZESS $($p.Name) | $($p.ExecutablePath) | $(Befehlszeile $p.CommandLine)"; if ($p.ExecutablePath) { Merke $p.ExecutablePath }
        }
    }
    try { foreach ($t in Get-ScheduledTask) { foreach ($a in $t.Actions) { if ("$($t.TaskName)|$($t.TaskPath)|$($a.Execute)" -match $MARKE) {
        Schreibe '02_Programme_Dienste.txt' "AUFGABE $($t.TaskPath)$($t.TaskName) | $($a.Execute) $(Befehlszeile $a.Arguments)"; Merke (Dateipfad $a.Execute) } } } } catch { Problem "Aufgabenplanung: $($_.Exception.Message)" }
    # Verknüpfungen verraten Startbefehle samt Schaltern
    $shell = New-Object -ComObject WScript.Shell
    foreach ($o in 'CommonStartMenu', 'StartMenu', 'CommonDesktopDirectory', 'Desktop') {
        $o = [Environment]::GetFolderPath($o); if (-not $o -or -not (Gibt $o)) { continue }
        foreach ($l in Get-ChildItem -LiteralPath $o -Recurse -Filter *.lnk -ErrorAction SilentlyContinue) {
            try { $s = $shell.CreateShortcut($l.FullName) } catch { continue }
            if ($s.TargetPath -match $MARKE -or ($l.FullName -match $MARKE -and $s.TargetPath -match '(?i)\.exe$')) {
                Schreibe '02_Programme_Dienste.txt' "VERKNUEPFUNG $($l.BaseName) | $($s.TargetPath) $(Befehlszeile $s.Arguments) | in $($s.WorkingDirectory)"; Merke $s.TargetPath
            }
        }
    }
    foreach ($w in Wurzeln) { foreach ($k in Unter $w.Key 'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths') {
        $p = Lies $w.Key "SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\$k"; if ("$k|$p" -match $MARKE) { Schreibe '02_Programme_Dienste.txt' "APPPATH $k | $p"; Merke (Dateipfad $p) } } }
    Kurzfassung "$anzahl Programme und $($script:dienste.Count) Dienste gefunden"
}

$script:bibliotheken = @{}; $script:klassen = New-Object Collections.Generic.List[object]
function Klassen([scriptblock]$passt) {
    foreach ($w in Wurzeln) {
        $c = $w.Key.OpenSubKey('SOFTWARE\Classes\CLSID'); if (-not $c) { continue }
        foreach ($id in $c.GetSubKeyNames()) {
            $progid = Lies $c "$id\ProgID"; $art = 'InprocServer32'; $server = Lies $c "$id\InprocServer32"
            if ($server -match '(?i)mscoree\.dll') { $code = Lies $c "$id\InprocServer32" 'CodeBase'; $server = if ($code) { $code } else { "mscoree: $(Lies $c "$id\InprocServer32" 'Class')" } }
            if (-not $server) { $art = 'LocalServer32'; $server = Lies $c "$id\LocalServer32" }
            if (-not $server -and -not $progid) { continue }
            if (& $passt $progid $server) {
                [pscustomobject]@{ Sicht = $w.Name; Id = $id; Name = Lies $c $id; ProgId = $progid; Allgemein = Lies $c "$id\VersionIndependentProgID"; Art = $art; Server = $server
                    TypeLib = Lies $c "$id\TypeLib"; Threading = Lies $c "$id\InprocServer32" 'ThreadingModel'; AppId = Lies $c $id 'AppID' }
            }
        }
        $c.Close()
    }
}
Abschnitt 'COM-Schnittstellen in der Registry' {
    if ($OhneRegistry) { return }
    foreach ($k in Klassen { param($p, $s) $p -match "$MODUL" -or "$p|$s" -match $MARKE }) { $script:klassen.Add($k); Merke (Dateipfad $k.Server) }
    foreach ($w in Wurzeln) {
        $t = $w.Key.OpenSubKey('SOFTWARE\Classes\TypeLib'); if (-not $t) { continue }
        foreach ($id in $t.GetSubKeyNames()) { foreach ($v in Unter $t $id) {
            $name = Lies $t "$id\$v"
            foreach ($l in (Unter $t "$id\$v" | Where-Object { $_ -match '^[0-9a-fA-F]+$' })) { foreach ($b in 'win32', 'win64') {
                $p = Lies $t "$id\$v\$l\$b"
                if ($p -and "$name|$p" -match $MARKE) {
                    Schreibe '03_COM_Klassen.txt' "TYPBIBLIOTHEK [$($w.Name)] $name | $id $v $b | $p"
                    $f = [Environment]::ExpandEnvironmentVariables($p.Trim('"')); $script:bibliotheken[$f] = $name; Merke ($f -replace '\\\d+$', '')
                } } }
        } }
        $t.Close()
    }
}

Abschnitt 'Weitere Registry-Einträge (Protokolle, Office, ODBC, Einstellungen)' {
    if ($OhneRegistry) { return }
    $d = '04_Registry.txt'
    function Baum($key, [string]$pfad, [int]$tiefe) {
        if ($tiefe -gt 7 -or $script:regzeilen -gt 6000) { return }
        try { $k = $key.OpenSubKey($pfad) } catch { return }; if (-not $k) { return }
        Schreibe $d "$('  ' * $tiefe)[$(Schluesselname $pfad)]"
        foreach ($n in $k.GetValueNames()) {
            $script:regzeilen++; $v = $k.GetValue($n); $anz = if ($v -is [byte[]]) { "<$($v.Length) Bytes>" } elseif ($v -is [array]) { "<Liste mit $($v.Count)>" } else { Wert $n $v }
            Schreibe $d "$('  ' * $tiefe)  $(Schluesselname $n) = $anz"
            if ($v -is [string] -and $v -match '^([A-Za-z]:\\|\\\\)' -and $v -match $MARKE) { Merke $v }
        }
        foreach ($u in $k.GetSubKeyNames()) { Baum $key "$pfad\$u" ($tiefe + 1) }
        $k.Close()
    }
    $script:regzeilen = 0
    foreach ($w in Wurzeln) {
        Schreibe $d "=== $($w.Name): eigene Schlüssel ==="
        foreach ($k in (Unter $w.Key 'SOFTWARE' | Where-Object { $_ -match "$MARKE|^SBS" })) { Baum $w.Key "SOFTWARE\$k" 0 }
        Schreibe $d "=== $($w.Name): Protokolle, Office-Add-ins, ODBC, SQL ==="
        $c = $w.Key.OpenSubKey('SOFTWARE\Classes')
        if ($c) { foreach ($n in $c.GetSubKeyNames()) {
            if ($n -match '^(CLSID|Interface|TypeLib|Wow6432Node|\*)$') { continue }
            $b = Lies $c "$n\shell\open\command"
            if ("$n|$b" -match $MARKE -and ($b -or $n -match '^\.')) { $k = $c.OpenSubKey($n); $url = $k.GetValueNames() -contains 'URL Protocol'; $k.Close(); Schreibe $d "$(if ($url) {'URL-PROTOKOLL'} else {'DATEITYP'}) $n | $(Befehlszeile $b)"; Merke (Dateipfad $b) }
        } ; $c.Close() }
        foreach ($app in 'Excel', 'Word', 'Outlook', 'Access', 'PowerPoint') { foreach ($a in Unter $w.Key "SOFTWARE\Microsoft\Office\$app\Addins") {
            $n = Lies $w.Key "SOFTWARE\Microsoft\Office\$app\Addins\$a" 'FriendlyName'; $m = Lies $w.Key "SOFTWARE\Microsoft\Office\$app\Addins\$a" 'Manifest'
            if ("$a|$n|$m" -match $MARKE) { Schreibe $d "OFFICE-ADDIN $app | $a | $n | $m" } } }
        foreach ($q in Unter $w.Key 'SOFTWARE\ODBC\ODBC.INI') { $t = Lies $w.Key "SOFTWARE\ODBC\ODBC.INI\$q" 'Driver'; if ("$q|$t" -match $MARKE) { Schreibe $d "ODBC-QUELLE $q | $t" } }
        foreach ($q in Unter $w.Key 'SOFTWARE\ODBC\ODBCINST.INI') { if ($q -match "$MARKE|SQL|Btrieve|Pervasive") { Schreibe $d "ODBC-TREIBER $q" } }
        $k = $w.Key.OpenSubKey('SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL'); if ($k) { foreach ($i in $k.GetValueNames()) { Schreibe $d "SQL-INSTANZ $i = $($k.GetValue($i))" }; $k.Close() }
    }
    try { foreach ($p in Get-CimInstance Win32_Printer) { if ("$($p.Name)|$($p.DriverName)|$($p.PortName)" -match $MARKE) { Schreibe $d "DRUCKER $($p.Name) | $($p.DriverName) | $($p.PortName)" } } } catch {}
}

$script:dateien = New-Object Collections.Generic.List[object]; $script:wurzelordner = @()
Abschnitt 'Programmordner bestimmen' {
    if (-not $OhneRegistry) {
        foreach ($b in $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:CommonProgramFiles, ${env:CommonProgramFiles(x86)}, $env:ProgramData, $env:LOCALAPPDATA, "$env:LOCALAPPDATA\Programs") {
            if ($b -and (Gibt $b)) { try { foreach ($o in [IO.Directory]::GetDirectories($b)) { if ((Split-Path $o -Leaf) -match "$MARKE|^SBS") { Merke $o } } } catch {} } }
        foreach ($l in [char[]](67..90)) { if ($OhneLaufwerk -contains "$l") { continue }
            foreach ($n in 'ADDISON', 'zmis', 'ADDISON Connect', '10IT', 'tsenit', 'csplus', 'Wolters Kluwer', 'Schleupen') { if (Gibt "${l}:\$n") { Merke "${l}:\$n" } } }
    }
    function Wurzel([string]$p) {
        if (-not (Erlaubt $p)) { Problem "Ausgelassen, weil auf gesperrtem Laufwerk: $p"; return }
        if ($p -match '\.\w{2,4}$' -and -not [IO.Directory]::Exists($p)) { $p = Split-Path $p -Parent }
        if (-not $p -or -not (Gibt $p)) { return }
        # Der oberste Ordner, dessen Name nach ADDISON klingt
        $best = ''; $q = $p.TrimEnd('\')
        while ($q) { if ((Split-Path $q -Leaf) -match $MARKE) { $best = $q }; $q = Split-Path $q -Parent }
        if ($best) { return $best }
        if ($p.StartsWith($env:windir, 'OrdinalIgnoreCase') -or $p -match '(?i)^[A-Z]:\\?$|^[A-Z]:\\(Program Files( \(x86\))?|ProgramData|Users)\\?$') { return }
        $p.TrimEnd('\')
    }
    $alle = @(foreach ($f in $script:funde) { Wurzel $f }) + @($Ordner | Where-Object { $_ } | ForEach-Object { if (Gibt $_) { $_.TrimEnd('\') } else { Problem "Ordner nicht erreichbar oder gesperrt: $_" } })
    $alle = @($alle | Where-Object { $_ } | Sort-Object Length, { $_ } -Unique)
    if (-not $alle -and -not $Ordner -and [Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        Write-Host "   Keinen ADDISON-Programmordner gefunden." -ForegroundColor Yellow
        $a = (Read-Host '   Ordner von Hand eingeben (oder leer lassen)').Trim().Trim('"')
        if ($a -and (Gibt $a)) { $alle = @($a.TrimEnd('\')) }
    }
    $behalten = New-Object Collections.Generic.List[string]
    foreach ($o in $alle) { if (-not ($behalten | Where-Object { "$o\".StartsWith("$_\", 'OrdinalIgnoreCase') })) { $behalten.Add($o) } }
    $script:wurzelordner = $behalten.ToArray()
    foreach ($o in $script:wurzelordner) { Kurzfassung "Programmordner: $o" }
    if (-not $script:wurzelordner) { Kurzfassung 'KEIN Programmordner gefunden. Entweder läuft ADDISON hier nur im Browser oder auf einem Terminalserver.' }
}

Abschnitt 'Dateien auflisten' {
    if (-not $script:wurzelordner) { return }
    $l = New-Object AddisonLesen.Auflister
    $l.Start([string[]]$script:wurzelordner, $DATENORDNER, $PROGRAMM, 8, 20000, 8)
    Warte $l.Lauf $Minuten { "$($l.Anzahl) Dateien in $($l.Lauf.Erledigt) Ordnern: $($l.Lauf.Gerade | Select-Object -First 1)" }
    $script:dateien = @($l.Dateien.ToArray() | Sort-Object Pfad -Unique); $weg = $l.Uebersprungen
    # Hersteller und Version nur dort nachschlagen, wo der Name nichts verrät, und Kopien derselben Datei nur einmal
    $gruppen = @($script:dateien | Where-Object { $_.Endung -in '.exe', '.dll', '.ocx' -and $_.Name -notmatch $FREMD } | Group-Object { "$($_.Name)|$($_.Groesse)".ToLower() })
    $erste = [AddisonLesen.Datei[]]@($gruppen | ForEach-Object { $_.Group[0] } | Sort-Object @{ e = { $_.Name -notmatch $ANBINDUNG } }, Name)
    if ($erste) {
        $v = [AddisonLesen.Parallel2]::Versionen($erste, 8)
        Warte $v $Minuten { "Versionen: $($v.Erledigt) von $($erste.Count)" }
        foreach ($g in $gruppen) { $g0 = $g.Group[0]; $g0.Eigen = $g0.Firma -match $MARKE -or $g0.Firma -notmatch $FREMDFIRMA; foreach ($f in $g.Group | Select-Object -Skip 1) { $f.Version = $g0.Version; $f.Firma = $g0.Firma; $f.Was = $g0.Was } }
    }
    # Dokumente und Tabellen können nach Mandanten heißen: nur Anleitungen und Beispiele nennen
    $frei = '(?i)aconnect|testimport|schnittstelle|\bapi\b|swagger|openapi|beispiel|sample|handbuch|anleitung|readme|boext|kostbuch|^(app)?settings|config'
    foreach ($f in $script:dateien) {
        if ($f.Endung -in '.pdf', '.doc', '.docx', '.xls', '.xlsm', '.xml', '.json' -and $f.Name -notmatch $frei) { $versteckt++; continue }
        Schreibe '05_Dateien.txt' "$($f.Pfad) | $($f.Groesse) | $($f.Version) | $($f.Firma) | $($f.Was)"
    }
    Schreibe '05_Dateien.txt' "`n$weg Datenordner übersprungen, $([int]$versteckt) Dokumente nur gezählt."
    Kurzfassung "$($script:dateien.Count) Programmdateien, davon $(@($script:dateien | Where-Object { $_.Eigen }).Count) verschiedene von ADDISON"
}

$binaer = { $script:dateien | Where-Object { $_.Eigen } | Sort-Object @{ e = { $_.Name -notmatch $ANBINDUNG } }, Name }

Abschnitt 'COM-Befehle aus den Typbibliotheken' {
    if (-not $OhneRegistry -and $script:wurzelordner) {
        # Zweiter Durchgang: Klassen, deren Datei in einem gefundenen Ordner liegt
        $da = New-Object Collections.Generic.HashSet[string]; foreach ($k in $script:klassen) { [void]$da.Add("$($k.Sicht)$($k.Id)") }
        $w = $script:wurzelordner
        foreach ($k in Klassen { param($p, $s) $q = Dateipfad $s; foreach ($o in $w) { if ($q.StartsWith("$o\", 'OrdinalIgnoreCase')) { return $true } }; $false }) { if ($da.Add("$($k.Sicht)$($k.Id)")) { $script:klassen.Add($k) } }
    }
    foreach ($k in $script:klassen | Sort-Object ProgId, Sicht) { Schreibe '03_COM_Klassen.txt' "KLASSE [$($k.Sicht)] $($k.ProgId) | $($k.Allgemein) | $($k.Name) | $($k.Id) | $($k.Art) $(Befehlszeile $k.Server) | $($k.Threading) | TypeLib $($k.TypeLib) | AppID $($k.AppId)" }
    $boman = @($script:klassen | Where-Object { "$($_.ProgId)|$($_.Allgemein)" -match '(?i)AddBOManager' } | ForEach-Object { $_.Sicht } | Sort-Object -Unique)
    Kurzfassung "$($script:klassen.Count) COM-Klassen registriert; Einstieg AddBOManager: $(if ($boman) { $boman -join ', ' } else { 'NICHT registriert' })"

    $pfade = New-Object Collections.Generic.List[string]; foreach ($p in $script:bibliotheken.Keys) { $pfade.Add($p) }
    foreach ($f in $script:dateien) { if ($f.Endung -in '.tlb', '.olb') { $pfade.Add($f.Pfad) } }; foreach ($f in & $binaer) { $pfade.Add($f.Pfad) }
    $fertig = New-Object Collections.Generic.HashSet[string]; $n = 0; $i = 0; $befehle = 0
    foreach ($p in $pfade) {
        if (ZeitUm) { break }
        if (-not (Erlaubt $p)) { continue }
        $i++; Fortschritt "$i von $($pfade.Count): $(Split-Path $p -Leaf)"
        try { $z = [AddisonLesen.Typbibliothek]::Lesen($p) } catch { Problem "Typbibliothek $p : $($_.Exception.Message)"; continue }
        if (-not $z -or -not $fertig.Add("$($z[0])|$($z.Count)")) { continue }
        $n++; $anz = @($z | Where-Object { $_ -match '^  #' }).Count; $befehle += $anz
        Schreibe '06_COM_Befehle.txt' (@("`r`n######## $p") + $z)
        Schreibe '03_COM_Klassen.txt' "GELESEN $($z[0]) | $anz Befehle | $p"
    }
    Kurzfassung "$n Typbibliotheken mit $befehle Befehlen gelesen"
}

Abschnitt 'DLL-Funktionen (Exporte)' {
    $script:net = New-Object Collections.Generic.List[object]; $n = 0
    foreach ($f in & $binaer) {
        if (ZeitUm) { break }
        Fortschritt $f.Name
        try { $pe = [AddisonLesen.PE]::Lesen($f.Pfad) } catch { Problem "Exporte $($f.Pfad): $($_.Exception.Message)"; continue }
        if (-not $pe) { continue }
        if ($pe.DotNet) { $script:net.Add($f) }
        if ($pe.Exporte.Count -or $pe.Verziert) {
            $n++; Schreibe '07_DLL_Funktionen.txt' "`r`n$($f.Pfad) | $($pe.Bauart) | $($pe.Exporte.Count) lesbare, $($pe.Verziert) C++-interne"
            if ($pe.Exporte.Count) { Schreibe '07_DLL_Funktionen.txt' ('  ' + (($pe.Exporte | Select-Object -First 1500) -join "`r`n  ")) }
        } else { Schreibe '07_DLL_Funktionen.txt' "`r`n$($f.Pfad) | $($pe.Bauart)$(if ($pe.DotNet) {' | .NET'})" }
    }
    Kurzfassung "$n DLLs mit Exporten, $($script:net.Count) .NET-Dateien"
}

Abschnitt '.NET-Schnittstellen' {
    foreach ($f in $script:net) {
        if (ZeitUm) { break }
        Fortschritt $f.Name
        $voll = $f.Name -match $ANBINDUNG
        $d = if ($voll) { '08_NET_Befehle.txt' } else { '08_NET_nur_Typnamen.txt' }
        try { Schreibe $d (@("`r`n######## $($f.Pfad) ($($f.Version))") + [AddisonLesen.DotNet]::Lesen($f.Pfad, $voll)) }
        catch { $g = $_.Exception; while ($g.InnerException) { $g = $g.InnerException }; Schreibe $d "`r`n######## $($f.Pfad)`r`n  (nicht lesbar: $($g.GetType().Name))" }
    }
}

Abschnitt 'Server-Adressen, API-Pfade und Startschalter in den Programmen' {
    $urls = @{}
    $liste = [AddisonLesen.Datei[]]@(& $binaer | Where-Object { $_.Groesse -le 100MB }); if (-not $liste) { return }
    $texte = New-Object 'Collections.Concurrent.ConcurrentDictionary[string,Collections.Generic.List[string]]'
    $a = [AddisonLesen.Parallel2]::Texte($liste, 4, $texte)
    Warte $a $Minuten { "$($a.Erledigt) von $($liste.Count): $("$($a.Gerade | Select-Object -First 1)" -replace '^.*\\')" }
    foreach ($f in $liste) {
        $t = $null; if (-not $texte.TryGetValue($f.Pfad, [ref]$t)) { continue }
        $t = @($t | Where-Object { $_ -notmatch '(?i)://(www\.)?(w3\.org|schemas\.|[\w.]*(digicert|verisign|symantec|symcb|symcd|thawte|globalsign|sectigo|comodoca|usertrust|entrust|openxmlformats|xmlsoap)\.|purl\.org|go\.microsoft|ns\.adobe|docs\.oasis)' })
        $schalter = @($t | Where-Object { $_ -like 'SCHALTER *' } | Select-Object -First 80); $rest = @($t | Where-Object { $_ -notlike 'SCHALTER *' } | Select-Object -First 1500)
        foreach ($u in $rest) { if (-not $urls[$u]) { $urls[$u] = New-Object Collections.Generic.List[string] }; $urls[$u].Add($f.Name) }
        if ($schalter) { Schreibe '09_Startschalter.txt' "$($f.Name): $(($schalter -replace '^SCHALTER ') -join '  ')" }
    }
    foreach ($u in $urls.Keys | Sort-Object) { Schreibe '09_Adressen_und_Pfade.txt' "$u  <- $(($urls[$u] | Select-Object -First 5) -join ', ')$(if ($urls[$u].Count -gt 5) { " und $($urls[$u].Count - 5) weitere" })" }
    Kurzfassung "$($urls.Count) Adressen, API-Pfade und ProgIDs in den Programmen"
}

Abschnitt 'Einstellungsdateien (nur Aufbau)' {
    $d = '10_Einstellungen.txt'
    function Xml($k, [string]$pfad, [int]$tiefe) {
        if ($tiefe -gt 14 -or $script:cz -gt 60000 -or $k.LocalName -in 'assemblyBinding', 'runtime') { return }
        $script:cz++; $sinn = $k.GetAttribute('key') + $k.GetAttribute('name')
        $a = foreach ($x in $k.Attributes) {
            if ($x.LocalName -in 'xmlns', 'publicKeyToken') { continue }
            $v = if ($x.LocalName -in 'key', 'name', 'contract', 'binding', 'type', 'bindingConfiguration', 'behaviorConfiguration', 'mode', 'clientCredentialType', 'providerName', 'transferMode') { Schluesselname $x.Value }
                 else { Wert $(if ($x.LocalName -eq 'value') { $sinn } else { $x.LocalName }) $x.Value }
            "$($x.LocalName)=$v" }
        $kinder = @($k.ChildNodes | Where-Object { $_.NodeType -eq 'Element' })
        $t = if (-not $kinder -and $k.InnerText) { ' = ' + (Wert "$($k.ParentNode.GetAttribute('name'))$sinn$($k.LocalName)" $k.InnerText) }
        if ($a -or $t) { Schreibe $d "  $pfad/$($k.LocalName) $($a -join ' ')$t" }
        foreach ($c in $kinder) { Xml $c "$pfad/$($k.LocalName)" ($tiefe + 1) }
    }
    function Json($o, [string]$pfad, [int]$tiefe) {
        if ($tiefe -gt 10) { return }
        if ($o -is [Management.Automation.PSCustomObject]) { foreach ($p in $o.PSObject.Properties) { Json $p.Value "$pfad/$(Schluesselname $p.Name)" ($tiefe + 1) } }
        elseif ($o -is [array]) { foreach ($p in $o | Select-Object -First 20) { Json $p "$pfad[]" ($tiefe + 1) } }
        else { Schreibe $d "  $pfad = $(Wert $pfad $o)" }
    }
    $n = 0; $script:cz = 0
    foreach ($f in $script:dateien | Where-Object { $_.Endung -in '.ini', '.config' -or $_.Name -match '(?i)^(app)?settings.*\.json$|config.*\.(json|xml)$' }) {
        if ((ZeitUm) -or $n -ge 800) { break }
        if ($f.Groesse -gt 1MB) { continue }
        $n++; Schreibe $d "`r`n######## $($f.Pfad)"
        try {
            if ($f.Endung -eq '.ini') {
                foreach ($z in [IO.File]::ReadAllLines($f.Pfad, [Text.Encoding]::Default) | Select-Object -First 2000) {
                    $z = $z.Trim(); if ($z -match '^\[(.+)\]$') { Schreibe $d "  [$(Schluesselname $Matches[1])]" }
                    elseif ($z -match '^([^;#=][^=]{0,80}?)\s*=(.*)$') { $k = $Matches[1]; Schreibe $d "  $(Schluesselname $k) = $(Wert $k $Matches[2])" }
                }
            }
            elseif ($f.Endung -eq '.json') { Json ([IO.File]::ReadAllText($f.Pfad) | ConvertFrom-Json) '' 0 }
            else { $x = New-Object Xml.XmlDocument; $x.XmlResolver = $null; $x.Load($f.Pfad); Xml $x.DocumentElement '' 0 }
        } catch { Schreibe $d "  (nicht lesbar: $($_.Exception.GetType().Name))" }
    }
    Kurzfassung "$n Einstellungsdateien ausgewertet"
}

Abschnitt 'Schnittstellen-Definitionen kopieren' {
    # Nur Definitionen der Software, keine Daten: Header, IDL, XSD, WSDL
    $n = 0; $groesse = 0
    foreach ($f in $script:dateien | Where-Object { $_.Endung -in '.h', '.idl', '.xsd', '.wsdl' }) {
        if ($f.Groesse -gt 2MB -or $groesse + $f.Groesse -gt 25MB) { continue }
        if (-not $n) { New-Item -ItemType Directory "$raus\11_Definitionen" | Out-Null }
        $n++; $groesse += $f.Groesse
        $t = Saeubern ([IO.File]::ReadAllText($f.Pfad))
        [IO.File]::WriteAllText(("$raus\11_Definitionen\{0:0000}_{1}" -f $n, $f.Name), $t, [Text.Encoding]::UTF8)
        Schreibe '11_Definitionen_Herkunft.txt' ('{0:0000}  {1}' -f $n, $f.Pfad)
    }
    Kurzfassung "$n Definitionsdateien (Header, XSD, WSDL) kopiert"
}

Abschnitt 'Netzwerk: Ports und Web-Dienste auf diesem Rechner' {
    if ($OhneRegistry) { return }
    $d = '12_Netzwerk.txt'
    $bekannt = 6001, 8080, 8090, 8100, 8110, 5100   # laut Installationsanleitung des Herstellers
    $eigene = @{}; foreach ($s in $script:dienste) { if ($s.ProcessId) { $eigene[[int]$s.ProcessId] = $s.Name } }
    foreach ($p in Get-CimInstance Win32_Process) { if ("$($p.Name)|$($p.ExecutablePath)" -match $MARKE) { $eigene[[int]$p.ProcessId] = $p.Name } }
    $offen = @()
    foreach ($c in Get-NetTCPConnection) {
        $wem = $eigene[[int]$c.OwningProcess]
        if ($c.State -eq 'Listen' -and ($wem -or $c.LocalPort -in $bekannt)) {
            Schreibe $d "LAUSCHT $($c.LocalPort) | $(if ($c.LocalAddress -in '127.0.0.1','::1') {'nur lokal'} else {'auch Netzwerk'}) | $(if ($wem) { $wem } else { "fremd oder unbekannt: $((Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue).Name)" })"
            if ($wem) { $offen += $c.LocalPort }
        }
        elseif ($wem -and $c.State -eq 'Established') {
            $wo = if ($c.RemoteAddress -match '^(127\.|::1)') { 'dieser Rechner' } elseif ($c.RemoteAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|f[cd]|fe80)') { 'Server im Haus' } else { 'Internet' }
            Schreibe $d "VERBUNDEN $wem -> $wo Port $($c.RemotePort)"
        }
    }
    try { foreach ($r in Get-NetFirewallRule | Where-Object { "$($_.DisplayName)|$($_.Group)" -match $MARKE }) { $p = $r | Get-NetFirewallPortFilter; Schreibe $d "FIREWALL $($r.DisplayName) | $($r.Direction) | $($p.Protocol) $($p.LocalPort -join ',')" } } catch { Problem "Firewall: $($_.Exception.Message)" }
    foreach ($z in (netsh http show urlacl)) { if ($z -match '(https?://\S+)' -and $Matches[1] -match "$MARKE|:(6001|8080|8090|8100|8110|5100)/") { Schreibe $d "URL-FREIGABE $($Matches[1])" } }
    # Lauschende ADDISON-Dienste auf diesem Rechner nach ihrer Beschreibung fragen: nur GET, nur 127.0.0.1, ohne Anmeldung
    foreach ($port in $offen | Sort-Object -Unique) {
        foreach ($pfad in '/', '/swagger/index.html', '/swagger/v1/swagger.json', '/swagger/docs/v1', '/openapi.json', '/v3/api-docs', '/v2/api-docs', '/api', '/odata/$metadata', '/?wsdl', '/mex', '/help') {
            try {
                $q = [Net.WebRequest]::Create("http://127.0.0.1:$port$pfad"); $q.Timeout = 3000; $q.ReadWriteTimeout = 3000; $q.AllowAutoRedirect = $false; $q.Proxy = $null
                try { $a = $q.GetResponse() } catch [Net.WebException] { $a = $_.Exception.Response; if (-not $a) { Schreibe $d "HTTP $port$pfad -> $($_.Exception.Status)"; if ($pfad -eq '/') { break }; continue } }
                $l = New-Object IO.StreamReader $a.GetResponseStream(); $t = $l.ReadToEnd(); $l.Close()
                Schreibe $d "HTTP $port$pfad -> $([int]$a.StatusCode) | $($a.ContentType) | Server: $($a.Headers['Server']) | Anmeldung: $(($a.Headers['WWW-Authenticate'] -split ' ')[0]) | $($t.Length) Zeichen"
                if ([int]$a.StatusCode -eq 200 -and $pfad -ne '/' -and $t -match '"(swagger|openapi)"\s*:|<(\w+:)?(definitions|Edmx)\b') { Schreibe ("12_API_{0}{1}.txt" -f $port, ($pfad -replace '[^\w]+', '_')) $t; Kurzfassung "API-Beschreibung gefunden: Port $port$pfad" }
                $a.Close()
            } catch { Schreibe $d "HTTP $port$pfad -> $($_.Exception.Message)" }
        }
    }
    Kurzfassung "$(@($offen | Sort-Object -Unique).Count) Ports lauschen für ADDISON auf diesem Rechner"
}

# ---------- Abschluss ----------
Schreibe '00_Zusammenfassung.txt' (@("ADDISON-Schnittstellen, erkundet am $stempel", '') + $script:kurz + @('', 'Probleme:') + $(if ($script:probleme.Count) { $script:probleme } else { 'keine' }))
Leeren
$zip = "$raus.zip"
try { Compress-Archive -Path "$raus\*" -DestinationPath $zip -Force } catch { $zip = '' }
Write-Host "`nFertig." -ForegroundColor Green
Write-Host "Ordner: $raus"
if ($zip) { Write-Host "Zip:    $zip" }
Write-Host 'Bitte vor dem Weitergeben kurz hineinsehen, ob Namen oder Nummern von Mandanten darin stehen.'
