using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using WGestures.Common.Config.Impl;
using WGestures.Common.OsSpecific.Windows;
using WGestures.Core;
using WGestures.Core.Impl.Windows;
using WGestures.Core.Persistence.Impl;
using WGestures.Core.Persistence.Impl.Windows;
using WGestures.View.Impl.Windows;

internal static class WindowsSharedSettingsSmoke
{
    private static object service;
    private static Type serviceType;
    private static string output;
    private static int result = 1;
    private static object Call(string name, params object[] args)
    {
        try { return serviceType.GetMethod(name).Invoke(service, args); }
        catch (TargetInvocationException error) { System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(error.InnerException).Throw(); throw; }
    }
    private static JObject Snapshot() { return (JObject)Call("Snapshot"); }
    private static JObject Change(string method, JObject parameters)
    {
        parameters["revision"] = Snapshot()["revision"];
        return (JObject)((JObject)Call("Mutate", method, parameters))["snapshot"];
    }
    private static void Check(bool value, string message) { if (!value) throw new Exception(message); }

    [STAThread]
    private static int Main(string[] args)
    {
        output = Path.GetFullPath(args[0]); Directory.CreateDirectory(output);
        var data = Path.Combine(output, "data"); Directory.CreateDirectory(data);
        Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY", data);
        Environment.SetEnvironmentVariable("CROSSGESTURES_SKIP_AUTOSTART", "1");
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        var applicationPath = Path.Combine(Application.StartupPath, "CrossGestures.exe");
        if (!File.Exists(applicationPath)) applicationPath = Path.Combine(Application.StartupPath, "WGestures.exe");
        var app = Assembly.LoadFrom(applicationPath);
        VerifyBrandingResources(app);
        var configPath = Path.Combine(data, "config.plist");
        var gesturesPath = Path.Combine(data, "gestures.wg2");
        File.Copy(Path.Combine(Application.StartupPath, "defaults", "config.plist"), configPath, true);
        File.Copy(Path.Combine(Application.StartupPath, "defaults", "gestures.wg2"), gesturesPath, true);
        var config = new PlistConfig(configPath);
        config.Set("PauseResumeHotKey", new byte[0]); config.Save();
        var store = new JsonGestureIntentStore(gesturesPath, "3");
        var tracker = new Win32MousePathTracker2 { TriggerButton = GestureTriggerButton.Right, StayTimeoutMillis = 500, InitialStayTimeoutMillis = 150 };
        var parser = new GestureParser(tracker, new Win32GestrueIntentFinder(store)) { Enable8DirGesture = true };
        var view = new CanvasWindowGestureView(parser);
        var hotkeys = new GlobalHotKeyManager();
        var controllerType = app.GetType("WGestures.App.Gui.Windows.SettingsFormController", true);
        var previousLegacy = Environment.GetEnvironmentVariable("CROSSGESTURES_LEGACY_SETTINGS");
        Environment.SetEnvironmentVariable("CROSSGESTURES_LEGACY_SETTINGS", "1");
        var controller = Activator.CreateInstance(controllerType, new object[] { config, parser, tracker, store, view, hotkeys });
        Environment.SetEnvironmentVariable("CROSSGESTURES_LEGACY_SETTINGS", previousLegacy);
        serviceType = app.GetType("WGestures.App.Gui.Windows.SharedSettingsService", true);
        service = Activator.CreateInstance(serviceType, new object[] { controller });
        var form = (Form)controllerType.GetField("_form", BindingFlags.NonPublic | BindingFlags.Instance).GetValue(controller);
        try
        {
            Check(form.GetType().Name == "SharedSettingsForm", "Settings must always use the shared host, including the old legacy environment variable");
            Check(!(bool)Snapshot()["capabilities"]["legacy"], "Old settings entry is still advertised");
            Check(((JArray)Snapshot()["profiles"][0]["gestures"]).Count == 4, "Default gestures missing");
            Check((string)Snapshot()["settings"]["panel-skin"] == "system", "Old preferences must follow the system");
            Check(((JArray)Snapshot()["capabilities"]["panelSkins"]).Count == 7, "Skin choices missing");
            Check((bool)Snapshot()["settings"]["ctrl-panel-enabled"], "Ctrl panel fallback must default on");
            Check(!string.IsNullOrEmpty((string)Snapshot()["capabilities"]["ctrlPanelNotice"]),
                "An enabled Ctrl entry without installed hooks must explain why it is unavailable");
            foreach (var value in new[] { false, true })
            {
                Change("setting", new JObject { { "key", "ctrl-panel-enabled" }, { "value", value } });
                Check(tracker.CtrlPanelEnabled == value && (bool)Snapshot()["settings"]["ctrl-panel-enabled"] == value,
                    "Ctrl panel preference did not reach the input tracker");
                Check(new PlistConfig(configPath).Get<bool>("CtrlPanelEnabled") == value,
                    "Ctrl panel preference was not saved");
                Check(!string.IsNullOrEmpty((string)Snapshot()["capabilities"]["ctrlPanelNotice"]) == value,
                    "Ctrl availability notice must follow the independent Ctrl entry setting");
            }
            foreach (var invalid in new JToken[] { JValue.CreateNull(), new JValue("true"), new JValue(1) })
            {
                bool rejectedCtrl = false;
                try { Change("setting", new JObject { { "key", "ctrl-panel-enabled" }, { "value", invalid } }); }
                catch (ArgumentException) { rejectedCtrl = true; }
                Check(rejectedCtrl && tracker.CtrlPanelEnabled, "Invalid Ctrl panel preference was accepted");
            }
            var skinNotifications = 0;
            controllerType.GetEvent("PanelAppearanceChanged").AddEventHandler(controller, new Action(() => skinNotifications++));
            foreach (var skin in new[] { "frost", "graphite", "navy", "cream", "celadon", "violet", "system" })
            {
                Change("setting", new JObject { { "key", "panel-skin" }, { "value", skin } });
                Check(new PlistConfig(configPath).Get<string>("PanelSkin") == skin, "Skin preference was not persisted");
            }
            Check(skinNotifications == 7, "Skin updates did not notify the native panel immediately");
            bool badSkin = false;
            try { Change("setting", new JObject { { "key", "panel-skin" }, { "value", "missing" } }); }
            catch (ArgumentException) { badSkin = true; }
            Check(badSkin && (string)Snapshot()["settings"]["panel-skin"] == "system", "Unknown skin changed preferences");
            Check((int)Snapshot()["settings"]["panel-scale"] == 100, "Missing panel scale must default to 100 percent");
            var scaleNotifications = skinNotifications;
            var settingsFontSize = form.Font.Size;
            foreach (var percent in new[] { 50, 75, 100, 125, 150, 200 })
            {
                Change("setting", new JObject { { "key", "panel-scale" }, { "value", percent } });
                Check((int)Snapshot()["settings"]["panel-scale"] == percent, "Panel scale snapshot did not update");
                Check(new PlistConfig(configPath).Get<int>("panel-scale") == percent, "Panel scale did not survive save/reload");
            }
            Check(skinNotifications == scaleNotifications + 6, "Panel scale did not notify the native panel");
            var beforeInvalidScale = File.ReadAllBytes(configPath);
            foreach (var invalid in new JToken[] { JValue.CreateNull(), new JValue(true), new JValue("100"),
                new JValue(49), new JValue(201), new JValue(75.5), new JValue(100.0),
                new JValue(double.NaN), new JValue(double.PositiveInfinity) })
            {
                bool rejectedScale = false;
                try { Change("setting", new JObject { { "key", "panel-scale" }, { "value", invalid } }); }
                catch (ArgumentException) { rejectedScale = true; }
                Check(rejectedScale && (int)Snapshot()["settings"]["panel-scale"] == 200,
                    "Invalid panel scale changed the current preference");
                Check(beforeInvalidScale.SequenceEqual(File.ReadAllBytes(configPath)), "Invalid panel scale wrote configuration");
            }
            Check(skinNotifications == scaleNotifications + 6, "Rejected panel scale triggered a redraw");
            Check(form.Font.Size == settingsFontSize, "Panel scale changed the settings-window font");
            Change("setting", new JObject { { "key", "panel-scale" }, { "value", 100 } });
            Check(!(bool)Snapshot()["settings"]["panel-default-expanded"], "Missing panel default state must be collapsed");
            foreach (var expanded in new[] { true, false })
            {
                Change("setting", new JObject { { "key", "panel-default-expanded" }, { "value", expanded } });
                Check((bool)Snapshot()["settings"]["panel-default-expanded"] == expanded, "Panel default state snapshot did not update");
                Check(new PlistConfig(configPath).Get<bool>("panel-default-expanded") == expanded, "Panel default state did not survive save/reload");
            }
            var beforeInvalidDefault = File.ReadAllBytes(configPath);
            foreach (var invalid in new JToken[] { JValue.CreateNull(), new JValue("true"), new JValue(1) })
            {
                bool rejectedDefault = false;
                try { Change("setting", new JObject { { "key", "panel-default-expanded" }, { "value", invalid } }); }
                catch (ArgumentException) { rejectedDefault = true; }
                Check(rejectedDefault && !(bool)Snapshot()["settings"]["panel-default-expanded"], "Invalid panel default state changed preferences");
                Check(beforeInvalidDefault.SequenceEqual(File.ReadAllBytes(configPath)), "Invalid panel default state wrote configuration");
            }
            Change("setting", new JObject { { "key", "path-width" }, { "value", 6.5 } });
            Check(view.PathWidth == 6.5f, "Trail width did not reach native renderer");
            Check(new PlistConfig(configPath).Get<double>("GesturePathWidth") == 6.5, "Fractional trail width was not persisted");
            Change("setting", new JObject { { "key", "fade-duration" }, { "value", 650 } });
            Check(view.FadeDuration == 650, "Fade duration did not reach native renderer");
            // Regression: the old setter compared against StayTimeoutMillis (500).
            Change("setting", new JObject { { "key", "initial-timeout" }, { "value", 500 } });
            Check(tracker.InitialStayTimeoutMillis == 500, "Initial timeout setter regression");
            var stale = Snapshot()["revision"].DeepClone();
            Change("setting", new JObject { { "key", "start-threshold" }, { "value", 17 } });
            bool rejected = false;
            try { Call("Mutate", "reset", new JObject { { "revision", stale } }); } catch (InvalidOperationException) { rejected = true; }
            Check(rejected, "Stale settings accepted");
            var gesture = new JObject { { "profileId", "global" }, { "name", "UI test" }, { "button", "x1" }, { "directions", new JArray("left") }, { "action", new JObject { { "type", "NoopAction" } } } };
            Change("gestureSave", gesture);
            rejected = false;
            try { Change("gestureSave", gesture); } catch (ArgumentException) { rejected = true; }
            Check(rejected, "Duplicate gesture accepted");
            var saved = ((JArray)Snapshot()["profiles"][0]["gestures"]).First(g => (string)g["name"] == "UI test");
            Change("gestureDelete", new JObject { { "profileId", "global" }, { "id", saved["id"] } });
            var profile = new JObject { { "name", "Test app" }, { "enabled", true }, { "inheritGlobal", true }, { "matchers", new JArray(new JObject { { "type", "executable" }, { "value", @"C:\Windows\notepad.exe" } }) } };
            Change("profileSave", profile);
            var profileId = Snapshot()["profiles"][1]["id"];
            Change("profileDelete", new JObject { { "id", profileId } });
            VerifyAdvancedActions(store, gesturesPath);
            Change("setting", new JObject { { "key", "hot-corners-enabled" }, { "value", true } });
            Change("setting", new JObject { { "key", "edge-gestures-enabled" }, { "value", true } });
            Change("setting", new JObject { { "key", "win-key-gesturing" }, { "value", true } });
            Change("setting", new JObject { { "key", "x-path-color" }, { "value", "#123456" } });
            Check(parser.EnableHotCorners && parser.EnableRubEdge, "Advanced behavior toggles did not reach the parser");
            Check((string)Snapshot()["settings"]["x-path-color"] == "#123456", "Side-button trail color was not persisted");
            var cornerBefore = Snapshot()["screenActions"][2].DeepClone();
            var cornerAction = new JObject { { "type", "CmdAction" }, { "command", "echo corner" }, { "showWindow", false }, { "autoSetWorkingDir", false } };
            Change("screenActionSave", new JObject { { "index", 2 }, { "action", cornerAction } });
            Check(JToken.DeepEquals(Snapshot()["screenActions"][2], cornerAction), "Screen action fields were lost");
            Change("screenActionSave", new JObject { { "index", 2 }, { "action", cornerBefore } });
            VerifyFullBackup(data, configPath, gesturesPath);
            var portable = Path.Combine(output, "settings.cgestures");
            Call("Export", portable, "global");
            var preview = (JObject)Call("PrepareImport", portable);
            Change("importApply", new JObject { { "token", preview["token"] } });
            Check(((JArray)Snapshot()["profiles"][0]["gestures"]).Count == 4, "Import did not deduplicate gestures");
            Check(new JsonGestureIntentStore(gesturesPath, "3").GlobalApp.GestureIntents.Count == 4, "Saved configuration cannot be reopened");
            Console.WriteLine("Windows settings adapter and skin persistence checks passed.");
            if (args.Length > 1 && args[1] == "--adapter-only")
            {
                File.WriteAllText(Path.Combine(output, "result.json"), JsonConvert.SerializeObject(
                    new { passed = true, adapterOnly = true, panelScalePercentages = new[] { 50, 75, 100, 125, 150, 200 }, invalidPanelScaleCases = 9, panelDefaultStates = new[] { false, true }, invalidPanelDefaultCases = 3 }));
                return 0;
            }
            var field = form.GetType().GetField("web", BindingFlags.NonPublic | BindingFlags.Instance);
            Check(field != null, "Shared settings host unavailable (WebView2 runtime required)");
            var web = (WebView2)field.GetValue(form);
            form.Shown += async delegate { await TestWebView(form, web); };
            var timeout = new Timer { Interval = 60000 };
            timeout.Tick += delegate { Console.Error.WriteLine("Windows settings UI timeout"); form.Close(); }; timeout.Start();
            Application.Run(form); timeout.Dispose();
        }
        catch (Exception error) { Console.Error.WriteLine(error); }
        finally
        {
            ((IDisposable)controller).Dispose(); view.Dispose(); hotkeys.Dispose(); tracker.Dispose();
        }
        return result;
    }

