# Liest Bilder mit der Texterkennung von Windows, ausgegeben werden je Bild die Zeilen mit ihrer Lage. Alles bleibt auf diesem Rechner.
param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Bilder)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$m=([System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Warte($op,$t){$x=$m.MakeGenericMethod($t).Invoke($null,@($op));$x.Wait();$x.Result}
$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new('de-DE'))
if(-not $e){exit 3}
$aus=@(foreach($b in $Bilder){
 $f=Warte ([Windows.Storage.StorageFile]::GetFileFromPathAsync($b)) ([Windows.Storage.StorageFile])
 $s=Warte ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
 $d=Warte ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
 $bm=Warte ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
 $r=Warte ($e.RecognizeAsync($bm)) ([Windows.Media.Ocr.OcrResult])
 ,@($r.Lines|%{$w=@($_.Words); [pscustomobject]@{t=$_.Text;x=$w[0].BoundingRect.X;y=($w|%{$_.BoundingRect.Y}|measure -Average).Average;h=($w|%{$_.BoundingRect.Height}|measure -Maximum).Maximum}})
 $s.Dispose()
})
ConvertTo-Json -InputObject $aus -Depth 5 -Compress
