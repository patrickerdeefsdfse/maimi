# Compile the existing company identity into Windows PE, tray and NSIS resource formats.
param([string]$Work=$env:MAIMI_WORK)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$source=Join-Path $PSScriptRoot '../shell/renderer'
$resources=Join-Path $Work 'windows/win-unpacked/resources'
$installer=Join-Path $PSScriptRoot '../assets/installer'
New-Item -Type Directory -Path $installer -Force | Out-Null
$mark=[Drawing.Image]::FromFile((Resolve-Path (Join-Path $source 'maimi-icon.png')))
$wordmark=Join-Path $source 'megmeet-wordmark.svg'
if (-not (Test-Path -LiteralPath $wordmark -PathType Leaf)){
 $wordmark=Join-Path $source 'demo-brand.svg'
}
$svg=Get-Content -Raw -Encoding utf8 -LiteralPath $wordmark
$bytes=[Convert]::FromBase64String([Regex]::Match($svg,'base64,([A-Za-z0-9+/=]+)').Groups[1].Value)
$stream=[IO.MemoryStream]::new($bytes)
$word=[Drawing.Image]::FromStream($stream)
function New-MegmeetSurface([Drawing.Bitmap]$Bitmap) {
 $graphics=[Drawing.Graphics]::FromImage($Bitmap)
 $graphics.InterpolationMode='HighQualityBicubic'
 $graphics.SmoothingMode='AntiAlias'
 $graphics.PixelOffsetMode='HighQuality'
 $graphics.TextRenderingHint='AntiAliasGridFit'
 return $graphics
}
function New-MegmeetColor($hex){return [Drawing.ColorTranslator]::FromHtml($hex)}
$parts=@()
foreach($size in 16,20,24,32,40,48,64,96,128,256){
 $bmp=[Drawing.Bitmap]::new($size,$size,[Drawing.Imaging.PixelFormat]::Format32bppArgb)
 $g=New-MegmeetSurface $bmp
 $g.DrawImage($mark,0,0,$size,$size);$g.Dispose()
 $out=[IO.MemoryStream]::new();$bmp.Save($out,[Drawing.Imaging.ImageFormat]::Png)
 $parts+=@{size=$size;data=$out.ToArray()}
 $out.Dispose();$bmp.Dispose()
}
$icon=[IO.MemoryStream]::new()
$writer=[IO.BinaryWriter]::new($icon)
$writer.Write([uint16]0);$writer.Write([uint16]1);$writer.Write([uint16]$parts.Count)
$offset=6+16*$parts.Count
foreach($p in $parts){
 $side=[byte]($p.size%256)
 $writer.Write($side);$writer.Write($side);$writer.Write([uint16]0)
 $writer.Write([uint16]1);$writer.Write([uint16]32)
 $writer.Write([uint32]$p.data.Length);$writer.Write([uint32]$offset)
 $offset+=$p.data.Length
}
foreach($p in $parts){$writer.Write([byte[]]$p.data)}
$writer.Flush()
[IO.File]::WriteAllBytes((Join-Path $resources 'tray.ico'),$icon.ToArray())
$writer.Dispose();$icon.Dispose()
$ink=[Drawing.SolidBrush]::new((New-MegmeetColor '#173a32'))
$accent=[Drawing.SolidBrush]::new((New-MegmeetColor '#007c69'))
$font=[Drawing.Font]::new('Microsoft YaHei UI',51,[Drawing.FontStyle]::Bold,[Drawing.GraphicsUnit]::Pixel)
$canvas=[Drawing.Bitmap]::new(492,942,[Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g=New-MegmeetSurface $canvas
$g.Clear((New-MegmeetColor '#E1F1E6'))
$pen=[Drawing.Pen]::new((New-MegmeetColor '#BADFCC'),2)
for($i=0;$i -lt 22;$i++){
 $g.DrawBezier($pen,-45,([int](620+$i*19)),174,([int](470+$i*13)),290,([int](930+$i*12)),565,([int](510+$i*19)))
}
$g.DrawImage($mark,57,115,110,110)
$g.DrawString('麦格米特',$font,$ink,50,256)
$g.DrawImage($word,59,350,330,31)
$g.FillRectangle($accent,59,446,85,7)
$g.Dispose();$canvas.Save((Join-Path $installer 'rail.bmp'),[Drawing.Imaging.ImageFormat]::Bmp);$canvas.Dispose()
$canvas=[Drawing.Bitmap]::new(450,171,[Drawing.Imaging.PixelFormat]::Format24bppRgb)
$g=New-MegmeetSurface $canvas
$g.Clear((New-MegmeetColor '#EEF6ED'))
$g.DrawImage($word,70,69,320,30)
$g.Dispose();$canvas.Save((Join-Path $installer 'header.bmp'),[Drawing.Imaging.ImageFormat]::Bmp);$canvas.Dispose()
foreach($object in @($font,$pen,$ink,$accent,$mark,$word,$stream)){$object.Dispose()}