    private static void VerifyFullBackup(string data, string configPath, string gesturesPath)
    {
        var panel = Path.Combine(data, "panel-v1.json");
        var slots = new JArray(Enumerable.Range(0, 16).Select(i => (JToken)JValue.CreateNull()));
        slots[6] = new JObject { { "id", "saved-site" }, { "type", "url" }, { "target", "https://example.com" }, { "label", "Saved site" } };
        var saved = new JObject { { "schemaVersion", 2 }, { "activePageId", "saved" },
            { "pages", new JArray(new JObject { { "id", "saved" }, { "name", "Saved page" }, { "slots", slots } }) } };
        File.WriteAllText(panel, saved.ToString());
        var full = Path.Combine(output, "settings.wgb");
        Call("ExportFull", full);
        var preview = (JObject)Call("PrepareFullImport", full);
        var token = (string)preview["token"];
        var future = "{\"schemaVersion\":800,\"pages\":[]}";
        File.WriteAllText(panel, future);
        var beforeConfig = File.ReadAllBytes(configPath);
        var beforeGestures = File.ReadAllBytes(gesturesPath);
        bool rejected = false;
        try { Change("fullImportApply", new JObject { { "token", token } }); } catch (NotSupportedException) { rejected = true; }
        Check(rejected && File.ReadAllText(panel) == future && beforeConfig.SequenceEqual(File.ReadAllBytes(configPath))
                && beforeGestures.SequenceEqual(File.ReadAllBytes(gesturesPath)), "Failed panel restore modified other settings");
        File.Delete(panel);
        Change("fullImportApply", new JObject { { "token", token } });
        var restored = JObject.Parse(File.ReadAllText(panel));
        Check((string)restored["activePageId"] == "saved" && (string)restored["pages"][0]["slots"][6]["id"] == "saved-site",
            "Full backup failed to restore the active page and slot");
        bool consumed = false;
        try { Change("fullImportApply", new JObject { { "token", token } }); } catch (ArgumentException) { consumed = true; }
        Check(consumed, "Complete-backup preview token was reusable");

        // Produce a historical two-member archive through the original archive API.
        var legacy = Path.Combine(output, "legacy-panel-less.wgb");
        File.Delete(legacy);
        var library = Assembly.LoadFrom(Path.Combine(Application.StartupPath, "NativeMultiFileArchiveLib.dll"));
        var archiveType = library.GetType("NativeMultiFileArchiveLib.StreamingArchiveFile", true);
        var fileType = library.GetType("NativeMultiFileArchiveLib.ArchiveFile", true);
        var archive = Activator.CreateInstance(archiveType, legacy);
        foreach (var path in new[] {configPath, gesturesPath})
            archiveType.GetMethod("AddFile").Invoke(archive, new[] { Activator.CreateInstance(fileType, path) });
        foreach (var present in new[] {true, false})
        {
            File.WriteAllText(panel + ".bak", future);
            if (!present) File.Delete(panel);
            var primary = present ? File.ReadAllBytes(panel) : null;
            var backup = File.ReadAllBytes(panel + ".bak");
            var oldPreview = (JObject)Call("PrepareFullImport", legacy);
            Change("fullImportApply", new JObject { { "token", oldPreview["token"] } });
            Check(File.Exists(panel) == present && (!present || primary.SequenceEqual(File.ReadAllBytes(panel))) &&
                  backup.SequenceEqual(File.ReadAllBytes(panel + ".bak")), "Legacy restore altered the existing panel files");
        }
    }

