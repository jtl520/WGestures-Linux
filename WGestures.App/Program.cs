using System;
using System.Collections.Generic;
using System.Configuration;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Threading;
using System.Windows.Forms;
using WGestures.App.Gui.Windows;
using WGestures.App.Migrate;
using WGestures.App.QuickPanel;
using WGestures.App.Properties;
using WGestures.Common;
using WGestures.Common.Config.Impl;
using WGestures.Common.OsSpecific.Windows;
using WGestures.Common.Product;
using WGestures.Core;
using WGestures.Core.Impl.Windows;
using WGestures.Core.Persistence.Impl;
using WGestures.Core.Persistence.Impl.Windows;
using WGestures.View.Impl.Windows;
using Timer = System.Windows.Forms.Timer;

namespace WGestures.App
{
    static class Program
    {
        static Mutex mutext;
        static GestureParser gestureParser;

        static PlistConfig config;
        static CanvasWindowGestureView gestureView;

        static readonly IList<IDisposable> componentsToDispose = new List<IDisposable>();
        static SettingsFormController settingsFormController;

        static bool isFirstRun;
        static JsonGestureIntentStore intentStore;
        static Win32GestrueIntentFinder intentFinder;

        static NotifyIcon trayIcon;
        static WindowsFormsSynchronizationContext trayContext;
        static GlobalHotKeyManager hotkeyMgr;
        static bool showSettingsOnStartup;
        static QuickPanelForm quickPanel;
        static Win32MousePathTracker2 inputTracker;
        static string lastInputHookNotice;

        //for adding hotkey
        static MenuItem menuItem_pause;

        [STAThread]
        static void Main(string[] args)
        {
            var capabilities = RuntimeCapabilities.Probe();
            var missing = RuntimeCapabilities.MissingRequired(capabilities);
            if (Array.Exists(args ?? new string[0], arg => arg == "--diagnose"))
            {
                // Probe registration in this diagnostic process, without injecting
                // keys or claiming that an existing app is receiving physical input.
                Dictionary<string, object> inputHooks;
                try { inputHooks = Win32MousePathTracker2.ProbeInputHooks(); }
                catch (Exception error)
                {
                    inputHooks = new Dictionary<string, object> {
                        { "initializationCompleted", false }, { "mouseHookInstalled", false },
                        { "keyboardHookInstalled", false }, { "error", error.Message },
                        { "remediation", "请退出旧版，在当前已解锁桌面重新启动 CrossGestures；若仍失败，请检查安全软件或组织策略的拦截记录。" }
                    };
                }
                var hookRegistrationReady = (bool)inputHooks["initializationCompleted"] &&
                    (bool)inputHooks["mouseHookInstalled"] &&
                    (bool)inputHooks["keyboardHookInstalled"];
                var report = Newtonsoft.Json.JsonConvert.SerializeObject(new {
                    backend = "win32", apiReady = missing.Length == 0,
                    capabilities, missing, interactiveSession = Environment.UserInteractive,
                    probeScope = "diagnostic-process", hookRegistrationReady, inputHooks,
                    inputDelivery = "not-probed"
                }, Newtonsoft.Json.Formatting.Indented);
                Console.WriteLine(report);
                var reportArg = Array.Find(args, arg => arg != null && arg.StartsWith("--output="));
                if (reportArg != null) File.WriteAllText(reportArg.Substring(9), report);
                Environment.ExitCode = missing.Length == 0 && hookRegistrationReady ? 0 : 3;
                return;
            }
            if (missing.Length != 0)
            {
                MessageBox.Show("当前环境缺少系统接口：" + string.Join(", ", missing),
                    "CrossGestures", MessageBoxButtons.OK, MessageBoxIcon.Error);
                Environment.ExitCode = 3;
                return;
            }
            ConfigureUserDataOverride(args);
            ConfigureRuntimeTrace(args);
            Debug.Listeners.Add(new DetailedConsoleListener());
            showSettingsOnStartup = Array.Exists(args ?? new string[0],
                arg => string.Equals(arg, "--settings", StringComparison.OrdinalIgnoreCase));
            var skipAutoStart = Array.Exists(args ?? new string[0],
                arg => string.Equals(arg, "--skip-autostart", StringComparison.OrdinalIgnoreCase));

            if (IsDuplicateInstance())
            {
                //让主实例打开`设置`
                PostIpcCmd("ShowSettings");
                return;
            }

            AppWideInit();

            try
            {
                //加载配置文件，如果文件不存在或损坏，则加载默认配置文件
                LoadFailSafeConfigFile();

                if (!skipAutoStart && !string.Equals(Environment.GetEnvironmentVariable(
                    "CROSSGESTURES_SKIP_AUTOSTART"), "1", StringComparison.Ordinal))
                    SyncAutoStartState();
                CheckAndDoFirstRunStuff();

                ConfigureComponents();
                StartParserThread();

                GC.Collect(GC.MaxGeneration, GCCollectionMode.Forced);
                GC.WaitForPendingFinalizers();

                //显示托盘图标
                ShowTrayIcon();

                // Start IPC before opening a modal settings window so a second
                // launch can still bring that window to the foreground.
                StartIpcPipe();

                if (showSettingsOnStartup)
                {
                    ShowSettings();
                }


                Application.Run();

            }
#if !DEBUG
            catch (Exception e)
            {
                ShowFatalError(e);
            }
#endif
            finally { Dispose(); }



        }

