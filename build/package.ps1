# Compila o add-in e monta dist\Acessibilidade-<versao>.zip pronto para instalar.
#   pwsh build\package.ps1 [-Version 1.0.0]
param([string]$Version = '1.0.0')
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$proj = Join-Path $repo 'src\Acessibilidade\Acessibilidade.csproj'
$out = Join-Path $repo 'src\Acessibilidade\bin\Release'
$dist = Join-Path $repo 'dist'
$stage = Join-Path $dist 'Acessibilidade'
$app = Join-Path $stage 'Acessibilidade'

dotnet build $proj -c Release "-p:Version=$Version"
if ($LASTEXITCODE -ne 0) { throw 'Falha na compilacao.' }

if (Test-Path $dist) { Remove-Item $dist -Recurse -Force }
New-Item -ItemType Directory -Force $app | Out-Null

# DLL do add-in + IronPython (a API do Revit nao vai junto: o Revit fornece)
Get-ChildItem $out -File | Where-Object { $_.Name -notlike 'RevitAPI*' -and $_.Extension -in '.dll', '.json' } |
    Copy-Item -Destination $app

# Biblioteca padrao do Python (pacote IronPython.StdLib)
$lib = Join-Path $out 'Lib'
if (-not (Test-Path (Join-Path $lib 'os.py'))) {
    $pkgs = (dotnet nuget locals global-packages --list) -replace '^global-packages:\s*', ''
    $lib = Get-ChildItem (Join-Path $pkgs.Trim() 'ironpython.stdlib') -Recurse -Filter os.py |
        Where-Object { $_.Directory.Name -eq 'Lib' } | Select-Object -First 1 | ForEach-Object { $_.DirectoryName }
    if (-not $lib) { throw 'Biblioteca padrao do IronPython (Lib\os.py) nao encontrada.' }
}
Copy-Item $lib (Join-Path $app 'Lib') -Recurse
Get-ChildItem (Join-Path $app 'Lib') -Recurse -Directory -Filter 'test' | Remove-Item -Recurse -Force
Get-ChildItem (Join-Path $app 'Lib') -Recurse -Directory -Filter 'lib2to3' | Remove-Item -Recurse -Force

# Scripts do plugin + substituto do pyRevit
Copy-Item (Join-Path $repo 'scripts') (Join-Path $app 'scripts') -Recurse
Get-ChildItem $app -Recurse -Include '*.pyc' | Remove-Item -Force

# Manifesto e instaladores
Copy-Item (Join-Path $repo 'install\*') $stage

foreach ($f in 'Acessibilidade.dll', 'IronPython.dll', 'IronPython.Modules.dll', 'Microsoft.Dynamic.dll', 'Microsoft.Scripting.dll', 'Lib\os.py', 'scripts\shim\pyrevit\__init__.py') {
    if (-not (Test-Path (Join-Path $app $f))) { throw "Pacote incompleto: falta $f" }
}

$zip = Join-Path $dist "Acessibilidade-$Version.zip"
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $zip
Write-Host "Pacote: $zip"
Get-ChildItem $app -File | Select-Object Name, Length | Format-Table -AutoSize
