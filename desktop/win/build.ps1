# Builds Quicksilver for Windows on WebKit (WinCairo, Playwright's build) with MSVC.
# Run from a "Developer PowerShell" (cl, lib, dumpbin, rc on PATH). Output: desktop\dist\win\Quicksilver
param([string]$Tor = "", [string]$Version = "")
$ErrorActionPreference = "Stop"
$win = $PSScriptRoot
$desktop = Split-Path $win
$root = Split-Path $desktop
$work = Join-Path $desktop "build\win"
$out = Join-Path $desktop "dist\win\Quicksilver"
New-Item -ItemType Directory -Force $work | Out-Null

function Fetch($url, $file, $sha) {
    if (-not (Test-Path $file) -or (Get-FileHash $file -Algorithm SHA256).Hash.ToLower() -ne $sha) {
        Invoke-WebRequest $url -OutFile $file -UseBasicParsing
    }
    $got = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $sha) { throw "Checksum mismatch for $url ($got)" }
}

# WebKit (Playwright revision 2403, WebKit 27.2) and nlohmann json
$wkZip = Join-Path $work "webkit-win64.zip"
Fetch "https://cdn.playwright.dev/dbazure/download/playwright/builds/webkit/2403/webkit-win64.zip" $wkZip "e12e677e02ffe12e512184610a9535606687477fda6285661dd8cf6ae3d1acd8"
$wk = Join-Path $work "webkit"
if (-not (Test-Path (Join-Path $wk "WebKit2.dll"))) {
    New-Item -ItemType Directory -Force $wk | Out-Null
    tar.exe -xf $wkZip -C $wk
    if ($LASTEXITCODE) { throw "Couldn't unpack WebKit" }
}
Fetch "https://github.com/nlohmann/json/releases/download/v3.12.0/json.hpp" (Join-Path $work "json.hpp") "aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63"

# Import libraries made from the DLLs' export tables
foreach ($dll in "WebKit2", "JavaScriptCore") {
    $names = dumpbin /nologo /exports (Join-Path $wk "$dll.dll") | ForEach-Object {
        if ($_ -match '^\s+\d+\s+[0-9A-Fa-f]+\s+[0-9A-Fa-f]{8}\s+(\S+)') { $Matches[1] }
    }
    if (-not $names) { throw "No exports found in $dll.dll" }
    $def = @("LIBRARY $dll", "EXPORTS") + $names
    Set-Content (Join-Path $work "$dll.def") $def -Encoding ascii
    lib /nologo /machine:x64 /def:(Join-Path $work "$dll.def") /out:(Join-Path $work "$dll.lib")
    if ($LASTEXITCODE) { throw "lib failed for $dll" }
}

# Icon: a 256 px PNG inside an .ico
Add-Type -AssemblyName System.Drawing
$src = [System.Drawing.Image]::FromFile((Join-Path $desktop "ui\icon.png"))
$bmp = New-Object System.Drawing.Bitmap 256, 256
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.DrawImage($src, 0, 0, 256, 256)
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
$png = $ms.ToArray()
$g.Dispose(); $bmp.Dispose(); $src.Dispose()
$ico = New-Object System.IO.MemoryStream
$bw = New-Object System.IO.BinaryWriter $ico
$bw.Write([UInt16]0); $bw.Write([UInt16]1); $bw.Write([UInt16]1)
$bw.Write([byte]0); $bw.Write([byte]0); $bw.Write([byte]0); $bw.Write([byte]0)
$bw.Write([UInt16]1); $bw.Write([UInt16]32); $bw.Write([UInt32]$png.Length); $bw.Write([UInt32]22)
$bw.Write($png); $bw.Flush()
[System.IO.File]::WriteAllBytes((Join-Path $work "app.ico"), $ico.ToArray())