        static void ConfigureUserDataOverride(string[] args)
        {
            const string prefix = "--user-data-directory=";
            var argument = Array.Find(args ?? new string[0], item =>
                item != null && item.StartsWith(prefix, StringComparison.OrdinalIgnoreCase));
            if (string.IsNullOrWhiteSpace(argument)) return;
            var path = argument.Substring(prefix.Length).Trim().Trim('"');
            if (path.Length == 0 || !Path.IsPathRooted(path))
                throw new ArgumentException("用户数据目录必须是绝对路径。", "args");
            AppSettings.UserDataDirectoryOverride = Path.GetFullPath(path);
        }

        static void ConfigureRuntimeTrace(string[] args)
        {
            var tracePath = Environment.GetEnvironmentVariable("CROSSGESTURES_TRACE_FILE");
            var traceArgument = Array.Find(args ?? new string[0], arg =>
                arg != null && arg.StartsWith("--trace-file=", StringComparison.OrdinalIgnoreCase));
            if (!string.IsNullOrWhiteSpace(traceArgument))
                tracePath = traceArgument.Substring("--trace-file=".Length).Trim('"');
            if (string.IsNullOrWhiteSpace(tracePath)) return;

            var traceDirectory = Path.GetDirectoryName(Path.GetFullPath(tracePath));
            if (!string.IsNullOrEmpty(traceDirectory)) Directory.CreateDirectory(traceDirectory);
            Trace.Listeners.Add(new TextWriterTraceListener(tracePath));
            Trace.AutoFlush = true;
            Trace.WriteLine("CrossGestures runtime trace started: " + DateTime.UtcNow.ToString("o"));
        }

        //TODO: refactor out
        static void StartIpcPipe()
        {
            //todo: impl a set of IPC APIs to perform some cmds. eg.Pause/Resume, Quit...
            //todo: Temporay IPC mechanism.
            var synCtx = new WindowsFormsSynchronizationContext();//note: won't work with `SynchronizationContext.Current`
            var pipeThread = new Thread(() =>
            {
                while (true)
                {
                    using (var server = new System.IO.Pipes.NamedPipeServerStream(Constants.IpcPipeName))
                    {
                        server.WaitForConnection();

                        Debug.WriteLine("Clien Connected");
                        using (var reader = new StreamReader(server))
                        {
                            var cmd = reader.ReadLine();
                            Debug.WriteLine("Pipe CMD=" + cmd);

                            if (cmd == "ShowSettings")
                            {
                                synCtx.Post((s) =>
                                {
                                    Debug.WriteLine("Thread=" + Thread.CurrentThread.ManagedThreadId);
                                    ShowSettings();
                                }, null);
                            }
                        }
                    }
                }
            }) { IsBackground = true };
            pipeThread.Start();
        }

