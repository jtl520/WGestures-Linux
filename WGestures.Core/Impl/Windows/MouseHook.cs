using System;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
using WGestures.Common.OsSpecific.Windows;
using WGestures.Common;
using Win32;
using System.Windows.Forms;
using System.ComponentModel;
using System.Runtime.InteropServices;

namespace WGestures.Core.Impl.Windows
{
    internal class MouseKeyboardHook : IDisposable
    {
        const int WM_HOOK_TIMEOUT = (int)User32.WM.WM_USER + 1;

        public bool IsDisposed { get; private set; }
        private IntPtr _hookId;
        private int _moveTraceCounter;
        private IntPtr _kbdHookId;
        private uint _hookThreadNativeId;
        private Thread _hookThread;
        private readonly object _lifecycleSync = new object();
        private readonly ManualResetEventSlim _initializationCompleted = new ManualResetEventSlim(false);
        private volatile bool _stopRequested;

        internal sealed class HookStatus
        {
            public readonly bool MouseInstalled, KeyboardInstalled, InitializationCompleted;
            public readonly string MouseError, KeyboardError;
            public HookStatus(bool mouse, bool keyboard, bool initialized, string mouseError, string keyboardError)
            {
                MouseInstalled = mouse; KeyboardInstalled = keyboard; InitializationCompleted = initialized;
                MouseError = mouseError; KeyboardError = keyboardError;
            }
        }
        private HookStatus _status = new HookStatus(false, false, false, null, null);
        internal HookStatus Status { get { return Volatile.Read(ref _status); } }
        internal event Action StatusChanged;

        private Native.LowLevelMouseHookProc _mouseHookProc;
        private Native.LowLevelKeyboardHookProc _kbdHookProc;

        public class MouseHookEventArgs : EventArgs
        {
            public MouseMsg Msg { get; private set; }
            public int X { get; private set; }
            public int Y { get; private set; }

            public Point Pos => new Point() { X = X, Y = Y };

            public IntPtr wParam;
            public IntPtr lParam;

            public bool Handled { get; set; }

            public MouseHookEventArgs(MouseMsg msg, int x, int y,IntPtr wParam, IntPtr lParam)
            {
                Msg = msg;
                X = x;
                Y = y;

                this.wParam = wParam;
                this.lParam = lParam;
            }
        }

        public class KeyboardHookEventArgs : EventArgs
        {
            public KeyboardEventType Type;
            public IntPtr wParam;
            public Native.KBDLLHOOKSTRUCT lParam;
            public Keys key;
            public bool Handled;

            public KeyboardHookEventArgs(KeyboardEventType type, Keys key, IntPtr wParam, Native.KBDLLHOOKSTRUCT lParam)
            {
                Type = type;
                this.wParam = wParam;
                this.lParam = lParam;
                this.key = key;
            }
        }

        public delegate void MouseHookEventHandler(MouseHookEventArgs e);
        public delegate void KeyboardHookEventHandler(KeyboardHookEventArgs e);

        public event MouseHookEventHandler MouseHookEvent;
        public event KeyboardHookEventHandler KeyboardHookEvent;
        public event Func<Native.MSG,bool> GotMessage;


        public MouseKeyboardHook()
        {
            _mouseHookProc = MouseHookProc;
            _kbdHookProc = KeyboardHookProc;
        }

        private static string InstallError(string device, int error)
        {
            return device + "监听安装失败（Windows 错误 " + error + "：" +
                new Win32Exception(error).Message + "）。请退出旧版，在当前已解锁桌面通过开始菜单重新启动 CrossGestures 并完成管理员授权；" +
                "若仍失败，请检查安全软件或组织策略的拦截记录，允许 CrossGestures 后重试。";
        }

        private void PublishStatus(bool initialized, string mouseError, string keyboardError)
        {
            Volatile.Write(ref _status, new HookStatus(_hookId != IntPtr.Zero, _kbdHookId != IntPtr.Zero,
                initialized, mouseError, keyboardError));
            var changed = StatusChanged;
            if (changed != null)
            {
                try { changed(); }
                catch (Exception error) { Trace.WriteLine("Hook status notification failed: " + error); }
            }
        }

        private void _install()
        {
            string mouseError = null, keyboardError = null;
            try
            {
                int error;
                _hookId = Native.SetMouseHook(_mouseHookProc, out error);
                if (_hookId == IntPtr.Zero) mouseError = InstallError("鼠标", error);
            }
            catch (Exception error) { mouseError = "鼠标监听安装失败：" + error.Message + "。请重新安装 CrossGestures 后重试。"; }
            try
            {
                int error;
                _kbdHookId = Native.SetKeyboardHook(_kbdHookProc, out error);
                if (_kbdHookId == IntPtr.Zero) keyboardError = InstallError("键盘", error);
            }
            catch (Exception error) { keyboardError = "键盘监听安装失败：" + error.Message + "。请重新安装 CrossGestures 后重试。"; }
            // A keyboard registration failure must not discard a working mouse hook.
            // This records registration, not proof that physical input is delivered.
            PublishStatus(true, mouseError, keyboardError);
            Trace.WriteLine("CrossGestures hooks installed: mouse=" + _hookId + ", keyboard=" + _kbdHookId);
        }

