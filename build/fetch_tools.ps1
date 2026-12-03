# Downloads the two free, open-source engines the app bundles, verifies their
# SHA-256 checksums and lays them out in .\tools. Run once at build time; the
# finished app never touches the network.
#
#   tools\ffmpeg\ffmpeg.exe, ffprobe.exe          (FFmpeg 7.1 essentials, GPL, gyan.dev build)
#   tools\realesrgan\realesrgan-ncnn-vulkan.exe   (Real-ESRGAN ncnn Vulkan, BSD-3)
#   tools\realesrgan\models\*.param|*.bin
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # makes Invoke-WebRequest much faster
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root  = Split-Path -Parent $PSScriptRoot
$dl    = Join-Path $root "build\downloads"
$tools = Join-Path $root "tools"
New-Item -ItemType Directory -Force -Path $dl | Out-Null

$items = @(
  @{ Name = "ffmpeg";
     Url  = "https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-essentials_build.zip";
     Sha  = "fa7d4d7e795db0e2503f49f105f46ed5852386f0cfdd819899be3b65ebde24fc" },
  @{ Name = "realesrgan";
     Url  = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip";
     Sha  = "abc02804e17982a3be33675e4d471e91ea374e65b70167abc09e31acb412802d" }
)

foreach ($it in $items) {
  $zip = Join-Path $dl ("{0}.zip" -f $it.Name)
  if (-not (Test-Path $zip) -or ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $it.Sha)) {
    Write-Host "Downloading $($it.Name)..."
    Invoke-WebRequest -Uri $it.Url -OutFile $zip -UseBasicParsing
  }
  $hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  if ($hash -ne $it.Sha) { throw "Checksum mismatch for $($it.Name): $hash" }
  Write-Host "  $($it.Name): checksum OK"
}

# Fresh layout
if (Test-Path $tools) { Remove-Item -Recurse -Force $tools }
New-Item -ItemType Directory -Force -Path "$tools\ffmpeg", "$tools\realesrgan" | Out-Null

# FFmpeg
$tmp = Join-Path $dl "x_ffmpeg"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
Expand-Archive -Path (Join-Path $dl "ffmpeg.zip") -DestinationPath $tmp
$bin = Get-ChildItem -Path $tmp -Recurse -Filter "ffmpeg.exe" | Select-Object -First 1
Copy-Item $bin.FullName "$tools\ffmpeg\"
Copy-Item (Join-Path $bin.DirectoryName "ffprobe.exe") "$tools\ffmpeg\"
$lic = Get-ChildItem -Path $tmp -Recurse -Filter "LICENSE" | Select-Object -First 1
if ($lic) { Copy-Item $lic.FullName "$tools\ffmpeg\LICENSE.txt" }
Remove-Item -Recurse -Force $tmp

# Real-ESRGAN (skip the sample images/video)
$tmp = Join-Path $dl "x_resr"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
Expand-Archive -Path (Join-Path $dl "realesrgan.zip") -DestinationPath $tmp
Copy-Item "$tmp\realesrgan-ncnn-vulkan.exe", "$tmp\vcomp140.dll", "$tmp\vcomp140d.dll" "$tools\realesrgan\"
Copy-Item -Recurse "$tmp\models" "$tools\realesrgan\models"
Remove-Item -Recurse -Force $tmp
Set-Content -Path "$tools\realesrgan\LICENSE.txt" -Value @"
Real-ESRGAN ncnn Vulkan - https://github.com/xinntao/Real-ESRGAN-ncnn-vulkan
BSD 3-Clause License. Copyright (c) 2021, Xintao Wang. All rights reserved.
Models: Real-ESRGAN (https://github.com/xinntao/Real-ESRGAN), BSD 3-Clause.
"@

Write-Host "Tools ready in $tools"