        static void PostIpcCmd(string cmd)
        {
            try
            {
                using (var pipeClient = new System.IO.Pipes.NamedPipeClientStream(Constants.IpcPipeName))
                {
                    pipeClient.Connect(2000);
                    using (var writer = new StreamWriter(pipeClient) { AutoFlush = true })
                    {
                        writer.WriteLine(cmd);
                    }
                }
            }
            catch (TimeoutException)
            {
                MessageBox.Show("CrossGestures 正在运行，但暂时无法打开设置。请稍后重试。",
                    "CrossGestures", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            catch (IOException e)
            {
                MessageBox.Show("无法连接正在运行的 CrossGestures：" + e.Message,
                    "CrossGestures", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        static void StartParserThread()
        {
            new Thread(() =>
            {
#if DEBUG
                gestureParser.Start();
#else
                try
                {
                    gestureParser.Start();
                }
                catch (Exception e)
                {
                    ShowFatalError(e);
                }
#endif
            }) {Name = "Parser线程", Priority = ThreadPriority.Highest, IsBackground = false}.Start();
        }

        static bool IsDuplicateInstance()
        {
            bool createdNew;
            mutext = new Mutex(true, Constants.Identifier, out createdNew);
            if (!createdNew)
            {
                mutext.Close();
                return true;
            }
            return false;
        }

        static void ShowFatalError(Exception e)
        {
            var frm = new ErrorForm() {Text = Application.ProductName};
            frm.ErrorText = e.ToString();
            frm.ShowDialog();
            Environment.Exit(1);
        }

        static void CheckAndDoFirstRunStuff()
        {
            //是否是第一次运行
             var maybeFirstRun = config.Get<bool?>(ConfigKeys.IsFirstRun);
            isFirstRun = (!maybeFirstRun.HasValue || maybeFirstRun.Value);

            if (isFirstRun)
            {
                //默认值
                config.Set(ConfigKeys.GestureParserEnableHotCorners, true);

                ImportPrevousVersion();

                //强制值
                config.Set(ConfigKeys.IsFirstRun, false);
                config.Set(ConfigKeys.AutoCheckForUpdate, true);
                config.Set(ConfigKeys.AutoStart, true);
                config.Set(ConfigKeys.PathTrackerTriggerButton, (int)(GestureTriggerButton.Right | GestureTriggerButton.X));
                config.Set(ConfigKeys.MiddlePanelEnabled, true);
                config.Set(ConfigKeys.CtrlPanelEnabled, true);

                config.Save();

                Warning360Safe();
            }
        }

        static void AppWideInit()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            Native.SetProcessDPIAware();

            Thread.CurrentThread.IsBackground = false;
            Thread.CurrentThread.Name = "入口线程";

            using (var proc = Process.GetCurrentProcess())
            {
                // Avoid starving Explorer and the Windows 11 notification area.
                proc.PriorityClass = ProcessPriorityClass.AboveNormal;
            }

            hotkeyMgr = new GlobalHotKeyManager();
        }

        static void LoadFailSafeConfigFile()
        {
            Directory.CreateDirectory(AppSettings.UserDataDirectory);
            var defaults = Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "defaults");
            config = LoadConfiguration(AppSettings.ConfigFilePath,
                Path.Combine(defaults, "config.plist"), path => {
                    var loaded = new PlistConfig(path);
                    if (loaded.FileVersion != AppSettings.ConfigFileVersion)
                        throw new NotSupportedException("设置文件版本不受支持，已保留原文件：" + path);
                    return loaded;
                });
            intentStore = LoadConfiguration(AppSettings.GesturesFilePath,
                AppSettings.DefaultGesturesFilePath, path => {
                    var loaded = new JsonGestureIntentStore(path, AppSettings.GesturesFileVersion);
                    if (loaded.FileVersion != AppSettings.GesturesFileVersion)
                        throw new NotSupportedException("手势文件版本不受支持，已保留原文件：" + path);
                    return loaded;
                });
        }

        // Recovery is transactional: validate a candidate before replacing the
        // primary, keep the original at a unique path, and never consume .bak.
        // I/O/permission failures and unsupported formats are not corruption.
        static T LoadConfiguration<T>(string path, string defaults, Func<string, T> read)
        {
            var primaryExists = ConfigurationFileExists(path);
            if (primaryExists)
            {
                try { return read(path); }
                catch (Exception error)
                {
                    if (!CanRecoverConfiguration(error)) throw;
                    Trace.WriteLine("Configuration read failed; looking for a valid backup: " + error);
                }
            }

            var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            var backup = path + ".bak";
            try
            {
                var useBackup = false;
                if (ConfigurationFileExists(backup))
                {
                    File.Copy(backup, temporary);
                    try { read(temporary); useBackup = true; }
                    catch (Exception error)
                    {
                        if (!CanRecoverConfiguration(error)) throw;
                        Trace.WriteLine("Backup is invalid; preserved at " + backup + ": " + error);
                        File.Delete(temporary);
                    }
                }
                if (!useBackup)
                {
                    File.Copy(defaults, temporary);
                    read(temporary);
                }
                if (primaryExists)
                {
                    var preserved = path + ".recovery-" + DateTime.UtcNow.ToString("yyyyMMddHHmmss") +
                        "-" + Guid.NewGuid().ToString("N");
                    File.Replace(temporary, path, preserved);
                    Trace.WriteLine("Original configuration retained at " + preserved);
                }
                else File.Move(temporary, path);
                // Bind future saves to the primary, never the backup/temp path.
                return read(path);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }

        static bool ConfigurationFileExists(string path)
        {
            try
            {
                // Unlike File.Exists, this does not turn access errors into
                // a false 'missing file' result and then overwrite user data.
                using (File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read)) { }
                return true;
            }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }

        static bool CanRecoverConfiguration(Exception error)
        {
            return !(error is IOException || error is UnauthorizedAccessException ||
                error is System.Security.SecurityException || error is NotSupportedException);
        }


        static void ImportPrevousVersion()
        {
            try
            {
                //导入先前版本
                var prevConfigAndGestures = MigrateService.ImportPrevousVersion();
                if (prevConfigAndGestures == null) return;

                intentStore.Import(prevConfigAndGestures.GestureIntentStore);
                config.Import(prevConfigAndGestures.Config);

                intentStore.Save();
            }
            catch (MigrateException e)
            {
                //ignore
#if DEBUG
                throw;
#endif
            }
        }

        static void ConfigureComponents()
        {
#region Create Components
            intentFinder = new Win32GestrueIntentFinder(intentStore);
            var pathTracker = new Win32MousePathTracker2();
            gestureParser = new GestureParser(pathTracker, intentFinder);

            gestureView = new CanvasWindowGestureView(gestureParser);
            quickPanel = new QuickPanelForm(() => config.Get(ConfigKeys.PanelSkin, "system"),
                () => QuickPanelForm.NormalizeScalePercent(config.Get<object>(ConfigKeys.PanelScale, 100)),
                () => config.Get(ConfigKeys.PanelDefaultExpanded, false));

            componentsToDispose.Add(gestureParser);
            componentsToDispose.Add(gestureView);
            componentsToDispose.Add(pathTracker);
            componentsToDispose.Add(hotkeyMgr);
            componentsToDispose.Add(quickPanel);
#endregion

#region pathTracker
            pathTracker.DisableInFullscreen = config.Get(ConfigKeys.PathTrackerDisableInFullScreen, true);
            pathTracker.PreferWindowUnderCursorAsTarget = config.Get(ConfigKeys.PathTrackerPreferCursorWindow, false);
            var configuredButtons = (GestureTriggerButton)config.Get(
                ConfigKeys.PathTrackerTriggerButton, GestureTriggerButton.Right);
            var configuredPanel = config.Get<bool?>(ConfigKeys.MiddlePanelEnabled);
            var panelEnabled = configuredPanel.HasValue
                ? configuredPanel.Value
                : (configuredButtons & GestureTriggerButton.Middle) != 0;
            configuredButtons &= ~GestureTriggerButton.Middle;
            pathTracker.TriggerButton = configuredButtons;
            pathTracker.MiddlePanelEnabled = panelEnabled;
            pathTracker.CtrlPanelEnabled = config.Get(ConfigKeys.CtrlPanelEnabled, true);
            if (!configuredPanel.HasValue ||
                (GestureTriggerButton)config.Get(ConfigKeys.PathTrackerTriggerButton,
                    GestureTriggerButton.Right) != configuredButtons)
            {
                config.Set(ConfigKeys.MiddlePanelEnabled, panelEnabled);
                config.Set(ConfigKeys.PathTrackerTriggerButton, (int)configuredButtons);
                config.Save();
            }
            // Match the value shown by the settings UI. Four pixels is small
            // enough for ordinary hand jitter to be mistaken for a gesture,
            // which suppresses the context menu on an otherwise normal click.
            pathTracker.InitialValidMove = config.Get(ConfigKeys.PathTrackerInitialValidMove, 10);
            pathTracker.StayTimeout = config.Get(ConfigKeys.PathTrackerStayTimeout, true);
            pathTracker.StayTimeoutMillis = config.Get(ConfigKeys.PathTrackerStayTimeoutMillis, 500);
            pathTracker.InitialStayTimeout = config.Get(ConfigKeys.PathTrackerInitialStayTimeout, true);
            pathTracker.InitialStayTimeoutMillis = config.Get(ConfigKeys.PathTrackerInitialStayTimoutMillis, 150);
            pathTracker.RequestPauseResume += paused => menuItem_pause_Click(null,EventArgs.Empty);
            pathTracker.EnableWindowsKeyGesturing = config.Get(ConfigKeys.EnableWindowsKeyGesturing, false);
            pathTracker.RequestShowHideTray += ToggleTrayIconVisibility ;
            var panelContext = new WindowsFormsSynchronizationContext();
            // The low-level hook can enqueue releases faster than the UI thread can
            // activate/deactivate a window. Coalesce a burst by parity so stale
            // toggles never keep replaying after the user has stopped clicking.
            var panelToggleLock = new object();
            var panelToggleCount = 0;
            var panelTogglePosted = false;
            var latestPanelPoint = Point.Empty;
            pathTracker.MiddlePanelRequested += point =>
            {
                lock (panelToggleLock)
                {
                    panelToggleCount++;
                    latestPanelPoint = point;
                    if (panelTogglePosted) return;
                    panelTogglePosted = true;
                }
                panelContext.Post(state =>
                {
                    int count;
                    Point latest;
                    lock (panelToggleLock)
                    {
                        count = panelToggleCount;
                        latest = latestPanelPoint;
                        panelToggleCount = 0;
                        panelTogglePosted = false;
                    }
                    Trace.WriteLine("CrossGestures quick panel UI burst: toggles=" + count);
                    if ((count & 1) != 0) quickPanel.ToggleAt(latest);
                }, null);
            };
            ConnectPanelDismissal(pathTracker, quickPanel, panelContext);
            ConnectCtrlPanel(pathTracker, quickPanel, panelContext);
            inputTracker = pathTracker;
            pathTracker.InputHookStatusChanged += () => panelContext.Post(
                state => NotifyInputHookStatus(), null);
            // 面板可见时只有中键专属；右键/X 键仅在指针位于面板表面（且
            // 不处于编辑/右键菜单状态）时让给面板——编辑对话框悬浮在面板
            // 上方，输入框里的手势必须照常可用。委托运行在钩子线程，只读
            // 取 UI 线程发布的状态快照，不做加锁或句柄操作。
            quickPanel.NotifyError = message =>
            {
                if (trayIcon != null)
                    trayIcon.ShowBalloonTip(5000, "CrossGestures 面板", message, ToolTipIcon.Error);
            };
            // Allocate the large per-monitor-DPI window and start asynchronous
            // icon loading before the first physical middle click. Prime is
            // transparent/off-screen and does not publish panel-visible state.
            quickPanel.Prime(Cursor.Position);

#endregion

#region gestureView
            gestureView.PathWidth = (float)config.Get("GesturePathWidth", (double)gestureView.PathWidth);
            gestureView.FadeDuration = config.Get("GestureFadeDuration", 300);
            gestureView.ShowPath = config.Get(ConfigKeys.GestureViewShowPath, true);
            gestureView.ShowCommandName = config.Get(ConfigKeys.GestureViewShowCommandName, true);
            gestureView.ViewFadeOut = config.Get(ConfigKeys.GestureViewFadeOut, true);
            gestureView.PathMainColor = Color.FromArgb(config.Get(ConfigKeys.GestureViewMainPathColor, gestureView.PathMainColor.ToArgb()));
            gestureView.PathAlternativeColor = Color.FromArgb(config.Get(ConfigKeys.GestureViewAlternativePathColor, gestureView.PathAlternativeColor.ToArgb()));
            gestureView.PathMiddleBtnMainColor = Color.FromArgb(config.Get(ConfigKeys.GestureViewMiddleBtnMainColor, gestureView.PathMiddleBtnMainColor.ToArgb()));
            gestureView.PathXBtnMainColor = Color.FromArgb(config.Get(ConfigKeys.GestureViewXBtnPathColor, gestureView.PathXBtnMainColor.ToArgb()));
            #endregion

            #region GestureParser
            gestureParser.EnableHotCorners = config.Get(ConfigKeys.GestureParserEnableHotCorners, true);
            gestureParser.Enable8DirGesture = config.Get(ConfigKeys.GestureParserEnable8DirGesture, true);
            gestureParser.EnableRubEdge = config.Get(ConfigKeys.GestureParserEnableRubEdges, true);

#endregion
            //HOt key
            hotkeyMgr.HotKeyPreview += HotkeyMgr_HotKeyPreview;
            hotkeyMgr.HotKeyRegistered += HotkeyMgr_Updated;
            hotkeyMgr.HotKeyUnRegistered += HotkeyMgr_Updated;
            byte[] pauseHotKey = null;

            //workaround for bug introduced last version
            try { pauseHotKey = config.Get<byte[]>(ConfigKeys.PauseResumeHotKey, null); } catch(InvalidCastException e)
            {
                Debug.WriteLine(e);
            }

            if (pauseHotKey != null && pauseHotKey.Length > 0)
            {
                var hotkey = GlobalHotKeyManager.HotKey.FromBytes(pauseHotKey);

                try
                {
                    hotkeyMgr.RegisterHotKey(ConfigKeys.PauseResumeHotKey, hotkey, null);
                }catch(InvalidOperationException e)
                {
                    Debug.WriteLine(e);

                    //ignore for now ?
                }

            }
        }

        private static void HotkeyMgr_Updated(string arg1, GlobalHotKeyManager.HotKey arg2)
        {
            UpdateTray();
        }

        static bool HotkeyMgr_HotKeyPreview(GlobalHotKeyManager mgr, string id, GlobalHotKeyManager.HotKey hk)
        {
            if(id == ConfigKeys.PauseResumeHotKey)
            {
                Debug.WriteLine("HotKey Pressed: " + hk);
                TogglePause();
                //menuItem_pause.Text = string.Format("{0} ({1})", gestureParser.IsPaused ? "继续" : "暂停" ,hk.ToString());

                return true; //Handled
            }

            return false;
        }

        static void TogglePause()
        {
            gestureParser.TogglePause();
        }

        static void ShowTrayIcon()
        {
            trayContext = new WindowsFormsSynchronizationContext();
            componentsToDispose.Add(trayContext);
            trayIcon = CreateNotifyIcon();
            Microsoft.Win32.SystemEvents.UserPreferenceChanged += TrayThemeChanged;
            EventHandler handleBalloon = (sender, args) =>
            {
                var timer = new Timer { Interval = 1000 };
                timer.Tick += (sender_1, args_1) =>
                {
                    timer.Stop();
                    trayIcon.Visible = config.Get(ConfigKeys.TrayIconVisible, true);
                };
                timer.Start();
            };

            trayIcon.BalloonTipClosed += handleBalloon;
            trayIcon.BalloonTipClicked += handleBalloon;
            if (isFirstRun)
            {
                trayIcon.ShowBalloonTip(1000 * 10, "CrossGestures 在这里", "单击图标打开设置，右击查看菜单", ToolTipIcon.Info);
            }
            else
            {
                var showIcon = config.Get<bool?>(ConfigKeys.TrayIconVisible);
                if (showIcon.HasValue && !showIcon.Value) //隐藏
                {
                    ToggleTrayIconVisibility();
                    //trayIcon.ShowBalloonTip(10* 1000, "WGestures图标将隐藏", "按 Shift+左键+中键 恢复\n再次运行WGestures可打开设置界面", ToolTipIcon.Info);
                }
            }
            //是否检查更新
            if (!config.Get<bool?>(ConfigKeys.AutoCheckForUpdate).HasValue || config.Get<bool>(ConfigKeys.AutoCheckForUpdate))
            {
                var checkForUpdateTimer = new Timer { Interval = Constants.AutoCheckForUpdateInterval };

                checkForUpdateTimer.Tick += (sender, args) =>
                {
                    checkForUpdateTimer.Stop();
                    ScheduledUpdateCheck(sender, trayIcon);

                };
                checkForUpdateTimer.Start();
            }

            UpdateTray();
            // Registration can complete before the tray exists. Check once here
            // as well as on later hook state changes, including after upgrades.
            NotifyInputHookStatus();
        }

        static void NotifyInputHookStatus()
        {
            if (trayIcon == null || inputTracker == null) return;
            var notice = inputTracker.InputHookError;
            if (notice == lastInputHookNotice) return;
            lastInputHookNotice = notice;
            if (string.IsNullOrEmpty(notice)) return;
            trayIcon.Visible = true;
            trayIcon.ShowBalloonTip(10000, "CrossGestures 输入监听", notice, ToolTipIcon.Warning);
        }

#region event handlers
        static void menuItem_settings_Click(object sender, EventArgs eventArgs)
        {
            ShowSettings();
        }

        static void menuItem_pause_Click(object sender, EventArgs eventArgs)
        {
            TogglePause();
        }

        internal static void ConnectCtrlPanel(Win32MousePathTracker2 tracker,
            QuickPanelForm panel, SynchronizationContext context)
        {
            tracker.CtrlPanelToggleAllowed = () => panel.CanToggleFromKeyboard;
            tracker.CtrlPanelRequested += point =>
            {
                // Capture before queueing, not inside the UI callback. An
                // off/on, pause/resume or desktop transition invalidates every
                // request from the previous generation without merging taps.
                var generation = tracker.CtrlPanelGeneration;
                context.Post(state =>
                {
                    if (!panel.IsDisposed && generation == tracker.CtrlPanelGeneration &&
                        tracker.CtrlPanelInputActive && panel.CanToggleFromKeyboard)
                        panel.ToggleAt(point);
                }, null);
            };
        }

        internal static void ConnectPanelDismissal(Win32MousePathTracker2 tracker,
            QuickPanelForm panel, SynchronizationContext context)
        {
            tracker.MiddlePanelCloseRequested += () => context.Post(
                state => { if (!panel.IsDisposed && panel.CanDismiss) panel.ClosePanel(); }, null);
            panel.PanelVisibilityChanged += visible => tracker.PanelInteractionActive = visible;
            tracker.PanelSurfaceHitTest = panel.ContainsGestureSurface;
            tracker.PanelDismissalAllowed = () => panel.CanDismiss;
            tracker.PanelDismissalHitTest = panel.ContainsPopupPoint;
        }

        static void menuItem_exit_Click(object sender, EventArgs e)
        {
            gestureParser.Stop();
            Application.ExitThread();
            trayIcon.Dispose();
            trayIcon = null;
        }


#endregion

        //仅在启动一段时间后检查一次更新，
        static void ScheduledUpdateCheck(object sender, NotifyIcon tray)
        {
            if (!config.Get<bool>(ConfigKeys.AutoCheckForUpdate)) return;

            var checker = new VersionChecker(AppSettings.CheckForUpdateUrl);
            checker.Finished += info =>
            {
                var whatsNew = info.WhatsNew.Length > 50 ? info.WhatsNew.Substring(0, 50) : info.WhatsNew;

                if (info.Version != Application.ProductVersion)
                {
                    tray.BalloonTipClicked += (o, args) =>
                    {
                        if (info.Version == Application.ProductVersion) return;
                        using (var frm = new UpdateInfoForm(ConfigurationManager.AppSettings.Get(Constants.ProductHomePageAppSettingKey), info))
                        {
                            frm.ShowDialog();
                            tray.Visible = config.Get(ConfigKeys.TrayIconVisible, true);
                        }
                    };
                    if (!tray.Visible)
                    {
                        tray.Visible = true;
                    }

                    tray.ShowBalloonTip(1000 * 15, Application.ProductName + "新版本可用!", "版本:" + info.Version + "\n" + whatsNew, ToolTipIcon.Info);
                }

                checker.Dispose();
                checker = null;

                GC.Collect();
            };
            checker.ErrorHappened += e =>
            {
                Debug.WriteLine("Program.ScheduledUpdateCheck Error:" + e.Message);
                checker.Dispose();
                checker = null;

                GC.Collect();
            };

            checker.CheckAsync();
        }

        [Obsolete]
        static void ToggleTrayIconVisibility()
        {
            //如果图标当前可见， 而config中设置的值是不可见， 则说明是临时显示; 如果不是临时显示， 才需要修改config
            if (!(trayIcon.Visible && !config.Get(ConfigKeys.TrayIconVisible, true)))
            {
                config.Set(ConfigKeys.TrayIconVisible, !trayIcon.Visible);
                config.Save();
            }

            if(trayIcon.Visible)
            {
                trayIcon.ShowBalloonTip(10*1000, "CrossGestures 图标将隐藏", "按 Shift+左键+中键 恢复显示\n再次运行程序可打开设置界面", ToolTipIcon.Info);
             }else
            {
                trayIcon.Visible = true;
            }
        }

        static void ShowSettings()
        {
            if (settingsFormController != null)
            {
                settingsFormController.BringToFront();
                return;
            }
            using (settingsFormController = new SettingsFormController(config, gestureParser,
                (Win32MousePathTracker2)gestureParser.PathTracker, intentStore, gestureView, hotkeyMgr))
            {
                settingsFormController.PanelAppearanceChanged += quickPanel.RefreshAppearance;
                settingsFormController.PanelLayoutRestored += quickPanel.RefreshRestoredLayout;
                //进程如果优先为Hight，设置窗口上执行手势会响应非常迟钝（原因不明）
               //using (var proc = Process.GetCurrentProcess()) proc.PriorityClass = ProcessPriorityClass.Normal;
                settingsFormController.ShowDialog();
                //using (var proc = Process.GetCurrentProcess()) proc.PriorityClass = ProcessPriorityClass.High;
            }
            settingsFormController = null;
        }

        //用配置信息去同步自启动
        static void SyncAutoStartState()
        {
            var fact = AutoStarter.IsRegistered(Constants.AutoStartIdentifier, Application.ExecutablePath);
            var conf = config.Get<bool>(ConfigKeys.AutoStart);

            if (fact == conf && !isFirstRun) return;

            try
            {
                //可能被杀毒软件阻止
                if (conf) AutoStarter.Register(Constants.AutoStartIdentifier, Application.ExecutablePath);
                else
                {
                    AutoStarter.Unregister(Constants.AutoStartIdentifier);
                }
            }
            catch (Exception)
            {
#if DEBUG
                throw;
#endif
            }
        }

        static string GetPauseResumeHotkeyString()
        {
            var hk = hotkeyMgr.GetRegisteredHotKeyById(ConfigKeys.PauseResumeHotKey);

            if (hk != null) return hk.Value.ToString();

            return "";
        }

        static NotifyIcon CreateNotifyIcon()
        {
            var notifyIcon = new NotifyIcon();
            notifyIcon.Text = Application.ProductName +" "+ Application.ProductVersion + " by YingDev.com";

            var contextMenu1 = new ContextMenu();

            var menuItem_exit = new MenuItem() { Text = "退出" };
            menuItem_exit.Click += menuItem_exit_Click;

            menuItem_pause = new MenuItem() { Text = "暂停" };
            menuItem_pause.Click += menuItem_pause_Click;

            var menuItem_panel = new MenuItem() { Text = "弹出快捷面板" };
            menuItem_panel.Click += delegate
            {
                if (quickPanel != null && !quickPanel.IsDisposed)
                    quickPanel.ShowAt(Cursor.Position);
            };

            var menuItem_settings = new MenuItem() { Text = "设置" };
            menuItem_settings.Click += menuItem_settings_Click;

            /*var menuItem_toggleTray = new MenuItem() { Text = "隐藏 (Shift + 左键 + 中键)" };
            menuItem_toggleTray.Click += (sender, args) =>
            {
               ToggleTrayIconVisibility();
            };*/

            contextMenu1.MenuItems.AddRange(new[] { /*menuItem_toggleTray, */menuItem_pause,
                menuItem_panel, new MenuItem("-"), menuItem_settings,
                new MenuItem("-"), menuItem_exit });
            notifyIcon.Icon = GetTrayIcon(gestureParser.IsPaused);
            //notifyIcon.Text = Application.ProductName;
            notifyIcon.ContextMenu = contextMenu1;
            notifyIcon.Visible = true;
            notifyIcon.MouseClick += (sender, args) =>
            {
                if (args.Button == MouseButtons.Left)
                    ShowSettings();
            };

            //todo: move out
            gestureParser.StateChanged += GestureParser_StateChanged;


            return notifyIcon;
        }

        private static void GestureParser_StateChanged(GestureParser.State s)
        {
            UpdateTray();
        }

        private static void TrayThemeChanged(object sender, Microsoft.Win32.UserPreferenceChangedEventArgs args)
        {
            var context = trayContext;
            if (context != null) context.Post(_ => UpdateTray(), null);
        }

        private static Icon GetTrayIcon(bool paused)
        {
            // SystemUsesLightTheme controls the taskbar, independently of the
            // application's theme. Older Windows versions default to dark bars.
            var lightBackground = false;
            try
            {
                lightBackground = Convert.ToInt32(Microsoft.Win32.Registry.GetValue(
                    @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                    "SystemUsesLightTheme", 0)) != 0;
            }
            catch (Exception) { }
            if (SystemInformation.HighContrast)
                lightBackground = SystemColors.Window.GetBrightness() > 0.5f;
            if (paused) return lightBackground ? Resources.trayIcon_bw : Resources.trayIcon_bw_light;
            return lightBackground ? Resources.trayIcon : Resources.trayIcon_light;
        }

        private static void UpdateTray()
        {
            if (trayIcon == null) return;

            var hotKeyStr = GetPauseResumeHotkeyString();
            hotKeyStr = string.IsNullOrEmpty(hotKeyStr) ? "" : string.Format("({0})", hotKeyStr);
            if (gestureParser.IsPaused)
            {
                menuItem_pause.Text = "继续 " + hotKeyStr;
            }
            else
            {
                menuItem_pause.Text = "暂停 " + hotKeyStr;
            }
            trayIcon.Icon = GetTrayIcon(gestureParser.IsPaused);
        }

        static void Warning360Safe()
        {
            var proc360 = Process.GetProcessesByName("360Safe");
            var proc360Tray = Process.GetProcessesByName("360Tray");

            if(proc360.Length + proc360Tray.Length > 0)
            {
                using (var warn = new Warn360())
                {
                    warn.ShowDialog();
                }
            }
        }

        static void Dispose()
        {
            try
            {
                Microsoft.Win32.SystemEvents.UserPreferenceChanged -= TrayThemeChanged;
                trayContext = null;
                inputTracker = null;
                foreach (var disposable in componentsToDispose)
                {
                    if (disposable != null) disposable.Dispose();
                }

                componentsToDispose.Clear();
                Resources.ResourceManager.ReleaseAllResources();
            }
            finally
            {
                mutext.ReleaseMutex();
                Environment.Exit(1);
            }
        }
    }
}