        private void Unhook(IntPtr handle)
        {
            if (handle == IntPtr.Zero) return;
            try
            {
                if (!Native.UnhookWindowsHookEx(handle))
                    Trace.WriteLine("CrossGestures hook cleanup failed: " + Marshal.GetLastWin32Error());
            }
            catch (Exception error) { Trace.WriteLine("CrossGestures hook cleanup failed: " + error); }
        }

        private void _uinstall()
        {
            var hookId = _hookId;
            var kbdHookId = _kbdHookId;
            _hookId = IntPtr.Zero;
            _kbdHookId = IntPtr.Zero;
            // Always attempt both, even when one is absent or already removed by Windows.
            Unhook(hookId);
            Unhook(kbdHookId);
        }

        public bool WaitForInitialization(int milliseconds)
        {
            return _initializationCompleted.Wait(milliseconds);
        }

        private void Run()
        {
            try
            {
                // Force creation of the message queue before exposing its thread ID.
                // A concurrent Uninstall either posts WM_CLOSE or sets the stop flag
                // which is checked below; an immediate stop cannot lose its message.
                Native.MSG queued;
                Native.PeekMessage(out queued, IntPtr.Zero, 0, 0, 0);
                lock (_lifecycleSync) _hookThreadNativeId = Native.GetCurrentThreadId();
                if (_stopRequested) return;
                _install();
                _initializationCompleted.Set();
                while (!_stopRequested && (_hookId != IntPtr.Zero || _kbdHookId != IntPtr.Zero))
                {
                    Native.MSG msg;
                    if (Native.GetMessage(out msg, IntPtr.Zero, 0, 0) <= 0) break;
                    if (_stopRequested || msg.message == (uint)User32.WM.WM_CLOSE) break;
                    if (msg.message == WM_HOOK_TIMEOUT)
                    {
                        _uinstall();
                        _install();
                    }
                    if (GotMessage != null && !GotMessage(msg)) break;
                }
                if (!_stopRequested && (_hookId != IntPtr.Zero || _kbdHookId != IntPtr.Zero))
                {
                    var stopped = "输入监听线程意外停止，请退出并重新启动 CrossGestures。";
                    PublishStatus(true, Status.MouseError ?? stopped, Status.KeyboardError ?? stopped);
                }
            }
            catch (Exception error)
            {
                var notice = "输入监听线程停止：" + error.Message + "。请退出并重新启动 CrossGestures。";
                PublishStatus(true, notice, notice);
                Trace.WriteLine(notice);
            }
            finally
            {
                _uinstall();
                var previous = Status;
                PublishStatus(previous.InitializationCompleted, previous.MouseError,
                    previous.KeyboardError);
                _initializationCompleted.Set();
                lock (_lifecycleSync) _hookThreadNativeId = 0;
            }
        }

        public void Install()
        {
            lock (_lifecycleSync)
            {
                if (IsDisposed) throw new ObjectDisposedException("MouseKeyboardHook");
                if (_hookThread != null && _hookThread.IsAlive)
                    throw new InvalidOperationException("钩子已经安装了");
                _stopRequested = false;
                _initializationCompleted.Reset();
                Volatile.Write(ref _status, new HookStatus(false, false, false, null, null));
                _hookThread = new Thread(Run) {
                    IsBackground = true, Priority = ThreadPriority.Highest, Name = "MouseHook钩子线程" };
                _hookThread.Start();
            }
        }

        public void Uninstall()
        {
            Thread thread;
            uint threadId;
            lock (_lifecycleSync)
            {
                _stopRequested = true;
                thread = _hookThread;
                threadId = _hookThreadNativeId;
            }
            if (thread == null) return;
            // Handle partial registration too: a missing keyboard hook must not
            // leave the mouse hook or its message thread running after shutdown.
            if (thread.IsAlive && threadId != 0)
                Native.PostThreadMessage(threadId, (uint)User32.WM.WM_CLOSE, UIntPtr.Zero, IntPtr.Zero);
            if (thread != Thread.CurrentThread && !thread.Join(3000))
                throw new TimeoutException("等待输入监听线程结束超时，请退出并重新启动 CrossGestures。");
            lock (_lifecycleSync)
            {
                if (_hookThread == thread && !thread.IsAlive) _hookThread = null;
            }
        }