if (-not $Version) { $Version = (Get-Content (Join-Path $desktop "VERSION") -Raw).Trim() }
$v = ($Version -split '[.-]')[0..2] -join ','
Copy-Item (Join-Path $win "app.manifest") $work -Force
@"
#include <winver.h>
1 ICON "app.ico"
1 24 "app.manifest"
VS_VERSION_INFO VERSIONINFO
FILEVERSION $v,0
PRODUCTVERSION $v,0
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904b0"
    BEGIN
      VALUE "CompanyName", "Metalworks"
      VALUE "FileDescription", "Quicksilver"
      VALUE "FileVersion", "$Version"
      VALUE "ProductName", "Quicksilver"
      VALUE "ProductVersion", "$Version"
      VALUE "OriginalFilename", "Quicksilver.exe"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
"@ | Set-Content (Join-Path $work "app.rc") -Encoding ascii
rc /nologo /fo (Join-Path $work "app.res") (Join-Path $work "app.rc")
if ($LASTEXITCODE) { throw "rc failed" }

$common = @("/nologo", "/std:c++17", "/EHsc", "/O2", "/MD", "/utf-8", "/W3", "/DUNICODE", "/D_UNICODE", "/DNOMINMAX", "/DWIN32_LEAN_AND_MEAN",
    "/DQS_VERSION=`"$Version`"", "/I", (Join-Path $win "include"), "/I", $work, "/I", $win, "/Fo$work\\")
$libs = @("$work\WebKit2.lib", "$work\JavaScriptCore.lib", "user32.lib", "gdi32.lib", "shell32.lib", "ole32.lib", "comdlg32.lib", "winhttp.lib", "bcrypt.lib",
    "windowscodecs.lib", "ws2_32.lib", "shlwapi.lib", "dwmapi.lib", "shcore.lib", "advapi32.lib", "uuid.lib")
$srcs = "main.cpp", "util.cpp", "ext.cpp", "tor.cpp", "selftest.cpp" | ForEach-Object { Join-Path $win $_ }
cl @common @srcs "$work\app.res" /Fe"$work\Quicksilver.exe" /link /SUBSYSTEM:WINDOWS @libs
if ($LASTEXITCODE) { throw "Building Quicksilver.exe failed" }
cl @common (Join-Path $win "bundle.cpp") /LD /Fe"$work\QuicksilverBundle.dll" /link "$work\WebKit2.lib" "$work\JavaScriptCore.lib"
if ($LASTEXITCODE) { throw "Building QuicksilverBundle.dll failed" }

# Lay out the app folder
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force $out | Out-Null
Get-ChildItem $wk | Where-Object { $_.Name -notin @("Playwright.exe", "protocol.json", "wk.exports") } | Copy-Item -Destination $out -Recurse
Copy-Item "$work\Quicksilver.exe", "$work\QuicksilverBundle.dll" $out
Copy-Item (Join-Path $desktop "ui") $out -Recurse
New-Item -ItemType Directory -Force (Join-Path $out "ext") | Out-Null
Copy-Item (Join-Path $root "ext\api.js"), (Join-Path $root "ext\store.js") (Join-Path $out "ext")
Copy-Item (Join-Path $desktop "LICENSE") $out
if ($Tor) {
    New-Item -ItemType Directory -Force (Join-Path $out "tor\data") | Out-Null
    Copy-Item (Join-Path $Tor "tor\tor.exe") (Join-Path $out "tor")
    Copy-Item (Join-Path $Tor "data\geoip"), (Join-Path $Tor "data\geoip6") (Join-Path $out "tor\data")
    Copy-Item (Join-Path $Tor "docs\tor.txt") (Join-Path $out "tor\LICENSE.txt")
}
Write-Host "Built $out"

# The uninstaller removes exactly what was installed
$lines = Get-ChildItem $out | ForEach-Object {
    if ($_.PSIsContainer) { "  RMDir /r `"`$INSTDIR\$($_.Name)`"" } else { "  Delete `"`$INSTDIR\$($_.Name)`"" }
}
Set-Content (Join-Path $work "uninstall-files.nsh") $lines -Encoding ascii
