# Builds the Windows installer into dist\. Needs a fresh checkout.
$ErrorActionPreference = 'Stop'
Set-Location "$PSScriptRoot\.."
function Check { if ($LASTEXITCODE) { throw 'The last step failed.' } }

$version = (Get-Content app\VERSION).Trim()
$out = 'build\win'
if (Test-Path $out) { throw "Already built: move $out away first." }
New-Item -ItemType Directory -Force $out, dist | Out-Null

$env:UV_PYTHON_INSTALL_DIR = "$PWD\build\py-win"
uv python install --no-bin cpython-3.13-windows-x86_64-none; Check
$python = Get-ChildItem build\py-win -Directory -Filter 'cpython-3.13.*' | Select-Object -First 1
Copy-Item -Recurse $python.FullName "$out\python"
$py = "$out\python\python.exe"
& $py -m pip install --break-system-packages --disable-pip-version-check --only-binary :all: --no-compile -r app\requirements.txt; Check

# Leave out what Haul never uses. EXTERNALLY-MANAGED would block engine updates.
foreach ($d in 'Lib\EXTERNALLY-MANAGED', 'include', 'tcl', 'libs', 'Lib\test', 'Lib\idlelib', 'Lib\tkinter', 'Lib\turtledemo', 'Lib\ensurepip') {
    if (Test-Path "build\win\python\$d") { Remove-Item -Recurse -Force "build\win\python\$d" }
}
Copy-Item -Recurse app "$out\app"
New-Item -ItemType File "$out\app\packaged" | Out-Null
Copy-Item -Recurse extension "$out\app\extension"
Remove-Item "$out\app\extension\make_safari.py"
dotnet build windows\browser\HaulBrowser.csproj -c Release -o "$out\browser" --nologo -v quiet "-p:Version=$version"; Check
Get-ChildItem "$out\browser" -Include *.pdb, *.xml -Recurse | Remove-Item
foreach ($f in 'HaulBrowser.exe', 'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll') { if (-not (Test-Path "$out\browser\$f")) { throw "No $f" } }
Copy-Item windows\haul.ico "$out\haul.ico"
& $py -m compileall -q "$out\python\Lib" "$out\app" | Out-Null

$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { choco install innosetup -y --no-progress | Out-Null }
& $iscc /Qp "/DVersion=$version" windows\haul.iss; Check
Get-ChildItem dist