        protected virtual IntPtr MouseHookProc(int nCode, IntPtr wParam, IntPtr lParam)
        {
            if (nCode < 0)
            {
                Debug.WriteLine("nCode < 0 ??");
                return Native.CallNextHookEx(_hookId, nCode, wParam, lParam);
            }

            //注意：用这个API来过的鼠标位置，不会出现在迅雷上坐标值变为一半的问题。
            Native.POINT curPos;
            Native.GetCursorPos(out curPos);
            //Debug.WriteLine(wParam);
            var args = new MouseHookEventArgs((MouseMsg)wParam, curPos.x, curPos.y,wParam,lParam);
            if (args.Msg == MouseMsg.WM_RBUTTONDOWN || args.Msg == MouseMsg.WM_RBUTTONUP ||
                args.Msg == MouseMsg.WM_MBUTTONDOWN || args.Msg == MouseMsg.WM_MBUTTONUP ||
                args.Msg == MouseMsg.WM_XBUTTONDOWN || args.Msg == MouseMsg.WM_XBUTTONUP)
            {
                Trace.WriteLine("CrossGestures mouse hook: " + args.Msg + " at " + args.X + "," + args.Y);
            }
            else if (args.Msg == MouseMsg.WM_MOUSEMOVE)
            {
                // 移动事件限流记录，用于诊断"手势轨迹丢失"类问题。
                if (++_moveTraceCounter >= 10)
                {
                    _moveTraceCounter = 0;
                    Trace.WriteLine("CrossGestures mouse hook: WM_MOUSEMOVE at " + args.X + "," + args.Y);
                }
            }

            try
            {
                if (MouseHookEvent != null)
                {
                    var timeBefore = DateTime.UtcNow;

                    MouseHookEvent(args);

                    var timeElapsed = DateTime.UtcNow - timeBefore;
                    //Debug.WriteLine("MouseHookEvent used time: " + timeElapsed.TotalMilliseconds);

                    //如果用了太长时间，则假定卡住了，重新安装
                    if(timeElapsed.TotalMilliseconds > 1000)
                    {
                        Debug.WriteLine("MouseHookEvent消耗了太多时间，假定hook已失效；重新安装ing...");
                        Native.PostThreadMessage(_hookThreadNativeId, WM_HOOK_TIMEOUT, UIntPtr.Zero, IntPtr.Zero);
                    }

                }
            }
            catch(Exception e)
            {
                Debug.WriteLine("MouseHookEvent中发生了未处理的异常，并且冒泡到了MouseHookProc。这是不应该出现的。"+e);
            }

            return args.Handled ?  new IntPtr(-1) : Native.CallNextHookEx(_hookId, nCode, wParam, lParam);
        }

        protected virtual IntPtr KeyboardHookProc(int code, IntPtr wParam, IntPtr lParam)
        {
            if (code < 0)
                return Native.CallNextHookEx(_kbdHookId, code, wParam, lParam);

            if (KeyboardHookEvent != null)
            {
                var hookData = (Native.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(
                    lParam, typeof(Native.KBDLLHOOKSTRUCT));
                var key = (Keys)hookData.vkCode;
                KeyboardEventType type;
                var message = wParam.ToInt32();

                if (message == (int)User32.WM.WM_KEYDOWN ||
                    message == (int)User32.WM.WM_SYSKEYDOWN)
                {
                    type = KeyboardEventType.KeyDown;
                }
                else if (message == (int)User32.WM.WM_KEYUP ||
                         message == (int)User32.WM.WM_SYSKEYUP)
                {
                    type = KeyboardEventType.KeyUp;
                }
                else
                {
                    return Native.CallNextHookEx(_kbdHookId, code, wParam, lParam);
                }

                var args = new KeyboardHookEventArgs(type, key, wParam, hookData);
                KeyboardHookEvent(args);

                if (args.Handled) return new IntPtr(1);

            }

            return Native.CallNextHookEx(_kbdHookId, code, wParam, lParam);
        }

        #region dispose
            //If the method is invoked from the finalizer (disposing is false),
            //other objects should not be accessed.
            //The reason is that objects are finalized in an unpredictable order and so they,
            //or any of their dependencies, might already have been finalized.
        protected virtual void Dispose(bool disposing)
        {
            if (IsDisposed) return;

            if (disposing)
            {
                Uninstall();
            }
            else
            {
                try { Uninstall(); }
                catch (Exception error) { Trace.WriteLine(error); }
            }

            IsDisposed = true;
        }

        public void Dispose()
        {
            Dispose(true);
            GC.SuppressFinalize(this);
        }

        ~MouseKeyboardHook()
        {
            Dispose(false);
        }
        #endregion
    }

    public enum MouseMsg
    {
        WM_LBUTTONDOWN = 0x0201,
        WM_LBUTTONUP = 0x0202,
        WM_MOUSEMOVE = 0x0200,

        WM_MOUSEWHEEL = 0x020A,
        WM_MBUTTONDOWN = 0x0207,
        WM_MBUTTONUP = 0X0208,

        WM_RBUTTONDOWN = 0x0204,
        WM_RBUTTONUP = 0x0205,

        WM_XBUTTONDOWN = 0x020B,
        WM_XBUTTONUP = 0x020C
    }

    public enum KeyboardEventType
    {
        KeyDown, KeyUp
    }

    public enum XButtonNumber
    {
        One = 1, Two = 2
    }

}
