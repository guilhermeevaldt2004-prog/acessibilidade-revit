using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Windows.Media.Imaging;
using Autodesk.Revit.Attributes;
using Autodesk.Revit.DB;
using Autodesk.Revit.UI;

namespace Acessibilidade
{
    public class App : IExternalApplication
    {
        private const string TabName = "Acessibilidade";

        public Result OnStartup(UIControlledApplication app)
        {
            try { app.CreateRibbonTab(TabName); }
            catch { /* a aba já existe (por exemplo, criada por outro add-in) */ }

            string asm = typeof(App).Assembly.Location;
            foreach (var group in Buttons.All)
            {
                RibbonPanel panel = CreatePanel(app, group.Key);
                if (panel == null) continue;
                foreach (var b in group.Value)
                    AddButton(panel, asm, b);
            }
            return Result.Succeeded;
        }

        public Result OnShutdown(UIControlledApplication app) => Result.Succeeded;

        private static RibbonPanel CreatePanel(UIControlledApplication app, string panelFolder)
        {
            string title = ReadYaml(Path.Combine(ScriptHost.ScriptsDir, "Acessibilidade.tab", panelFolder, "bundle.yaml"))
                .TryGetValue("title", out var t) ? t : panelFolder.Replace(".panel", "");
            foreach (string name in new[] { title, title + " " })
            {
                try { return app.CreateRibbonPanel(TabName, name); }
                catch { /* painel com esse nome já existe nessa aba */ }
            }
            return null;
        }

        private static void AddButton(RibbonPanel panel, string asm, ButtonDef b)
        {
            string dir = Path.GetDirectoryName(Path.Combine(ScriptHost.ScriptsDir, b.Script));
            var meta = ReadYaml(Path.Combine(dir, "bundle.yaml"));
            string title = meta.TryGetValue("title", out var t) ? t : b.Name;

            var data = new PushButtonData("Acessibilidade_" + b.Name, TwoLines(title), asm, b.CommandClass)
            {
                AvailabilityClassName = typeof(ProjectDocumentOnly).FullName,
            };
            if (meta.TryGetValue("tooltip", out var tip)) data.ToolTip = tip;

            string icon = Path.Combine(dir, "icon.png");
            if (File.Exists(icon))
            {
                data.LargeImage = LoadIcon(icon, 32);
                data.Image = LoadIcon(icon, 16);
            }
            panel.AddItem(data);
        }

        /// <summary>Quebra o título no espaço mais próximo do meio (botão grande de duas linhas).</summary>
        private static string TwoLines(string title)
        {
            int mid = title.Length / 2, best = -1;
            for (int i = 0; i < title.Length; i++)
                if (title[i] == ' ' && (best < 0 || Math.Abs(i - mid) < Math.Abs(best - mid)))
                    best = i;
            return best < 0 ? title : title.Substring(0, best) + "\n" + title.Substring(best + 1);
        }

        private static BitmapImage LoadIcon(string path, int size)
        {
            var img = new BitmapImage();
            img.BeginInit();
            img.UriSource = new Uri(path);
            img.DecodePixelWidth = size;
            img.DecodePixelHeight = size;
            img.CacheOption = BitmapCacheOption.OnLoad;
            img.EndInit();
            img.Freeze();
            return img;
        }

        /// <summary>Lê as chaves simples "chave: valor" de um bundle.yaml.</summary>
        private static Dictionary<string, string> ReadYaml(string path)
        {
            var d = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (!File.Exists(path)) return d;
            foreach (string raw in File.ReadAllLines(path, Encoding.UTF8))
            {
                if (raw.Length == 0 || char.IsWhiteSpace(raw[0])) continue;
                int i = raw.IndexOf(':');
                if (i <= 0) continue;
                string v = raw.Substring(i + 1).Trim().Trim('"', '\'');
                if (v.Length > 0) d[raw.Substring(0, i).Trim()] = v;
            }
            return d;
        }
    }

    /// <summary>Botões só ficam ativos em projetos (não no editor de famílias), como o "context: doc-project" do pyRevit.</summary>
    public class ProjectDocumentOnly : IExternalCommandAvailability
    {
        public bool IsCommandAvailable(UIApplication app, CategorySet selectedCategories)
        {
            Document doc = app?.ActiveUIDocument?.Document;
            return doc != null && !doc.IsFamilyDocument;
        }
    }
}
