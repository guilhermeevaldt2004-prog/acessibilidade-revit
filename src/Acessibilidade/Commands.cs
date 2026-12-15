using System.Collections.Generic;
using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace Acessibilidade
{
    internal sealed class ButtonDef
    {
        public string Name;
        public string Script;
        public string CommandClass;

        public ButtonDef(string name, string script, System.Type command)
        {
            Name = name;
            Script = script;
            CommandClass = command.FullName;
        }
    }

    internal static class Buttons
    {
        /// <summary>Painéis (pasta .panel) e botões, na ordem em que aparecem na aba.</summary>
        public static readonly List<KeyValuePair<string, ButtonDef[]>> All = new List<KeyValuePair<string, ButtonDef[]>>
        {
            new KeyValuePair<string, ButtonDef[]>("PisoTatil.panel", new[]
            {
                new ButtonDef("PisoTatil", @"Acessibilidade.tab\PisoTatil.panel\PisoTatil.pushbutton\script.py", typeof(CmdPisoTatil)),
            }),
            new KeyValuePair<string, ButtonDef[]>("Calcada.panel", new[]
            {
                new ButtonDef("RebaixoCalcada", @"Acessibilidade.tab\Calcada.panel\RebaixoCalcada.pushbutton\script.py", typeof(CmdRebaixoCalcada)),
            }),
            new KeyValuePair<string, ButtonDef[]>("Portas.panel", new[]
            {
                new ButtonDef("PortaAcessivel", @"Acessibilidade.tab\Portas.panel\PortaAcessivel.pushbutton\script.py", typeof(CmdPortaAcessivel)),
            }),
            new KeyValuePair<string, ButtonDef[]>("Sanitario.panel", new[]
            {
                new ButtonDef("BarrasPCD", @"Acessibilidade.tab\Sanitario.panel\BarrasPCD.pushbutton\script.py", typeof(CmdBarrasPCD)),
            }),
        };
    }

    [Transaction(TransactionMode.Manual)]
    [Regeneration(RegenerationOption.Manual)]
    public abstract class ScriptCommand : IExternalCommand
    {
        protected abstract string Name { get; }
        protected abstract string Script { get; }

        public Result Execute(ExternalCommandData commandData, ref string message, ElementSet elements)
            => ScriptHost.Run(Name, Script, commandData.Application);
    }

    public class CmdPisoTatil : ScriptCommand
    {
        protected override string Name => "PisoTatil";
        protected override string Script => @"Acessibilidade.tab\PisoTatil.panel\PisoTatil.pushbutton\script.py";
    }

    public class CmdRebaixoCalcada : ScriptCommand
    {
        protected override string Name => "RebaixoCalcada";
        protected override string Script => @"Acessibilidade.tab\Calcada.panel\RebaixoCalcada.pushbutton\script.py";
    }

    public class CmdPortaAcessivel : ScriptCommand
    {
        protected override string Name => "PortaAcessivel";
        protected override string Script => @"Acessibilidade.tab\Portas.panel\PortaAcessivel.pushbutton\script.py";
    }

    public class CmdBarrasPCD : ScriptCommand
    {
        protected override string Name => "BarrasPCD";
        protected override string Script => @"Acessibilidade.tab\Sanitario.panel\BarrasPCD.pushbutton\script.py";
    }
}
