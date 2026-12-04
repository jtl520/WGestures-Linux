using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.Serialization;
using System.Windows.Forms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using WGestures.Common.Config.Impl;
using WGestures.Common.OsSpecific.Windows;

// Compile a test-only copy of the app with a unique AutoStartIdentifier.
internal static class WindowsAutostartSmoke
{
    static readonly List<object> results = new List<object>();
    static int failures;
    static void Check(string name, bool passed, object details)
    {
        results.Add(new { name, passed, details });
        if (!passed) failures++;
    }
    static Exception Change(object service, bool enabled)
    {
        try
        {
            service.GetType().GetMethod("SetSetting", BindingFlags.Instance | BindingFlags.NonPublic)
                .Invoke(service, new object[] { "autostart-enabled", new JValue(enabled) });
            return null;
        }
        catch (TargetInvocationException error) { return error.InnerException; }
    }
    [STAThread]
    static int Main(string[] args)
    {
        Directory.CreateDirectory(args[0]);
        string appPath = Application.ExecutablePath;
        var app = Assembly.LoadFrom(Path.Combine(Application.StartupPath, "WGestures.exe"));
        string id = (string)app.GetType("WGestures.App.Constants").GetField("AutoStartIdentifier").GetRawConstantValue();
        if (!id.StartsWith("CrossGestures.AutostartTest.", StringComparison.Ordinal)) return 2;
        string path = Path.Combine(args[0], "config.plist");
        var config = new PlistConfig(path);
        // The autostart settings command only needs the controller's config.
        var controllerType = app.GetType("WGestures.App.Gui.Windows.SettingsFormController");
        var controller = FormatterServices.GetUninitializedObject(controllerType);
        controllerType.GetField("_config", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(controller, config);
        var service = Activator.CreateInstance(app.GetType("WGestures.App.Gui.Windows.SharedSettingsService"), controller);
        try
        {
            foreach (bool initial in new[] { false, true })
            {
                if (initial) AutoStarter.Register(id, appPath); else AutoStarter.Unregister(id);
                config.Set("AutoStart", initial); config.Save();
                Exception failure;
                using (File.Open(path, FileMode.Open, FileAccess.Read, FileShare.None))
                    failure = Change(service, !initial);
                bool task = AutoStarter.IsRegistered(id, appPath), memory = config.Get<bool>("AutoStart"),
                    disk = new PlistConfig(path).Get<bool>("AutoStart");
                Check("locked-config-from-" + initial, failure is IOException && task == initial && memory == initial && disk == initial,
                    new { task, memory, disk, error = failure == null ? null : failure.Message });
            }
            AutoStarter.Register(id, appPath);
            string shortcut = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), id + ".lnk");
            byte[] original = new byte[] { 1, 9, 3, 7 };
            const string command = @"%ProgramFiles%\CrossGestures\Old.exe";
            using (var run = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run"))
            {
                File.WriteAllBytes(shortcut, original);
                run.SetValue(id, command, Microsoft.Win32.RegistryValueKind.ExpandString);
                Exception invalid = null;
                try { AutoStarter.Register(id, "\0"); } catch (Exception error) { invalid = error; }
                bool survived = AutoStarter.IsRegistered(id, appPath);
                Check("invalid-update-keeps-old-task", invalid != null && survived,
                    new { survived, error = invalid == null ? null : invalid.Message });
                bool shortcutPreserved = File.Exists(shortcut) && Convert.ToBase64String(File.ReadAllBytes(shortcut)) ==
                    Convert.ToBase64String(original);
                bool registryPreserved = Equals(run.GetValue(id, null, Microsoft.Win32.RegistryValueOptions.DoNotExpandEnvironmentNames),
                    command) && run.GetValueKind(id) == Microsoft.Win32.RegistryValueKind.ExpandString;
                Check("invalid-update-restores-legacy-entries", shortcutPreserved && registryPreserved,
                    new { shortcutPreserved, registryPreserved });
            }
            AutoStarter.Unregister(id);
            config.Set("AutoStart", false); config.Save();
            using (var locked = File.Open(shortcut, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                try
                {
                    var error = Change(service, true);
                    bool task = AutoStarter.IsRegistered(id, appPath), memory = config.Get<bool>("AutoStart"),
                        disk = new PlistConfig(path).Get<bool>("AutoStart");
                    Check("startup-entry-locked", error != null && !task && !memory && !disk,
                        new { task, memory, disk, error = error == null ? null : error.Message });
                }
                finally { locked.Dispose(); File.Delete(shortcut); }
            }
            for (int i = 0; i < 6; i++)
            {
                bool enable = i % 2 == 0;
                var error = Change(service, enable);
                Check("normal-" + i, error == null && AutoStarter.IsRegistered(id, appPath) == enable &&
                    config.Get<bool>("AutoStart") == enable && new PlistConfig(path).Get<bool>("AutoStart") == enable,
                    error == null ? null : error.ToString());
            }
        }
        catch (Exception error) { Check("fixture", false, error.ToString()); }
        finally
        {
            try { AutoStarter.Unregister(id); }
            catch (Exception error) { Check("cleanup", false, error.ToString()); }
            File.WriteAllText(Path.Combine(args[0], "autostart-result.json"), JsonConvert.SerializeObject(
                new { passed = failures == 0, os = Environment.OSVersion.ToString(), results }, Formatting.Indented));
        }
        return failures == 0 ? 0 : 1;
    }
}
