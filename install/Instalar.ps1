# Instala o add-in Acessibilidade para o usuario atual (nao precisa de administrador).
# Copia a pasta "Acessibilidade" e o "Acessibilidade.addin" para
# %APPDATA%\Autodesk\Revit\Addins\<versao> de cada Revit 2025 ou mais novo instalado.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here 'Acessibilidade'
$manifest = Join-Path $here 'Acessibilidade.addin'
if (-not (Test-Path $src) -or -not (Test-Path $manifest)) {
    throw "Rode este instalador de dentro da pasta extraida do .zip (faltam 'Acessibilidade' ou 'Acessibilidade.addin')."
}

Get-ChildItem $here -Recurse -File | Unblock-File -ErrorAction SilentlyContinue

$versions = 2025..2030 | Where-Object {
    (Test-Path "$env:ProgramFiles\Autodesk\Revit $_") -or (Test-Path "$env:APPDATA\Autodesk\Revit\Addins\$_")
}
if (-not $versions) { throw 'Nenhum Revit 2025 ou mais novo encontrado.' }

$running = Get-Process Revit -ErrorAction SilentlyContinue
if ($running) { Write-Warning 'O Revit esta aberto: feche e abra de novo depois da instalacao.' }

foreach ($v in $versions) {
    $dest = "$env:APPDATA\Autodesk\Revit\Addins\$v"
    New-Item -ItemType Directory -Force $dest | Out-Null
    $target = Join-Path $dest 'Acessibilidade'
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    Copy-Item $src $target -Recurse -Force
    Copy-Item $manifest $dest -Force
    Write-Host "Instalado no Revit $v  ->  $dest"
}

$pyrevitExt = "$env:APPDATA\pyRevit\Extensions\PisoTatil.extension"
if (Test-Path $pyrevitExt) {
    Write-Warning "A versao pyRevit do plugin tambem esta instalada ($pyrevitExt). Para nao ter a aba duplicada, remova ou desative essa extensao no pyRevit."
}
Write-Host ''
Write-Host 'Pronto. Abra o Revit e procure a aba "Acessibilidade".'
