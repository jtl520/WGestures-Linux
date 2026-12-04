using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
using Newtonsoft.Json;
using WGestures.App;
using WGestures.App.QuickPanel;

namespace WGestures.App
{
    internal static class AppSettings
    {
        public static string PanelConfigFilePath { get; set; }
        public static string UserDataDirectory { get; set; }
    }
}

internal static class WindowsCompactPanelSmoke
{
    [DllImport("user32.dll")] private static extern int GetGuiResources(IntPtr process, int flag);
    [DllImport("user32.dll")] private static extern bool SetProcessDPIAware();
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
    private static QuickPanelForm panel;
    private static string output;
    private static int checks;
    private static void Check(bool condition, string message)
    { checks++; if (!condition) throw new InvalidOperationException(message); }
    private static object Call(string name, params object[] args)
    { return typeof(QuickPanelForm).GetMethod(name, Private).Invoke(panel, args); }
    private static T Field<T>(string name)
    { return (T)typeof(QuickPanelForm).GetField(name, Private).GetValue(panel); }
    private static void Set(string name, object value)
    { typeof(QuickPanelForm).GetField(name, Private).SetValue(panel, value); }
    private static void Pump(int milliseconds = 40)
    { var timer = Stopwatch.StartNew(); do { Application.DoEvents(); Thread.Sleep(2); } while (timer.ElapsedMilliseconds < milliseconds); }
    private static PanelConfig Config(int count, bool longLabels = false)
    {
        var config = PanelConfig.Empty();
        var names = new[] { "记事本", "Windows", "终端", "资源管理器", "控制面板", "系统设置", "截图工具" };
        for (var i = 0; i < count; i++) config.Slots[i] = new PanelItem {
            Id = "case-" + i, Label = longLabels ? "中文 Long application label " + new string('W', 100) : names[i % names.Length],
            Type = i % 2 == 0 ? PanelItemTypes.Application : PanelItemTypes.Folder,
            Target = i % 2 == 0 ? @"C:\Windows\notepad.exe" : @"C:\Windows" };
        return config;
    }
    private static void Show(PanelConfig config, Point point)
    {
        panel.ClosePanel();
        new PanelStore().Save(config);
        Set("_configStamp", DateTime.MinValue);
        panel.ShowAt(point);
        Pump();
    }
    private static void Snapshot(string name)
    {
        Pump(120);
        using (var bitmap = new Bitmap(panel.Width, panel.Height))
        {
            panel.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
            bitmap.Save(Path.Combine(output, name + ".png"), ImageFormat.Png);
        }
    }
    [STAThread]
    private static int Main(string[] args)
    {
        SetProcessDPIAware();
        output = args.Length > 0 ? args[0] : Path.Combine(Path.GetTempPath(), "compact-panel-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(output);
        AppSettings.UserDataDirectory = Path.Combine(output, "profile");
        Directory.CreateDirectory(AppSettings.UserDataDirectory);
        AppSettings.PanelConfigFilePath = Path.Combine(AppSettings.UserDataDirectory, "panel-v1.json");
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        Exception uiError = null;
        Application.ThreadException += (sender, e) => {
            uiError = e.Exception;
            File.AppendAllText(Path.Combine(output, "ui-errors.txt"), e.Exception.ToString() + Environment.NewLine);
        };
        var area = Screen.PrimaryScreen.WorkingArea;
        var center = new Point(area.Left + area.Width / 2, area.Top + area.Height / 2);
        var themePath = @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize";
        using (var theme = Registry.CurrentUser.CreateSubKey(themePath))
        {
            var previousTheme = theme.GetValue("AppsUseLightTheme");
            try
            {
                theme.SetValue("AppsUseLightTheme", 1, RegistryValueKind.DWord);
                var selectedSkin = "system";
                using (panel = new QuickPanelForm(() => selectedSkin))
                {
                    var previousHeight = 0;
                    for (var count = 0; count <= 16; count++)
                    {
                        Show(Config(count), center);
                        var rows = Math.Min(4, count / 4 + 1);
                        Check(Field<Button[]>("_tiles").Count(t => t.Visible) == rows * 4, "Visible count " + count);
                        Check(panel.Height >= previousHeight, "Height must grow at row boundaries");
                        previousHeight = panel.Height;
                        foreach (var tile in Field<Button[]>("_tiles").Where(t => t.Visible))
                            Check(tile.Width > 30 && tile.Height > 30, "Collapsed clickable tile");
                        if (count == 0 || count == 7 || count == 16) Snapshot("windows-count-" + count);
                    }
                    Show(Config(7), center);
                    var compactSize = panel.Size;
                    var bytes = File.ReadAllBytes(AppSettings.PanelConfigFilePath);
                    var handle = panel.Handle;
                    var bounds = panel.Bounds;
                    foreach (var skin in new[] { "frost", "graphite", "navy", "cream", "celadon", "violet" })
                    {
                        selectedSkin = skin;
                        panel.RefreshAppearance(); Pump();
                        Check(panel.Visible && panel.Handle == handle, "Skin change recreated or closed the panel");
                        Check(panel.Bounds == bounds, "Skin change moved the panel");
                        Check(panel.BackColor == PanelSkins.Resolve(skin, false).Color("background"), "Skin color not applied");
                        Check(bytes.SequenceEqual(File.ReadAllBytes(AppSettings.PanelConfigFilePath)), "Skin change edited shortcuts");
                        Snapshot("windows-skin-" + skin);
                    }
                    selectedSkin = "system"; panel.RefreshAppearance(); Pump();
                    Field<Button>("_expand").PerformClick(); Pump();
                    Check(panel.Height > compactSize.Height, "Expand must grow panel");
                    Check(Field<Button[]>("_tiles").Count(t => t.Visible) == 16, "Expand must expose every slot");
                    var expandedBounds = panel.Bounds;
                    selectedSkin = "graphite"; panel.RefreshAppearance(); Pump();
                    Check(panel.Bounds == expandedBounds && Field<bool>("_expanded"), "Live skin change reset expansion");
                    selectedSkin = "system"; panel.RefreshAppearance(); Pump();
                    Snapshot("windows-expanded");
                    Field<Button>("_expand").PerformClick(); Pump();
                    Check(panel.Size == compactSize, "Collapse must restore compact size");
                    Check(bytes.SequenceEqual(File.ReadAllBytes(AppSettings.PanelConfigFilePath)), "Layout toggle must not edit configuration");
                    Show(Config(7, true), center);
                    Check(panel.Size == compactSize, "Long labels must not expand panel"); Snapshot("windows-long-labels");
                    var sparse = PanelConfig.Empty(); sparse.Slots[15] = Config(1).Slots[0];
                    Show(sparse, center);
                    Check(Field<Button[]>("_tiles")[15].Visible, "Last sparse slot missing"); Snapshot("windows-sparse");
                    foreach (var point in new[] { area.Location, new Point(area.Right - 1, area.Top),
                        new Point(area.Left, area.Bottom - 1), new Point(area.Right - 1, area.Bottom - 1) })
                    {
                        Show(Config(7), point);
                        Check(area.Contains(panel.Bounds), "Panel outside working area");
                        Field<Button>("_expand").PerformClick(); Pump();
                        Check(area.Contains(panel.Bounds), "Expanded panel outside working area");
                    }
                    foreach (var scale in new[] { 1F, 1.25F, 1.5F, 2F })
                    {
                        Show(Config(7), center); Set("_scale", scale); Call("UpdateTiles"); Pump();
                        Check(panel.Width == (int)Math.Round(380 * scale), "Scale width");
                        Check(Field<Button[]>("_tiles").Where(t => t.Visible).All(t => t.Height >= 70 * scale), "Scale tile clipping");
                        Snapshot("windows-scale-" + (int)(scale * 100));
                    }
                    Set("_appliedDpi", 0U); Show(Config(7), center);
                    theme.SetValue("AppsUseLightTheme", 0, RegistryValueKind.DWord);
                    Call("ApplyAppearance"); Snapshot("windows-dark");
                    Check(panel.BackColor.GetBrightness() < .3, "Dark theme not applied");
                    theme.SetValue("AppsUseLightTheme", 1, RegistryValueKind.DWord);
                    Call("ApplyAppearance");
                    var first = Field<Button[]>("_tiles")[0];
                    typeof(Control).GetMethod("OnMouseEnter", Private).Invoke(first, new object[] { EventArgs.Empty });
                    Snapshot("windows-hover");
                    typeof(Control).GetMethod("OnMouseLeave", Private).Invoke(first, new object[] { EventArgs.Empty });
                    Call("TileMouseUp", Field<Button[]>("_tiles")[7], new MouseEventArgs(MouseButtons.Left,1,5,5,0)); Pump();
                    var createActions = new[] { "启动软件", "打开文件", "打开文件夹", "打开网址", "运行命令" };
                    Check(panel.ActiveItemMenu != null && panel.ActiveItemMenu.Items.OfType<ToolStripMenuItem>()
                        .Select(item => item.Text).SequenceEqual(createActions), "Left click add menu actions");
                    panel.ActiveItemMenu.Close(); Pump();
                    Show(Config(7), center); panel.ClosePanel(); Pump();
                    var beforeGdi = GetGuiResources(Process.GetCurrentProcess().Handle, 0);
                    var timer = Stopwatch.StartNew();
                    for (var i = 0; i < 200; i++) { panel.ShowAt(center); Application.DoEvents(); panel.ClosePanel(); }
                    timer.Stop(); Pump();
                    var afterGdi = GetGuiResources(Process.GetCurrentProcess().Handle, 0);
                    Check(afterGdi - beforeGdi < 20, "GDI resources grew across 200 toggles");
                    Check(uiError == null, "Unhandled UI error: " + uiError);
                    File.WriteAllText(Path.Combine(output,"result.json"), JsonConvert.SerializeObject(new {
                        passed=true, checks, toggles=200, toggleTotalMs=timer.ElapsedMilliseconds,
                        beforeGdi,afterGdi,screen=area.ToString(), layoutScales=new[]{100,125,150,200},
                        nativeDpi=Field<uint>("_appliedDpi"), skinsTested=6, liveSkinChange=true}, Formatting.Indented));
                }
                Console.WriteLine("Compact native layout/visual/resource checks passed: " + checks);
                return 0;
            }
            catch(Exception error) {
                File.WriteAllText(Path.Combine(output, "failure.txt"), error.ToString());
                Console.WriteLine(error); return 1;
            }
            finally {
                if(previousTheme == null) theme.DeleteValue("AppsUseLightTheme",false);
                else theme.SetValue("AppsUseLightTheme",previousTheme,RegistryValueKind.DWord);
            }
        }
    }
}
