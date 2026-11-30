using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using Newtonsoft.Json.Linq;

namespace WGestures.App.QuickPanel
{
    internal sealed class PanelSkin
    {
        private readonly JObject values;
        internal PanelSkin(JObject values) { this.values = values; }
        internal string Id { get { return (string)values["id"]; } }
        internal string Name { get { return (string)values["name"]; } }
        internal int Radius { get { return (int)values["radius"]; } }
        internal int TileRadius { get { return (int)values["tileRadius"]; } }
        internal bool Underline { get { return (bool?)values["underline"] ?? false; } }
        internal bool EmptyDashed { get { return (bool?)values["emptyDashed"] ?? false; } }
        internal Color Color(string key) { return ColorTranslator.FromHtml((string)values[key]); }
    }

    internal static class PanelSkins
    {
        private static readonly Dictionary<string, PanelSkin> Skins;
        private static readonly PanelSkin Light, Dark;
        static PanelSkins()
        {
            // The same catalogue ships in GTK, GNOME Shell and the Windows EXE.
            using (var stream = typeof(PanelSkins).Assembly.GetManifestResourceStream("CrossGestures.PanelSkins.json"))
            using (var reader = new StreamReader(stream))
            {
                var catalog = JObject.Parse(reader.ReadToEnd());
                Light = new PanelSkin((JObject)catalog["systemLight"]);
                Dark = new PanelSkin((JObject)catalog["systemDark"]);
                Skins = catalog["skins"].Cast<JObject>().Select(s => new PanelSkin(s))
                    .ToDictionary(s => s.Id, StringComparer.Ordinal);
            }
        }
        internal static bool IsValid(string id) { return id == "system" || (id != null && Skins.ContainsKey(id)); }
        internal static PanelSkin Resolve(string id, bool dark)
        {
            PanelSkin skin;
            return id != null && Skins.TryGetValue(id, out skin) ? skin : dark ? Dark : Light;
        }
        internal static JArray Choices()
        {
            var choices = new JArray(new JObject { ["id"] = "system", ["name"] = "跟随系统" });
            foreach (var id in new[] { "frost", "graphite", "navy", "cream", "celadon", "violet" })
                choices.Add(new JObject { ["id"] = id, ["name"] = Skins[id].Name });
            return choices;
        }
    }
}
