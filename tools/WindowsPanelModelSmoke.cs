using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Linq;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using WGestures.App.QuickPanel;

namespace WGestures.App
{
    internal static class AppSettings
    {
        public static string PanelConfigFilePath { get; set; }
    }
}

internal static class WindowsPanelModelSmoke
{
    private static void Assert(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    public static int Main(string[] args)
    {
        if (args.Length == 3 && args[0] == "--update-worker")
        {
            var workerStore = new PanelStore(args[1]);
            for (var i = 0; i < int.Parse(args[2]); i++) workerStore.Update(config =>
            {
                Thread.Sleep(5);
                var id = "worker-" + Guid.NewGuid().ToString("N");
                config.Pages.Add(PanelConfig.NewPage(id, id));
            });
            return 0;
        }
        var directory = args.Length == 1 ? args[0] : Path.Combine(
            Path.GetTempPath(), "crossgestures-panel-model-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        try
        {
            var empty = PanelConfig.Empty();
            Assert(empty.SchemaVersion == 2 && empty.Pages.Count == 1 && empty.ActivePageId == "page-1", "schema version must be 2 with one active page");
            Assert(empty.Slots.Count == 16, "panel must contain exactly 16 slots");

            string reason;
            Assert(PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.Url, Target = "https://example.com/path" }, out reason),
                "HTTPS URL should be valid");
            Assert(!PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.Url, Target = "file:///tmp/demo" }, out reason),
                "non-HTTP URL must be rejected");
            Assert(!PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.File, Target = "relative.txt" }, out reason),
                "relative file must be rejected");
            Assert(PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.Application, Target = @"C:\Windows\notepad.exe" }, out reason),
                "absolute application path should be valid");
            Assert(!PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.Application, Target = @"C:\Windows\readme.txt" }, out reason),
                "application must be an EXE or shortcut");
            Assert(PanelConfig.TryValidate(new PanelItem {
                Type = PanelItemTypes.Folder, Target = @"C:\Windows" }, out reason),
                "absolute folder path should be valid");
            var advanced = new PanelItem {
                Id = "advanced", Label = "Notepad", Type = PanelItemTypes.Application,
                Target = @"C:\Windows\notepad.exe", Arguments = "readme.txt",
                WorkingDirectory = @"C:\Windows", RunAsAdministrator = true,
                ActivateIfRunning = true, Description = "Editor" };
            Assert(PanelConfig.TryValidate(advanced, out reason),
                "advanced application options should be valid");
            var advancedCopy = advanced.Clone();
            Assert(advancedCopy.Arguments == "readme.txt" &&
                   advancedCopy.WorkingDirectory == @"C:\Windows" &&
                   advancedCopy.RunAsAdministrator && advancedCopy.ActivateIfRunning,
                "advanced options must survive cloning");
            CommandCases(directory);

            var oversized = PanelConfig.Empty();
            oversized.Slots.Add(new PanelItem {
                Id = "overflow", Type = PanelItemTypes.Url, Target = "https://example.com" });
            var warnings = new List<string>();
            Assert(PanelConfig.Normalize(oversized, warnings).Slots.Count == 16,
                "oversized panel must be truncated to 16 slots");
            Assert(warnings.Count == 1, "slot correction should be reported");

            var path = Path.Combine(directory, "panel-v1.json");
            var store = new PanelStore(path);
            store.Save(empty, false);
            var changed = PanelConfig.Empty();
            changed.Slots[0] = new PanelItem {
                Id = "web", Label = "Example", Type = PanelItemTypes.Url,
                Target = "https://example.com" };
            store.Save(changed);
            Assert(File.Exists(path + ".bak"), "valid previous config must be backed up");
            File.WriteAllText(path, "{broken", Encoding.UTF8);
            warnings.Clear();
            var recovered = store.Load(warnings);
            Assert(recovered.Slots[0] == null, "load must recover the last valid backup");
            Assert(warnings.Count > 0, "backup recovery must report a warning");

            var legacy = new JObject { ["schemaVersion"] = 1, ["slots"] = JArray.FromObject(changed.Slots) }.ToString();
            File.WriteAllText(path, legacy, Encoding.UTF8);
            var migrated = store.Load();
            Assert(migrated.Pages.Count == 1 && migrated.Slots[0].Id == "web", "legacy slots must migrate without loss");
            Assert(File.ReadAllText(path) == legacy, "reading legacy configuration must not rewrite it");
            store.Save(migrated);
            var serialized = JObject.Parse(File.ReadAllText(path));
            Assert((int)serialized["schemaVersion"] == 2 && serialized["slots"] == null && serialized["pages"] is JArray,
                "saving must produce only the v2 page layout");

            var collisions = PanelConfig.Empty();
            collisions.Pages = new List<PanelPage> {
                PanelConfig.NewPage(null, null), PanelConfig.NewPage("page-1", "second"),
                PanelConfig.NewPage("page-1", "third"), PanelConfig.NewPage("page-3", "fourth") };
            collisions.ActivePageId = "missing";
            var itemIds = new[] { null, "slot-1", "slot-1", "slot-3" };
            for (var i = 0; i < itemIds.Length; i++) collisions.Pages[0].Slots[i] = new PanelItem {
                Id = itemIds[i], Type = PanelItemTypes.Url, Target = "https://example.com/" + i };
            var repaired = PanelConfig.Normalize(collisions);
            Assert(repaired.Pages.Select(page => page.Id).SequenceEqual(new[] { "page-1-2", "page-1", "page-3-2", "page-3" }),
                "page repairs must reserve IDs belonging to later pages");
            Assert(repaired.Slots.Take(4).Select(item => item.Id).SequenceEqual(new[] { "slot-1-2", "slot-1", "slot-3-2", "slot-3" }),
                "item repairs must reserve IDs belonging to later slots");
            Assert(JsonConvert.SerializeObject(repaired) == JsonConvert.SerializeObject(PanelConfig.Normalize(repaired)),
                "ID repairs must be stable on repeated normalization");
            for (var i = 0; i < 100; i++) repaired.Pages.Add(PanelConfig.NewPage("extra-" + i, "Page " + i));
            repaired.ActivePageId = "extra-99";
            store.Save(repaired);
            var reopened = new PanelStore(path).Load();
            Assert(reopened.Pages.Count == 104 && reopened.ActivePageId == "extra-99", "all pages and the active page must survive reload");
            Assert(reopened.Pages[0].Slots[0].Target == "https://example.com/0", "switching active pages must preserve other pages");
            var invalid = PanelConfig.Empty(); invalid.Pages.Add(null);
            bool rejectedPage = false;
            try { PanelConfig.Normalize(invalid); } catch (InvalidDataException) { rejectedPage = true; }
            Assert(rejectedPage, "an invalid page must reject the whole document instead of being dropped");

            var brokenPages = new JObject { ["schemaVersion"] = 2, ["activePageId"] = "page-1",
                ["pages"] = new JArray(JObject.FromObject(repaired.Pages[0]),
                    new JObject { ["id"] = "broken-page", ["name"] = "Must not erase other pages", ["slots"] = "invalid" }) }.ToString();
            File.WriteAllText(path, brokenPages, new UTF8Encoding(true));
            var brokenBytes = File.ReadAllBytes(path);
            var archivesBefore = Directory.GetFiles(directory, "panel-v1.json.invalid-*").Length;
            store.Load();
            var archives = Directory.GetFiles(directory, "panel-v1.json.invalid-*");
            Assert(archives.Length == archivesBefore + 1 && archives.Any(file => File.ReadAllBytes(file).SequenceEqual(brokenBytes)),
                "recovery must preserve all original bytes, including valid pages and the BOM");
            File.WriteAllText(path, brokenPages, new UTF8Encoding(false));
            brokenBytes = File.ReadAllBytes(path);
            store.Save(empty, false);
            archives = Directory.GetFiles(directory, "panel-v1.json.invalid-*");
            Assert(archives.Length == archivesBefore + 2 && archives.Any(file => File.ReadAllBytes(file).SequenceEqual(brokenBytes)),
                "saving over malformed existing content must first preserve the exact original");
            // Sharing violations are I/O failures, not permission to reset a document.
            store.Save(repaired, false);
            var lockedBytes = File.ReadAllBytes(path);
            bool rejectedRead = false;
            using (var locked = new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                try { store.Load(); } catch (IOException) { rejectedRead = true; }
            }
            Assert(rejectedRead && File.ReadAllBytes(path).SequenceEqual(lockedBytes), "a read failure must not recover or replace the configuration");

            var unknown = "{\"schemaVersion\":999,\"slots\":[]}";
            File.WriteAllText(path, unknown, Encoding.UTF8);
            var futureBytes = File.ReadAllBytes(path);
            bool rejectedFuture = false;
            try { store.Load(); } catch (NotSupportedException) { rejectedFuture = true; }
            Assert(rejectedFuture && futureBytes.SequenceEqual(File.ReadAllBytes(path)), "future schema must not recover from backup or be overwritten on load");
            rejectedFuture = false;
            try { store.Save(empty, false); } catch (NotSupportedException) { rejectedFuture = true; }
            Assert(rejectedFuture && futureBytes.SequenceEqual(File.ReadAllBytes(path)), "a stale UI must not overwrite future schema on save");

            TransferCases(directory);
            Console.WriteLine("Windows panel model checks passed.");
            return 0;
        }
        finally
        {
            try { Directory.Delete(directory, true); } catch { }
        }
    }
    private static void CommandCases(string directory)
    {
        string reason;
        var item = new PanelItem { Type = PanelItemTypes.Command, Target = "  Write-Output {file}\n",
            CommandFile = @"C:\资料\space ' & % ! $.txt", WorkingDirectory = @"C:\工作目录", KeepTerminalOpen = false };
        Assert(PanelConfig.TryValidate(item, out reason), "command validation failed: " + reason);
        Assert(item.Clone().CommandFile == item.CommandFile && !item.Clone().KeepTerminalOpen, "command clone lost file or false option");
        var config = PanelConfig.Empty(); config.Slots[0] = item;
        var normalized = PanelConfig.Normalize(config).Slots[0];
        Assert(normalized.Target == item.Target && normalized.CommandFile == item.CommandFile &&
            normalized.WorkingDirectory == item.WorkingDirectory && !normalized.KeepTerminalOpen && normalized.Label == "运行命令",
            "command normalization changed raw fields or defaults");
        foreach(var template in new[]{"Write-Output {file}","Write-Output prefix{file}"}) {
            var editable = PanelConfig.Empty(); editable.Slots[0] = new PanelItem { Type = PanelItemTypes.Command, Target = template };
            Assert(PanelConfig.Normalize(editable).Slots[0] != null,"A template needing correction was discarded while loading");
        }
        foreach(var invalid in new[] { "", "  ", "Write-Output \0" }) {
            var changed = item.Clone(); changed.Target = invalid;
            Assert(!PanelConfig.TryValidate(changed, out reason), "invalid command accepted");
        }
        foreach(var invalid in new[] { "relative.txt", @"C:relative.txt", @"\rooted-but-relative.txt", "bad\0file" }) {
            var changed = item.Clone(); changed.CommandFile = invalid;
            Assert(!PanelConfig.TryValidate(changed, out reason), "invalid command file accepted");
            changed = item.Clone(); changed.WorkingDirectory = invalid;
            Assert(!PanelConfig.TryValidate(changed, out reason), "invalid command working directory accepted");
        }
        var defaulted = JsonConvert.DeserializeObject<PanelItem>("{\"type\":\"command\",\"target\":\"Get-Date\"}");
        Assert(defaulted.KeepTerminalOpen, "missing terminal option must default true");
        foreach(var invalid in new[] { "null", "3", "\"false\"", "{}" }) {
            var fallback = JsonConvert.DeserializeObject<PanelItem>("{\"type\":\"command\",\"target\":\"Get-Date\",\"keepTerminalOpen\":" + invalid + "}");
            Assert(fallback.KeepTerminalOpen, "invalid terminal option must default true");
        }
        var store = new PanelStore(Path.Combine(directory, "command.json")); store.Save(config, false);
        var saved = store.Load().Slots[0];
        Assert(saved.Target == item.Target && saved.CommandFile == item.CommandFile && !saved.KeepTerminalOpen,
            "command persistence lost exact fields");
        config = store.Load(); config.Pages.Add(PanelConfig.NewPage("command-page", "Command"));
        var source = PanelTransfer.Capture(config, "page-1", 0); var target = PanelTransfer.Capture(config, "command-page", 1);
        PanelTransfer.Paste(config, source, target, false);
        Assert(SameFields(config.Pages[1].Slots[1], saved), "command copy lost fields");
        source = PanelTransfer.Capture(config, "command-page", 1); target = PanelTransfer.Capture(config, "page-1", 2);
        PanelTransfer.Paste(config, source, target, true);
        Assert(config.Pages[1].Slots[1] == null && SameFields(config.Slots[2], saved), "command cut lost fields");
    }

    private static bool SameFields(PanelItem left, PanelItem right)
    {
        var a = JObject.FromObject(left); var b = JObject.FromObject(right);
        a.Remove("id"); b.Remove("id"); return JToken.DeepEquals(a, b);
    }

    private static void TransferCases(string directory)
    {
        var path = Path.Combine(directory, "transfer.json");
        var store = new PanelStore(path);
        var config = PanelConfig.Empty();
        config.Pages.Add(PanelConfig.NewPage("page-2", "Second"));
        var original = new PanelItem { Id = "original", Type = PanelItemTypes.Application,
            Label = "全部属性", Target = @"C:\Windows\notepad.exe", Description = "Description",
            Arguments = "--value \"含空格\"", WorkingDirectory = @"C:\Windows",
            RunAsAdministrator = true, ActivateIfRunning = true, Browser = @"C:\browser.exe" };
        config.Slots[0] = original.Clone();
        config.Slots[1] = new PanelItem { Id = "other", Label = "Other", Type = PanelItemTypes.Url, Target = "https://example.com" };
        store.Save(config);
        var source = PanelTransfer.Capture(config, "page-1", 0);
        var target = PanelTransfer.Capture(config, "page-1", 3);
        config = store.Update(latest => PanelTransfer.MoveOrSwap(latest, source, target));
        Assert(config.Slots[0] == null && SameFields(config.Slots[3], original), "internal move lost fields or source clearing");
        source = PanelTransfer.Capture(config, "page-1", 3); target = PanelTransfer.Capture(config, "page-1", 1);
        config = store.Update(latest => PanelTransfer.MoveOrSwap(latest, source, target));
        Assert(config.Slots[3].Id == "other" && config.Slots[1].Id == "original", "occupied drop did not swap complete items");
        source = PanelTransfer.Capture(config, "page-1", 1);
        var unchanged = File.ReadAllBytes(path);
        store.Update(latest => PanelTransfer.MoveOrSwap(latest, source, source));
        Assert(unchanged.SequenceEqual(File.ReadAllBytes(path)), "same-position drag wrote configuration");
        target = PanelTransfer.Capture(config, "page-2", 0);
        config = store.Update(latest => PanelTransfer.Paste(latest, source, target, false));
        var firstCopy = config.Pages[1].Slots[0];
        Assert(firstCopy.Id != original.Id && SameFields(firstCopy, original), "copy did not create a new identity with all original fields");
        target = PanelTransfer.Capture(config, "page-2", 1);
        config = store.Update(latest => PanelTransfer.Paste(latest, source, target, false));
        Assert(config.Pages[1].Slots[1].Id != firstCopy.Id && SameFields(config.Pages[1].Slots[1], original), "repeated copy paste reused an identity or lost fields");
        config = store.Update(latest => { latest.Pages[0].Slots[1] = null; });
        target = PanelTransfer.Capture(config, "page-2", 2);
        config = store.Update(latest => PanelTransfer.Paste(latest, source, target, false));
        Assert(SameFields(config.Pages[1].Slots[2], original), "copy snapshot was invalidated when its source was deleted");
        source = PanelTransfer.Capture(config, "page-2", 0); target = PanelTransfer.Capture(config, "page-1", 2);
        unchanged = File.ReadAllBytes(path);
        bool saveRejected = false;
        using (var locked = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            try { store.Update(latest => PanelTransfer.Paste(latest, source, target, true)); }
            catch (IOException) { saveRejected = true; }
            catch (UnauthorizedAccessException) { saveRejected = true; }
        }
        Assert(saveRejected && unchanged.SequenceEqual(File.ReadAllBytes(path)), "failed cut/paste save lost or changed the source item");
        config = store.Update(latest => PanelTransfer.Paste(latest, source, target, true));
        Assert(config.Pages[1].Slots[0] == null && SameFields(config.Pages[0].Slots[2], original), "cross-page cut was not applied atomically");
        source = PanelTransfer.Capture(config, "page-1", 2); target = PanelTransfer.Capture(config, "page-2", 0);
        config = store.Update(latest => { latest.Pages[0].Slots[2].Description = "Concurrent edit"; });
        unchanged = File.ReadAllBytes(path);
        bool staleRejected = false;
        try { store.Update(latest => PanelTransfer.Paste(latest, source, target, true)); }
        catch (InvalidOperationException) { staleRejected = true; }
        Assert(staleRejected && unchanged.SequenceEqual(File.ReadAllBytes(path)), "stale cut overwrote a changed source");
        source = PanelTransfer.Capture(config, "page-1", 2); target = PanelTransfer.Capture(config, "page-2", 0);
        config = store.Update(latest => { latest.Pages[1].Slots[0] = original.Clone(); });
        unchanged = File.ReadAllBytes(path); staleRejected = false;
        try { store.Update(latest => PanelTransfer.Paste(latest, source, target, true)); }
        catch (InvalidOperationException) { staleRejected = true; }
        Assert(staleRejected && unchanged.SequenceEqual(File.ReadAllBytes(path)), "paste overwrote a target changed after confirmation");
        source = PanelTransfer.Capture(config, "page-1", 2);
        unchanged = File.ReadAllBytes(path);
        store.Update(latest => PanelTransfer.Paste(latest, source, source, true));
        Assert(unchanged.SequenceEqual(File.ReadAllBytes(path)), "cut/paste onto itself wrote configuration");
        var countBefore = store.Load().Pages.Count;
        var executable = Assembly.GetExecutingAssembly().Location;
        var arguments = "--update-worker \"" + path + "\" 20";
        using (var first = Process.Start(new ProcessStartInfo(executable, arguments) { UseShellExecute = false, CreateNoWindow = true }))
        using (var second = Process.Start(new ProcessStartInfo(executable, arguments) { UseShellExecute = false, CreateNoWindow = true }))
        {
            Assert(first.WaitForExit(15000) && second.WaitForExit(15000) && first.ExitCode == 0 && second.ExitCode == 0,
                "cross-process transaction workers failed");
        }
        Assert(store.Load().Pages.Count == countBefore + 40, "cross-process read-modify-write lost a writer's page");
    }

}
