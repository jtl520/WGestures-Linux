using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace WGestures.App.QuickPanel
{
    internal static class PanelItemTypes
    {
        public const string Application = "application";
        public const string File = "file";
        public const string Folder = "folder";
        public const string Url = "url";

        public static readonly string[] All = { Application, File, Folder, Url };
    }

    internal sealed class PanelItem
    {
        [JsonProperty("id")]
        public string Id { get; set; }

        [JsonProperty("label")]
        public string Label { get; set; }

        [JsonProperty("type")]
        public string Type { get; set; }

        [JsonProperty("target")]
        public string Target { get; set; }

        [JsonProperty("description", NullValueHandling = NullValueHandling.Ignore)]
        public string Description { get; set; }

        [JsonProperty("arguments", NullValueHandling = NullValueHandling.Ignore)]
        public string Arguments { get; set; }

        [JsonProperty("workingDirectory", NullValueHandling = NullValueHandling.Ignore)]
        public string WorkingDirectory { get; set; }

        [JsonProperty("runAsAdministrator", DefaultValueHandling = DefaultValueHandling.Ignore)]
        public bool RunAsAdministrator { get; set; }

        [JsonProperty("activateIfRunning", DefaultValueHandling = DefaultValueHandling.Ignore)]
        public bool ActivateIfRunning { get; set; }

        [JsonProperty("browser", NullValueHandling = NullValueHandling.Ignore)]
        public string Browser { get; set; }

        public PanelItem Clone()
        {
            return new PanelItem
            {
                Id = Id, Label = Label, Type = Type, Target = Target,
                Description = Description, Arguments = Arguments,
                WorkingDirectory = WorkingDirectory,
                RunAsAdministrator = RunAsAdministrator,
                ActivateIfRunning = ActivateIfRunning, Browser = Browser,
            };
        }
    }

    internal sealed class PanelPage
    {
        [JsonProperty("id")] public string Id { get; set; }
        [JsonProperty("name")] public string Name { get; set; }
        [JsonProperty("slots")] public List<PanelItem> Slots { get; set; }
    }

    internal sealed class PanelConfig
    {
        public const int Schema = 2;
        public const int SlotCount = 16;
        [JsonProperty("schemaVersion")] public int SchemaVersion { get; set; }
        [JsonProperty("activePageId")] public string ActivePageId { get; set; }
        [JsonProperty("pages")] public List<PanelPage> Pages { get; set; }
        [JsonIgnore] public PanelPage ActivePage { get { return Pages.First(p => p.Id == ActivePageId); } }
        [JsonIgnore] public List<PanelItem> Slots { get { return ActivePage.Slots; } }

        public static PanelPage NewPage(string id, string name)
        {
            return new PanelPage { Id = id, Name = name,
                Slots = Enumerable.Repeat<PanelItem>(null, SlotCount).ToList() };
        }

        public static PanelConfig Empty()
        {
            return new PanelConfig { SchemaVersion = Schema, ActivePageId = "page-1",
                Pages = new List<PanelPage> { NewPage("page-1", "第 1 页") } };
        }

        internal static string UniqueId(string candidate, ISet<string> reserved)
        {
            var result = candidate;
            for (var suffix = 2; reserved.Contains(result); suffix++) result = candidate + "-" + suffix;
            reserved.Add(result);
            return result;
        }

        public static PanelConfig Normalize(PanelConfig source, IList<string> warnings = null)
        {
            if (source == null) throw new InvalidDataException("面板配置必须是对象。");
            if (source.SchemaVersion != Schema) throw new NotSupportedException("不支持的面板配置版本。");
            if (source.Pages == null || source.Pages.Count == 0 || source.Pages.Any(p => p == null || p.Slots == null))
                throw new InvalidDataException("面板 pages 必须是非空数组，每页必须包含 slots 数组。");
            var reservedPages = new HashSet<string>(source.Pages.Select(p => (p.Id ?? "").Trim()), StringComparer.Ordinal);
            var seenPages = new HashSet<string>(StringComparer.Ordinal);
            var result = new PanelConfig { SchemaVersion = Schema, Pages = new List<PanelPage>() };
            for (var pageIndex = 0; pageIndex < source.Pages.Count; pageIndex++)
            {
                var page = source.Pages[pageIndex];
                var id = (page.Id ?? "").Trim();
                if (id.Length == 0 || !seenPages.Add(id)) id = UniqueId("page-" + (pageIndex + 1), reservedPages);
                seenPages.Add(id);
                var normalizedPage = NewPage(id, string.IsNullOrWhiteSpace(page.Name) ? "第 " + (pageIndex + 1) + " 页" : page.Name.Trim());
                var reservedItems = new HashSet<string>(page.Slots.Where(i => i != null).Select(i => (i.Id ?? "").Trim()), StringComparer.Ordinal);
                var seenItems = new HashSet<string>(StringComparer.Ordinal);
                for (var index = 0; index < SlotCount; index++)
                {
                    var item = index < page.Slots.Count ? page.Slots[index] : null;
                    if (item == null) continue;
                    string reason;
                    if (!TryValidate(item, out reason))
                    {
                        if (warnings != null) warnings.Add("已忽略第 " + (pageIndex + 1) + " 页第 " + (index + 1) + " 个格子：" + reason);
                        continue;
                    }
                    var normalized = item.Clone();
                    normalized.Id = (normalized.Id ?? string.Empty).Trim();
                    if (normalized.Id.Length == 0 || !seenItems.Add(normalized.Id))
                        normalized.Id = UniqueId("slot-" + (index + 1), reservedItems);
                    seenItems.Add(normalized.Id);
                    normalized.Type = normalized.Type.Trim();
                    normalized.Target = normalized.Target.Trim();
                    normalized.Label = (normalized.Label ?? string.Empty).Trim();
                    normalized.Description = TrimOrNull(normalized.Description);
                    normalized.Arguments = TrimOrNull(normalized.Arguments);
                    normalized.WorkingDirectory = TrimOrNull(normalized.WorkingDirectory);
                    normalized.Browser = TrimOrNull(normalized.Browser);
                    if (normalized.Label.Length == 0) normalized.Label = DefaultLabel(normalized.Type, normalized.Target);
                    normalizedPage.Slots[index] = normalized;
                }
                if (page.Slots.Count != SlotCount && warnings != null) warnings.Add("第 " + (pageIndex + 1) + " 页格子数量已调整为 16 个。");
                result.Pages.Add(normalizedPage);
            }
            result.ActivePageId = result.Pages.Any(p => p.Id == source.ActivePageId) ? source.ActivePageId : result.Pages[0].Id;
            return result;
        }

        private static string TrimOrNull(string value)
        {
            var result = (value ?? string.Empty).Trim();
            return result.Length == 0 ? null : result;
        }

        public static bool TryValidate(PanelItem item, out string reason)
        {
            reason = string.Empty;
            if (item == null || !PanelItemTypes.All.Contains(item.Type))
            {
                reason = "未知动作类型";
                return false;
            }
            var target = (item.Target ?? string.Empty).Trim();
            if (target.Length == 0)
            {
                reason = "目标为空";
                return false;
            }
            if (item.Type == PanelItemTypes.Application || item.Type == PanelItemTypes.File)
            {
                if (!Path.IsPathRooted(target))
                {
                    reason = "文件路径必须是绝对路径";
                    return false;
                }
                if (item.Type == PanelItemTypes.Application)
                {
                    var extension = Path.GetExtension(target);
                    if (!string.Equals(extension, ".exe", StringComparison.OrdinalIgnoreCase) &&
                        !string.Equals(extension, ".lnk", StringComparison.OrdinalIgnoreCase))
                    {
                        reason = "软件目标必须是 EXE 或 Windows 快捷方式";
                        return false;
                    }
                }
            }
            else if (item.Type == PanelItemTypes.Folder)
            {
                if (!Path.IsPathRooted(target))
                {
                    reason = "文件夹路径必须是绝对路径";
                    return false;
                }
            }
            else
            {
                Uri uri;
                if (!Uri.TryCreate(target, UriKind.Absolute, out uri) ||
                    (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps) ||
                    string.IsNullOrWhiteSpace(uri.Host))
                {
                    reason = "网址必须是有效的 HTTP/HTTPS 地址";
                    return false;
                }
            }
            var workingDirectory = (item.WorkingDirectory ?? string.Empty).Trim();
            if (workingDirectory.Length > 0 && !Path.IsPathRooted(workingDirectory))
            {
                reason = "工作目录必须是绝对路径";
                return false;
            }
            var browser = (item.Browser ?? string.Empty).Trim();
            if (browser.Length > 0 && !Path.IsPathRooted(browser))
            {
                reason = "浏览器路径必须是绝对路径";
                return false;
            }
            return true;
        }

        public static string DefaultLabel(string type, string target)
        {
            if (type == PanelItemTypes.Url)
            {
                Uri uri;
                return Uri.TryCreate(target, UriKind.Absolute, out uri) ? uri.Host : target;
            }
            var value = (target ?? string.Empty).TrimEnd(Path.DirectorySeparatorChar,
                Path.AltDirectorySeparatorChar);
            var label = Path.GetFileNameWithoutExtension(value);
            return string.IsNullOrWhiteSpace(label) ? target : label;
        }
    }

    internal sealed class PanelStore
    {
        public string Path { get; private set; }

        public PanelStore(string path = null)
        {
            Path = path ?? AppSettings.PanelConfigFilePath;
        }

        public PanelConfig Load(IList<string> warnings = null)
        {
            var directory = System.IO.Path.GetDirectoryName(Path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            if (!File.Exists(Path))
            {
                var empty = PanelConfig.Empty();
                Save(empty, false);
                return empty;
            }
            // A read/access failure is not corrupt content and must not trigger recovery.
            var original = File.ReadAllBytes(Path);
            try
            {
                return ReadAndNormalize(original, warnings);
            }
            catch (Exception primary) when (primary is JsonException || primary is InvalidDataException)
            {
                // Keep every original byte, including valid pages alongside a bad page.
                // If preservation fails, propagate the error without replacing the source.
                PreserveInvalid(original);
                var backup = Path + ".bak";
                if (File.Exists(backup))
                {
                    PanelConfig recovered = null;
                    try { recovered = ReadAndNormalize(File.ReadAllBytes(backup), warnings); }
                    catch (Exception error) when (error is JsonException || error is InvalidDataException) { }
                    if (recovered != null)
                    {
                        if (warnings != null) warnings.Insert(0, "面板主配置损坏，已保留原文并从备份恢复：" + primary.Message);
                        SaveCore(recovered, false, original);
                        return recovered;
                    }
                }
                if (warnings != null) warnings.Add("面板配置损坏，已保留原文并恢复为空面板：" + primary.Message);
                var empty = PanelConfig.Empty();
                SaveCore(empty, false, original);
                return empty;
            }
        }

        private void PreserveInvalid(byte[] original)
        {
            var preserved = Path + ".invalid-" + Guid.NewGuid().ToString("N");
            using (var stream = new FileStream(preserved, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(original, 0, original.Length);
                stream.Flush(true);
            }
        }

        public void Save(PanelConfig config, bool createBackup = true)
        {
            SaveCore(config, createBackup, null);
        }

        private void SaveCore(PanelConfig config, bool createBackup, byte[] alreadyPreserved)
        {
            var normalized = PanelConfig.Normalize(config);
            var directory = System.IO.Path.GetDirectoryName(Path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            if (File.Exists(Path))
            {
                var existing = File.ReadAllBytes(Path);
                bool valid = true;
                // Unsupported versions deliberately escape: a stale UI may not overwrite them.
                try { ReadAndNormalize(existing, null); }
                catch (Exception error) when (error is JsonException || error is InvalidDataException)
                {
                    valid = false;
                    if (alreadyPreserved == null || !existing.SequenceEqual(alreadyPreserved)) PreserveInvalid(existing);
                }
                if (createBackup && valid)
                {
                    var temporaryBackup = Path + ".bak." + Guid.NewGuid().ToString("N") + ".tmp";
                    try
                    {
                        File.WriteAllBytes(temporaryBackup, existing);
                        if (File.Exists(Path + ".bak")) File.Replace(temporaryBackup, Path + ".bak", null);
                        else File.Move(temporaryBackup, Path + ".bak");
                    }
                    finally { if (File.Exists(temporaryBackup)) File.Delete(temporaryBackup); }
                }
            }
            var temporary = Path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary,
                    JsonConvert.SerializeObject(normalized, Formatting.Indented) + Environment.NewLine,
                    new UTF8Encoding(false));
                if (File.Exists(Path)) File.Replace(temporary, Path, null);
                else File.Move(temporary, Path);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }

        private static PanelConfig ReadAndNormalize(byte[] bytes, IList<string> warnings)
        {
            string text;
            using (var reader = new StreamReader(new MemoryStream(bytes), Encoding.UTF8, true)) text = reader.ReadToEnd();
            var root = JObject.Parse(text);
            var version = root["schemaVersion"];
            if (version == null || version.Type != JTokenType.Integer)
                throw new InvalidDataException("面板 schemaVersion 必须是整数。");
            if (!JToken.DeepEquals(version, new JValue(1)) && !JToken.DeepEquals(version, new JValue(2)))
                throw new NotSupportedException("不支持的面板配置版本：" + version);
            if ((int)version == 1)
            {
                if (!(root["slots"] is JArray)) throw new InvalidDataException("面板 slots 必须是数组。");
                var migrated = PanelConfig.Empty();
                migrated.Pages[0].Slots = root["slots"].ToObject<List<PanelItem>>();
                return PanelConfig.Normalize(migrated, warnings);
            }
            var pages = root["pages"] as JArray;
            if (pages == null || pages.Count == 0 || pages.Any(page => !(page is JObject) || !(page["slots"] is JArray)))
                throw new InvalidDataException("面板 pages 必须是非空数组，每页必须包含 slots 数组。");
            return PanelConfig.Normalize(root.ToObject<PanelConfig>(), warnings);
        }
    }
}