    private static void VerifyAdvancedActions(JsonGestureIntentStore store, string gesturesPath)
    {
        var actions = new[] {
            new JObject { { "type", "CmdAction" }, { "command", "echo local" }, { "showWindow", false }, { "autoSetWorkingDir", false } },
            new JObject { { "type", "TextAction" }, { "command", "text\n中文" } },
            new JObject { { "type", "ScriptAction" }, { "command", "return 1" }, { "initScript", "value = 1" }, { "handleModifiers", true }, { "gestureRecognizedScript", "return 3" }, { "modifierTriggeredScript", "value = value + 1" }, { "gestureEndedScript", "value = nil" } },
            new JObject { { "type", "SearchAction" }, { "url", "https://example.org/?q={0}" }, { "name", "test" }, { "browser", @"C:\Browser\browser.exe" } },
            new JObject { { "type", "TaskSwitcherAction" } },
            new JObject { { "type", "VolumeAction" }, { "delta", 3 } },
            new JObject { { "type", "KeySequenceAction" }, { "keys", new JArray(65, 66) }, { "modifiers", new JArray(162) } }
        };
        foreach (var action in actions)
        {
            var parameters = new JObject { { "profileId", "global" }, { "name", "Advanced test" }, { "button", "x1" }, { "directions", new JArray("left", "down", "right") }, { "modifier", 3 }, { "executeOnModifier", true }, { "action", action } };
            Change("gestureSave", parameters);
            var saved = ((JArray)Snapshot()["profiles"][0]["gestures"]).First(g => (string)g["name"] == "Advanced test");
            Check(JToken.DeepEquals(saved["action"], action), "Advanced action fields changed in snapshot: " + (string)action["type"]);
            var reloaded = new JsonGestureIntentStore(gesturesPath, "3").GlobalApp.GestureIntents.Values.First(g => g.Name == "Advanced test");
            Check((int)reloaded.Gesture.Modifier == 3 && reloaded.ExecuteOnModifier, "Gesture modifier did not survive save/reload");
            // Omitted modifier fields must preserve an existing gesture instead of silently clearing it.
            parameters["id"] = saved["id"]; parameters.Remove("modifier"); parameters.Remove("executeOnModifier");
            Change("gestureSave", parameters);
            saved = ((JArray)Snapshot()["profiles"][0]["gestures"]).First(g => (string)g["name"] == "Advanced test");
            Check((int)saved["modifier"] == 3 && (bool)saved["executeOnModifier"], "Editing an existing action removed modifiers");
            var bytes = File.ReadAllBytes(gesturesPath);
            parameters["action"] = new JObject { { "type", "System.Diagnostics.Process" }, { "$type", "System.Diagnostics.Process, System" } };
            bool rejected = false;
            try { Change("gestureSave", parameters); } catch (ArgumentException) { rejected = true; }
            Check(rejected && bytes.SequenceEqual(File.ReadAllBytes(gesturesPath)), "Unknown action type changed the store");
            Change("gestureDelete", new JObject { { "profileId", "global" }, { "id", saved["id"] } });
        }
    }

