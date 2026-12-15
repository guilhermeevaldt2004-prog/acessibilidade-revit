# Remove o add-in Acessibilidade de todas as versoes do Revit (usuario atual).
$root = "$env:APPDATA\Autodesk\Revit\Addins"
Get-ChildItem $root -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    $m = Join-Path $_.FullName 'Acessibilidade.addin'
    $d = Join-Path $_.FullName 'Acessibilidade'
    if ((Test-Path $m) -or (Test-Path $d)) {
        Remove-Item $m -Force -ErrorAction SilentlyContinue
        Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue
        Write-Host "Removido do Revit $($_.Name)"
    }
}
Write-Host 'Pronto.'
