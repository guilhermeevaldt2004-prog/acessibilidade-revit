# Copia os scripts desta pasta (scripts\) para o add-in Acessibilidade instalado
# em cada versao do Revit. Nao precisa fechar o Revit: a mudanca vale no proximo clique.
# (Botao novo ou mudanca no C# precisam de nova compilacao: use o zip do GitHub.)
$ErrorActionPreference = 'Stop'
$src = Join-Path $PSScriptRoot 'scripts'
$root = "$env:APPDATA\Autodesk\Revit\Addins"
$alvos = Get-ChildItem $root -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path (Join-Path $_.FullName 'Acessibilidade\Acessibilidade.dll') }
if (-not $alvos) {
    throw 'Add-in Acessibilidade nao encontrado. Instale primeiro com o Instalar.bat do zip da release.'
}
foreach ($v in $alvos) {
    $dest = Join-Path $v.FullName 'Acessibilidade\scripts'
    robocopy $src $dest /MIR /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Falha ao copiar para $dest" }
    Write-Host "Atualizado: Revit $($v.Name)"
}
Write-Host 'Pronto. As mudancas valem na proxima vez que clicar no botao.'