    private static async Task TestWebView(Form form, WebView2 web)
    {
        try
        {
            for (int i = 0; i < 300; i++)
            {
                if (web.CoreWebView2 != null && await web.CoreWebView2.ExecuteScriptAsync("typeof state !== 'undefined' && !!state") == "true") break;
                await Task.Delay(100);
            }
            Check(web.CoreWebView2 != null, "WebView2 initialization failed");
            await web.CoreWebView2.ExecuteScriptAsync("document.fonts.ready.then(()=>window.__fontsReady=true);'waiting'");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("window.__fontsReady === true") != "true"; i++) await Task.Delay(50);
            Check(await web.CoreWebView2.ExecuteScriptAsync("Array.from(document.fonts).some(f=>f.family.includes('CrossGestures UI') && f.status==='loaded')") == "true", "Bundled UI font did not load");
            Check(await web.CoreWebView2.ExecuteScriptAsync("(()=>{const icon=document.querySelector('img.brand-icon');return !!icon && icon.complete && icon.naturalWidth>0;})()") == "true", "Shared application icon did not load");
            foreach (var enabled in new[] { false, true })
            {
                await web.CoreWebView2.ExecuteScriptAsync("(()=>{const c=document.querySelector('input[aria-label=\"单击 Ctrl 切换面板\"]');c.checked=" + (enabled ? "true" : "false") + ";c.dispatchEvent(new Event('change'));})()");
                for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("!busy") != "true"; i++) await Task.Delay(50);
                Check(await web.CoreWebView2.ExecuteScriptAsync("(()=>{const hint=document.querySelector('[data-setting=ctrl-panel-enabled] .setting-description');return hint.textContent === (state.capabilities.ctrlPanelNotice || '按一次显示，再按一次关闭；组合键不触发。');})()") == "true",
                    "Ctrl availability hint did not refresh after changing the setting");
            }
            var inventoryScript = Environment.GetEnvironmentVariable("CROSSGESTURES_SETTINGS_INVENTORY_SCRIPT");
            if (!String.IsNullOrEmpty(inventoryScript)) {
                var inventory = JObject.Parse(await web.CoreWebView2.ExecuteScriptAsync(File.ReadAllText(inventoryScript)));
                File.WriteAllText(Path.Combine(output, "settings-inventory.json"), inventory.ToString());
            }
            await Capture(web, "windows-general.png");
            Check(await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('select[aria-label=面板皮肤]').options.length") == "7", "Skin picker did not render");
            await web.CoreWebView2.ExecuteScriptAsync("(()=>{const s=document.querySelector('select[aria-label=面板皮肤]');s.value='violet';s.dispatchEvent(new Event('change'));})()");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("!busy && state.settings['panel-skin']==='violet'") != "true"; i++) await Task.Delay(50);
            Check((string)Snapshot()["settings"]["panel-skin"] == "violet", "Skin picker did not reach native settings");
            Check(await web.CoreWebView2.ExecuteScriptAsync("!Array.from(document.querySelectorAll('button')).some(b=>/兼容设置|更多 Windows 设置/.test(b.textContent))") == "true", "Legacy settings button is still present");
            Check(await web.CoreWebView2.ExecuteScriptAsync("!!document.querySelector('input[type=range][aria-label=面板缩放滑块]') && !!document.querySelector('input[type=number][aria-label=面板缩放]')") == "true", "Panel scale controls did not render");
            await web.CoreWebView2.ExecuteScriptAsync("(()=>{const n=document.querySelector('input[type=number][aria-label=面板缩放]');n.value=125;n.dispatchEvent(new Event('change'));})()");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("!busy && state.settings['panel-scale']===125") != "true"; i++) await Task.Delay(50);
            Check((int)Snapshot()["settings"]["panel-scale"] == 125, "Scale number did not reach native settings");
            await web.CoreWebView2.ExecuteScriptAsync("(()=>{const n=document.querySelector('input[type=range][aria-label=面板缩放滑块]');n.value=150;n.dispatchEvent(new Event('change'));})()");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("!busy && state.settings['panel-scale']===150") != "true"; i++) await Task.Delay(50);
            Check((int)Snapshot()["settings"]["panel-scale"] == 150, "Scale slider did not reach native settings");
            await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('[data-page=gestures]').click()");
            await Task.Delay(250);
            Check(await web.CoreWebView2.ExecuteScriptAsync("document.querySelectorAll('.gesture-item').length") == "4", "Shared gesture list did not render");
            await Capture(web, "windows-gestures.png");
            await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('.toolbar .primary').click()");
            Check(await web.CoreWebView2.ExecuteScriptAsync(@"(()=>{
                const type = document.querySelector('#dialog-body select[aria-label=动作类型]');
                const values = Array.from(type.options, option => option.value);
                return values.join(',') === 'ShortcutAction,CopyAction,PasteAction,WindowAction,CommandAction,LaunchAction,PauseAction,NoopAction'
                    && !document.querySelector('#dialog-body input[type=checkbox]');
            })()") == "true", "Gesture creation must offer only the shared actions and trigger controls");
            await web.CoreWebView2.ExecuteScriptAsync(@"
                document.querySelector('#dialog-body input').value='WebView test';
                document.querySelectorAll('#dialog-body select')[0].value='x2';
                document.querySelectorAll('.direction-tools button')[6].click();
                document.querySelector('#dialog-body select[aria-label=动作类型]').value='CommandAction';
                document.querySelector('#dialog-body select[aria-label=动作类型]').dispatchEvent(new Event('change'));
                document.querySelector('#dialog-body textarea').value='echo ui-test';
                document.querySelector('#dialog-form').requestSubmit();
            ");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('#modal').hidden") != "true"; i++) await Task.Delay(50);
            Check(await web.CoreWebView2.ExecuteScriptAsync("state.profiles[0].gestures.length") == "5", "Native WebView save failed");
            var commandAction = ((JArray)Snapshot()["profiles"][0]["gestures"]).First(g => (string)g["name"] == "WebView test")["action"];
            Check((string)commandAction["type"] == "CmdAction" && (string)commandAction["command"] == "echo ui-test",
                "Shared command did not save using the Windows command backend");
            await web.CoreWebView2.ExecuteScriptAsync(@"
                const testGesture=state.profiles[0].gestures.find(g=>g.name==='WebView test');
                mutate('gestureDelete',{profileId:'global',id:testGesture.id});
            ");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("state.profiles[0].gestures.length") != "4"; i++) await Task.Delay(50);
            Check(await web.CoreWebView2.ExecuteScriptAsync("state.profiles[0].gestures.length") == "4", "Native WebView delete failed");
            var legacy = new JObject { { "type", "ScriptAction" }, { "command", "return 1" }, { "initScript", "value = 1" },
                { "handleModifiers", true }, { "gestureRecognizedScript", "return 3" }, { "modifierTriggeredScript", "value = value + 1" }, { "gestureEndedScript", "value = nil" } };
            Change("gestureSave", new JObject { { "profileId", "global" }, { "name", "Existing script" }, { "button", "x1" },
                { "directions", new JArray() }, { "modifier", 3 }, { "executeOnModifier", true }, { "action", legacy } });
            await web.CoreWebView2.ExecuteScriptAsync("rpc('snapshot').then(s=>{setState(s);editGesture(s.profiles[0].gestures.find(g=>g.name==='Existing script'));})");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("!document.querySelector('#modal').hidden") != "true"; i++) await Task.Delay(50);
            Check(await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('#dialog-body select[aria-label=动作类型]').value === 'existing'") == "true",
                "A legacy action should be preserved by default");
            await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('#dialog-body input').value='Renamed script';document.querySelector('#dialog-form').requestSubmit()");
            for (int i = 0; i < 100 && await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('#modal').hidden") != "true"; i++) await Task.Delay(50);
            var renamed = ((JArray)Snapshot()["profiles"][0]["gestures"]).First(g => (string)g["name"] == "Renamed script");
            Check(JToken.DeepEquals(legacy, renamed["action"]) && (int)renamed["modifier"] == 3 &&
                (bool)renamed["executeOnModifier"] && ((JArray)renamed["directions"]).Count == 0,
                "Renaming a modifier-only legacy gesture changed its command or trigger");
            Change("gestureDelete", new JObject { { "profileId", "global" }, { "id", renamed["id"] } });
            await web.CoreWebView2.ExecuteScriptAsync("editGesture(state.profiles[0].gestures[0])");
            await Task.Delay(200); await Capture(web, "windows-edit-gesture.png");
            await web.CoreWebView2.ExecuteScriptAsync("closeDialog();document.querySelector('[data-page=general]').click()");
            form.ClientSize = new Size(660, 600); await Task.Delay(300); await Capture(web, "windows-narrow.png");
            File.WriteAllText(Path.Combine(output, "result.json"), "{\"adapterChecks\":21,\"uiChecks\":8,\"brandingResources\":6,\"skinPersistence\":true,\"skinNotification\":true,\"ok\":true}");
            Console.WriteLine("Windows WebView2: rendering, create, delete and dialog checks passed."); result = 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); }
        finally { form.Close(); }
    }
    private static async Task Capture(WebView2 web, string name)
    {
        using (var stream = File.Create(Path.Combine(output, name)))
            await web.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
    }

    private static void VerifyBrandingResources(Assembly app)
    {
        var manager = new System.Resources.ResourceManager("WGestures.App.Properties.Resources", app);
        var names = new[] { "icon", "icon_bw", "trayIcon", "trayIcon_bw", "trayIcon_light", "trayIcon_bw_light" };
        using (var sheet = new Bitmap(600, 140))
        using (var graphics = Graphics.FromImage(sheet))
        {
            graphics.Clear(Color.FromArgb(247, 245, 241));
            for (var i = 0; i < names.Length; i++)
            {
                var icon = manager.GetObject(names[i]) as Icon;
                Check(icon != null, "Missing icon resource: " + names[i]);
                foreach (var size in new[] { 16, 24, 32, 48, 64 })
                using (var frame = new Icon(icon, size, size))
                using (var bitmap = frame.ToBitmap())
                {
                    bool visible = false;
                    for (var y = 0; y < bitmap.Height && !visible; y++)
                        for (var x = 0; x < bitmap.Width && !visible; x++)
                            visible = bitmap.GetPixel(x, y).A > 0;
                    Check(visible, "Empty or invalid ICO frame: " + names[i] + " " + size);
                }
                if (i >= 4) graphics.FillRectangle(Brushes.DarkSlateGray, i * 100, 0, 100, 140);
                using (var frame = new Icon(icon, 32, 32))
                    graphics.DrawIcon(frame, new Rectangle(i * 100 + 34, 30, 32, 32));
                using (var frame = new Icon(icon, 16, 16))
                    graphics.DrawIcon(frame, new Rectangle(i * 100 + 42, 90, 16, 16));
            }
            sheet.Save(Path.Combine(output, "windows-icons.png"), System.Drawing.Imaging.ImageFormat.Png);
        }
        manager.ReleaseAllResources();
        Console.WriteLine("Windows branding: 6 resources decoded at 5 sizes.");
    }
}
