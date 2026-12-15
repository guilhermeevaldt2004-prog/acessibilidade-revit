using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using Autodesk.Revit.UI;
using IronPython.Hosting;
using Microsoft.Scripting;
using Microsoft.Scripting.Hosting;

namespace Acessibilidade
{
    /// <summary>
    /// Roda os scripts Python do plugin num IronPython embutido, sem precisar do pyRevit.
    /// Um único motor fica vivo durante a sessão do Revit (janelas não modais e eventos
    /// externos criados pelos scripts continuam funcionando depois que o botão termina).
    /// </summary>
    internal static class ScriptHost
    {
        private static ScriptEngine _engine;

        public static string RootDir => Path.GetDirectoryName(typeof(ScriptHost).Assembly.Location);
        public static string ScriptsDir => Path.Combine(RootDir, "scripts");

        private static ScriptEngine GetEngine()
        {
            if (_engine != null)
                return _engine;

            var options = new Dictionary<string, object>
            {
                ["Frames"] = true,
                ["FullFrames"] = true,
            };
            var engine = Python.CreateEngine(options);

            var paths = engine.GetSearchPaths().ToList();
            paths.Add(Path.Combine(RootDir, "Lib"));
            paths.Add(Path.Combine(ScriptsDir, "shim"));
            paths.Add(Path.Combine(ScriptsDir, "lib"));
            engine.SetSearchPaths(paths);

            engine.Runtime.LoadAssembly(typeof(Autodesk.Revit.DB.Document).Assembly);
            engine.Runtime.LoadAssembly(typeof(UIApplication).Assembly);

            // módulo "wpf" (LoadComponent) usado pelas janelas XAML
            var wpfDll = Path.Combine(RootDir, "IronPython.Wpf.dll");
            if (File.Exists(wpfDll))
            {
                try { engine.Runtime.LoadAssembly(Assembly.LoadFrom(wpfDll)); }
                catch { /* o shim tem alternativa sem o módulo wpf */ }
            }

            _engine = engine;
            return engine;
        }

        public static Result Run(string commandName, string relativeScript, UIApplication uiapp)
        {
            ScriptEngine engine = null;
            try
            {
                engine = GetEngine();
                string path = Path.Combine(ScriptsDir, relativeScript);
                if (!File.Exists(path))
                    throw new FileNotFoundException("Script não encontrado: " + path);

                var builtins = engine.GetBuiltinModule();
                builtins.SetVariable("__revit__", uiapp);
                builtins.SetVariable("__commandname__", commandName);

                var scope = engine.CreateScope();
                scope.SetVariable("__file__", path);
                scope.SetVariable("__name__", "__main__");
                scope.SetVariable("__revit__", uiapp);

                var source = engine.CreateScriptSourceFromFile(path, Encoding.UTF8, SourceCodeKind.File);
                source.Execute(scope);
                return Result.Succeeded;
            }
            catch (IronPython.Runtime.Exceptions.SystemExitException)
            {
                return Result.Succeeded;
            }
            catch (Exception ex)
            {
                string details = ex.ToString();
                try
                {
                    if (engine != null)
                        details = engine.GetService<ExceptionOperations>().FormatException(ex);
                }
                catch { }

                var td = new TaskDialog("Acessibilidade")
                {
                    TitleAutoPrefix = false,
                    MainIcon = TaskDialogIcon.TaskDialogIconError,
                    MainInstruction = "Erro ao executar a ferramenta",
                    MainContent = ex.Message,
                    ExpandedContent = details,
                };
                td.Show();
                return Result.Failed;
            }
        }
    }
}
