using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Diagnostics;
using System.Threading;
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
        public const string Command = "command";

        public static readonly string[] All = { Application, File, Folder, Url, Command };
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

        [JsonProperty("commandFile", NullValueHandling = NullValueHandling.Ignore)]
        public string CommandFile { get; set; }

        [JsonProperty("keepTerminalOpen")]
        [JsonConverter(typeof(PanelKeepTerminalOpenConverter))]
        public bool KeepTerminalOpen { get; set; } = true;

        public bool ShouldSerializeKeepTerminalOpen() { return Type == PanelItemTypes.Command; }

        public PanelItem Clone()
        {
            return new PanelItem
            {
                Id = Id, Label = Label, Type = Type, Target = Target,
                Description = Description, Arguments = Arguments,
                WorkingDirectory = WorkingDirectory,
                RunAsAdministrator = RunAsAdministrator,
                ActivateIfRunning = ActivateIfRunning, Browser = Browser,
                CommandFile = CommandFile, KeepTerminalOpen = KeepTerminalOpen,
            };
        }
    }

    internal sealed class PanelSlotSnapshot
    {
        internal readonly string PageId;
        internal readonly int Index;
        internal readonly PanelItem Item;
        internal PanelSlotSnapshot(string pageId, int index, PanelItem item)
        { PageId = pageId; Index = index; Item = item == null ? null : item.Clone(); }
        internal bool SameLocation(PanelSlotSnapshot other)
        { return other != null && PageId == other.PageId && Index == other.Index; }
    }

    internal static class PanelTransfer
    {
        internal static PanelPage Page(PanelConfig config, string pageId)
        {
            var page = config.Pages.FirstOrDefault(p => p.Id == pageId);
            if (page == null) throw new InvalidOperationException("页面已被删除，请重新打开面板。");
            return page;
        }
        internal static PanelSlotSnapshot Capture(PanelConfig config, string pageId, int index)
        {
            if (index < 0 || index >= PanelConfig.SlotCount) throw new ArgumentOutOfRangeException("index");
            return new PanelSlotSnapshot(pageId, index, Page(config, pageId).Slots[index]);
        }
        internal static void Check(PanelConfig config, PanelSlotSnapshot expected)
        {
            var actual = Capture(config, expected.PageId, expected.Index);
            if (JsonConvert.SerializeObject(actual.Item) != JsonConvert.SerializeObject(expected.Item))
                throw new InvalidOperationException("快捷项已被修改，请重新选择后操作。");
        }
        internal static bool MoveOrSwap(PanelConfig config, PanelSlotSnapshot source, PanelSlotSnapshot target)
        {
            if (source.SameLocation(target)) return false;
            if (source.PageId != target.PageId || source.Item == null)
                throw new InvalidOperationException("拖动仅支持当前页内的快捷项。");
            Check(config, source); Check(config, target);
            var slots = Page(config, source.PageId).Slots;
            var item = slots[source.Index]; slots[source.Index] = slots[target.Index]; slots[target.Index] = item;
            config.ActivePageId = target.PageId;
            return true;
        }
        internal static bool Paste(PanelConfig config, PanelSlotSnapshot source, PanelSlotSnapshot target, bool cut)
        {
            if (source == null || source.Item == null) return false;
            if (cut && source.SameLocation(target)) return false;
            Check(config, target);
            if (cut) Check(config, source);
            var result = source.Item.Clone();
            var targetPage = Page(config, target.PageId);
            // A copy is a new item. Moving across pages also avoids any local ID collision.
            if (!cut || targetPage.Slots.Where((item, index) => index != target.Index && !(cut && source.PageId == target.PageId && index == source.Index) && item != null)
                .Any(item => item.Id == result.Id)) result.Id = Guid.NewGuid().ToString("N");
            if (cut) Page(config, source.PageId).Slots[source.Index] = null;
            targetPage.Slots[target.Index] = result;
            config.ActivePageId = target.PageId;
            return true;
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
                    if (normalized.Type != PanelItemTypes.Command) normalized.Target = normalized.Target.Trim();
                    normalized.Label = (normalized.Label ?? string.Empty).Trim();
                    normalized.Description = TrimOrNull(normalized.Description);
                    normalized.Arguments = TrimOrNull(normalized.Arguments);
                    if (normalized.Type != PanelItemTypes.Command) normalized.WorkingDirectory = TrimOrNull(normalized.WorkingDirectory);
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
            if (item.Type == PanelItemTypes.Command)
            {
                if (target.IndexOf('\0') >= 0)
                { reason = "命令不能包含空字符"; return false; }
                var commandFile = item.CommandFile ?? string.Empty;
                if (commandFile.IndexOf('\0') >= 0 || (commandFile.Length > 0 && !PanelCommand.IsAbsolutePath(commandFile)))
                { reason = "命令文件必须是绝对路径"; return false; }
            }
            else if (item.Type == PanelItemTypes.Application || item.Type == PanelItemTypes.File)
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
            var workingDirectory = item.WorkingDirectory ?? string.Empty;
            if (item.Type != PanelItemTypes.Command) workingDirectory = workingDirectory.Trim();
            if (workingDirectory.IndexOf('\0') >= 0 || (workingDirectory.Length > 0 &&
                !(item.Type == PanelItemTypes.Command ? PanelCommand.IsAbsolutePath(workingDirectory) : Path.IsPathRooted(workingDirectory))))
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
            if (type == PanelItemTypes.Command) return "运行命令";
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

    internal sealed class PanelKeepTerminalOpenConverter : JsonConverter
    {
        public override bool CanConvert(Type type) { return type == typeof(bool); }
        public override object ReadJson(JsonReader reader, Type type, object existing, JsonSerializer serializer)
        {
            if (reader.TokenType == JsonToken.Boolean) return (bool)reader.Value;
            reader.Skip(); return true;
        }
        public override void WriteJson(JsonWriter writer, object value, JsonSerializer serializer)
        { writer.WriteValue((bool)value); }
    }

    internal static class PanelCommand
    {
        private const string Placeholder = "{file}";
        private static char QuoteKind(char value)
        {
            if (value == '\'' || (value >= '\u2018' && value <= '\u201b')) return '\'';
            if (value == '"' || (value >= '\u201c' && value <= '\u201e')) return '"';
            return '\0';
        }
        internal static string QuoteFile(string value)
        {
            var result = new StringBuilder("'");
            foreach (char c in value)
            {
                result.Append(c);
                // PowerShell recognizes curly/low/reversed single quotes too.
                // Double the original character; never alter the filename.
                if (QuoteKind(c) == '\'') result.Append(c);
            }
            return result.Append('\'').ToString();
        }
        internal static bool IsAbsolutePath(string value)
        {
            if (value.Length >= 3 && ((value[0] >= 'A' && value[0] <= 'Z') || (value[0] >= 'a' && value[0] <= 'z')) &&
                value[1] == ':' && (value[2] == '\\' || value[2] == '/')) return true;
            if (!value.StartsWith("\\\\", StringComparison.Ordinal)) return false;
            var parts = value.Substring(2).Split(new[] { '\\', '/' }, StringSplitOptions.None);
            return parts.Length >= 2 && parts[0].Length > 0 && parts[1].Length > 0;
        }

        private static bool Boundary(char value)
        { return char.IsWhiteSpace(value) || ";|&<>()".IndexOf(value) >= 0; }

        // Only a whole argument token is substituted. User-written PowerShell
        // remains shell syntax; the selected file is always one literal value.
        internal static bool TryExpand(string template, string file, out string command, out string reason)
        {
            command = template; reason = string.Empty;
            if (string.IsNullOrEmpty(file))
            {
                if (template.IndexOf(Placeholder, StringComparison.Ordinal) >= 0)
                { reason = "请先选择文件"; return false; }
                return true;
            }
            var result = new StringBuilder();
            char quote = '\0'; bool lineComment = false; int blockComment = 0; bool replaced = false, trailingEscape = false;
            for (int i = 0; i < template.Length; i++)
            {
                bool marker = i + Placeholder.Length <= template.Length &&
                    string.CompareOrdinal(template, i, Placeholder, 0, Placeholder.Length) == 0;
                if (marker)
                {
                    if (quote != '\0' || lineComment || blockComment > 0 ||
                        (i > 0 && !Boundary(template[i - 1])) ||
                        (i + Placeholder.Length < template.Length && !Boundary(template[i + Placeholder.Length])))
                    { reason = "请把 {file} 单独作为一个参数填写，不要嵌入文字或引号内。"; return false; }
                    result.Append(QuoteFile(file)); i += Placeholder.Length - 1; replaced = true; continue;
                }
                char c = template[i];
                if (lineComment)
                { result.Append(c); if (c == '\n' || c == '\r') lineComment = false; continue; }
                if (blockComment > 0)
                {
                    if (c == '<' && i + 1 < template.Length && template[i + 1] == '#')
                    { blockComment++; result.Append("<#"); i++; }
                    else if (c == '#' && i + 1 < template.Length && template[i + 1] == '>')
                    { blockComment--; result.Append("#>"); i++; }
                    else result.Append(c);
                    continue;
                }
                if (quote != '\0')
                {
                    result.Append(c);
                    if (quote == '"' && c == '`' && i + 1 < template.Length)
                    {
                        if (template[i + 1] == '{' && template.Substring(i + 1).StartsWith(Placeholder, StringComparison.Ordinal))
                        { reason = "请把 {file} 单独作为一个参数填写，不要转义占位符。"; return false; }
                        result.Append(template[++i]);
                    }
                    else if (QuoteKind(c) == quote)
                    {
                        if (quote == '\'' && i + 1 < template.Length && QuoteKind(template[i + 1]) == '\'') result.Append(template[++i]);
                        else quote = '\0';
                    }
                    continue;
                }
                if (c == '<' && i + 1 < template.Length && template[i + 1] == '#')
                { blockComment++; result.Append("<#"); i++; continue; }
                if (c == '#') { lineComment = true; result.Append(c); continue; }
                if (c == '`' && i + 1 < template.Length)
                {
                    if (template.Substring(i + 1).StartsWith(Placeholder, StringComparison.Ordinal))
                    { reason = "请把 {file} 单独作为一个参数填写，不要转义占位符。"; return false; }
                    result.Append(c).Append(template[++i]); continue;
                }
                if (c == '`') trailingEscape = true;
                if (QuoteKind(c) != '\0')
                {
                    int end = i + Placeholder.Length + 1;
                    bool quotedMarker = end < template.Length && QuoteKind(template[end]) == QuoteKind(c) &&
                        string.CompareOrdinal(template, i + 1, Placeholder, 0, Placeholder.Length) == 0;
                    if (quotedMarker && (i == 0 || Boundary(template[i - 1])) &&
                        (end + 1 == template.Length || Boundary(template[end + 1])))
                    { result.Append(QuoteFile(file)); i = end; replaced = true; continue; }
                    quote = QuoteKind(c);
                }
                result.Append(c);
            }
            command = result.ToString();
            if (!replaced)
            {
                if (quote != '\0' || lineComment || blockComment > 0 || trailingEscape)
                { reason = "无法在命令末尾追加文件，请用独立的 {file} 指定文件位置。"; return false; }
                command += " " + QuoteFile(file);
            }
            return true;
        }

        internal static ProcessStartInfo CreateStartInfo(PanelItem item)
        {
            string reason = string.Empty;
            if (item.Type != PanelItemTypes.Command || !PanelConfig.TryValidate(item, out reason))
                throw new InvalidDataException(item.Type == PanelItemTypes.Command ? reason : "不是运行命令动作。");
            var file = item.CommandFile ?? string.Empty;
            if (file.Length > 0 && !File.Exists(file)) throw new FileNotFoundException("命令文件不存在", file);
            string command;
            if (!TryExpand(item.Target, file, out command, out reason)) throw new InvalidDataException(reason);
            var directory = item.WorkingDirectory ?? string.Empty;
            if (directory.Length == 0) directory = file.Length > 0 ? Path.GetDirectoryName(file)
                : Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!Directory.Exists(directory)) throw new DirectoryNotFoundException("工作目录不存在：" + directory);
            var shell = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),
                "WindowsPowerShell", "v1.0", "powershell.exe");
            if (!File.Exists(shell)) throw new FileNotFoundException("找不到 Windows PowerShell", shell);
            return new ProcessStartInfo(shell)
            {
                UseShellExecute = false, CreateNoWindow = false, WorkingDirectory = directory,
                Arguments = "-NoLogo -NoProfile " + (item.KeepTerminalOpen ? "-NoExit " : string.Empty) +
                    "-EncodedCommand " + Convert.ToBase64String(Encoding.Unicode.GetBytes(command)),
            };
        }
    }

    internal sealed class PanelStore
    {
        public string Path { get; private set; }

        public PanelStore(string path = null)
        {
            Path = path ?? AppSettings.PanelConfigFilePath;
        }

        private FileStream AcquireLock()
        {
            var directory = System.IO.Path.GetDirectoryName(Path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            var wait = Stopwatch.StartNew();
            while (true)
            {
                try { return new FileStream(Path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
                catch (IOException)
                {
                    if (wait.ElapsedMilliseconds >= 3000) throw new IOException("面板配置正在被其他进程修改，请稍后重试。");
                    Thread.Sleep(20);
                }
            }
        }

        public PanelConfig Update(Func<PanelConfig, bool> update)
        {
            if (update == null) throw new ArgumentNullException("update");
            using (AcquireLock())
            {
                var latest = LoadCore(null);
                if (update(latest)) SaveCore(latest, true, null);
                return latest;
            }
        }

        public PanelConfig Update(Action<PanelConfig> update)
        {
            if (update == null) throw new ArgumentNullException("update");
            return Update(config => { update(config); return true; });
        }

        public PanelConfig Load(IList<string> warnings = null)
        {
            using (AcquireLock()) return LoadCore(warnings);
        }

        private PanelConfig LoadCore(IList<string> warnings)
        {
            var directory = System.IO.Path.GetDirectoryName(Path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);
            if (!File.Exists(Path))
            {
                var empty = PanelConfig.Empty();
                SaveCore(empty, false, null);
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
            using (AcquireLock()) SaveCore(config, createBackup, null);
        }

        internal byte[] ReadForFullBackup()
        {
            using (AcquireLock())
            {
                var source = File.Exists(Path) ? Path : Path + ".bak";
                if (!File.Exists(source))
                    return Encoding.UTF8.GetBytes(JsonConvert.SerializeObject(PanelConfig.Empty()));
                var bytes = File.ReadAllBytes(source);
                ParseBackup(bytes);
                return bytes;
            }
        }

        internal static PanelConfig ParseBackup(byte[] bytes)
        {
            var warnings = new List<string>();
            var panel = ReadAndNormalize(bytes, warnings);
            if (warnings.Count != 0) throw new InvalidDataException(String.Join(Environment.NewLine, warnings));
            return panel;
        }

        internal void RestoreWith(PanelConfig panel, Action restoreSettings)
        {
            using (AcquireLock())
            {
                var previous = File.Exists(Path) ? File.ReadAllBytes(Path) : null;
                var backup = File.Exists(Path + ".bak") ? File.ReadAllBytes(Path + ".bak") : null;
                try
                {
                    SaveCore(panel, true, null);
                    restoreSettings();
                }
                catch
                {
                    RestoreFile(Path, previous);
                    RestoreFile(Path + ".bak", backup);
                    throw;
                }
            }
        }

        internal static void RestoreFile(string path, byte[] previous)
        {
            if (previous == null) { File.Delete(path); return; }
            if (File.Exists(path) && File.ReadAllBytes(path).SequenceEqual(previous)) return;
            var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllBytes(temporary, previous);
                if (File.Exists(path)) File.Replace(temporary, path, null);
                else File.Move(temporary, path);
            }
            finally { File.Delete(temporary); }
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
