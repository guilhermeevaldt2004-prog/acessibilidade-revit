# Acessibilidade para Revit

Add-in para Revit 2025/2026 com a aba **Acessibilidade**:

| Painel | Botão | O que faz |
|---|---|---|
| Piso Tátil | Piso Tátil | Desenha o eixo do caminho com linhas de modelo e cria as placas de piso tátil direcional e de alerta (NBR 16537), coladas no piso ou na topografia. |
| Calçada | Rebaixo de Calçada | Cria rebaixamentos de calçada (NBR 9050 / NBR 16537) editando a forma do próprio piso, alinhados ao meio-fio, com inclinação máxima de 8,33 % e faixa de alerta. |
| Portas | Porta Acessível | Confere a porta pela NBR 9050 (vão livre, altura, espaço junto à maçaneta, sentido de abertura) e troca por uma família acessível com puxador, revestimento contra impacto e placas. |
| Sanitário | Barras PCD | Acha bacias e lavatórios do sanitário, confere alturas e distâncias (NBR 9050, seção 7) e coloca as barras de apoio. As famílias das barras são geradas pelo plugin. |

**Não precisa do pyRevit.** O add-in traz o próprio motor Python (IronPython 2.7.12) e roda os mesmos scripts.

## Instalação

1. Baixe o `Acessibilidade-x.y.z.zip` em **Releases** (ou em **Actions** → última execução → *Artifacts*).
2. Extraia o zip e dê dois cliques em `Instalar.bat`.
3. Abra o Revit. A aba **Acessibilidade** aparece na faixa de opções.

O instalador copia os arquivos para `%APPDATA%\Autodesk\Revit\Addins\<versão>` de cada Revit 2025 ou mais novo encontrado. Não precisa de administrador.
Para remover, use `Desinstalar.bat`.

> Se a versão pyRevit do plugin (`PisoTatil.extension`) também estiver instalada, remova-a ou desative-a no pyRevit para não ter duas abas iguais.
> As opções salvas no pyRevit são importadas automaticamente na primeira vez que cada botão é usado; depois ficam em `%APPDATA%\Acessibilidade\config.json`.

## Estrutura

```
scripts/
  Acessibilidade.tab/   botões (script.py + janelas .xaml + ícones), mesmo formato do pyRevit
  lib/                  motores: piso tátil, rebaixo, porta acessível, barras PCD
  shim/pyrevit/         substituto mínimo do pyRevit (revit.doc, forms, script)
src/Acessibilidade/     add-in C#: cria a aba e executa os scripts no IronPython
install/                manifesto .addin e instaladores
build/package.ps1       compila e monta o zip
```

## Compilar

Precisa do .NET 8 SDK.

```powershell
pwsh build\package.ps1 -Version 1.0.0
```

O zip sai em `dist\`. O GitHub Actions faz o mesmo a cada push. Para gerar uma release, crie uma tag `v1.0.0` e envie (`git push --tags`).

## Editar os scripts

Os scripts ficam instalados em `%APPDATA%\Autodesk\Revit\Addins\<versão>\Acessibilidade\scripts`. Edite em `scripts/` neste repositório e rode `Atualizar.bat` (na raiz) para copiar para o add-in instalado: vale no próximo clique do botão, sem reabrir o Revit. Botões novos precisam ser registrados em `src/Acessibilidade/Commands.cs`.
