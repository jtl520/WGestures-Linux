using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace WGestures.Common.OsSpecific.Windows
{
    // OS version numbers may be virtualized by manifests. Probe the APIs we use.
    public static class RuntimeCapabilities
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr GetModuleHandle(string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr LoadLibraryEx(string name, IntPtr file, uint flags);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, ExactSpelling = true)]
        private static extern IntPtr GetProcAddress(IntPtr module, string name);

        [DllImport("kernel32.dll")]
        private static extern bool FreeLibrary(IntPtr module);

        public static bool HasApi(string module, string entryPoint)
        {
            IntPtr loaded = IntPtr.Zero;
            try
            {
                var handle = GetModuleHandle(module);
                if (handle == IntPtr.Zero)
                {
                    // Full system-directory path, never search the working directory.
                    loaded = LoadLibraryEx(System.IO.Path.Combine(Environment.SystemDirectory, module),
                        IntPtr.Zero, 0);
                    handle = loaded;
                }
                return handle != IntPtr.Zero && GetProcAddress(handle, entryPoint) != IntPtr.Zero;
            }
            catch (DllNotFoundException) { return false; }
            catch (EntryPointNotFoundException) { return false; }
            finally { if (loaded != IntPtr.Zero) FreeLibrary(loaded); }
        }

        public static Dictionary<string, bool> Probe(Func<string, string, bool> hasApi = null)
        {
            if (hasApi == null) hasApi = HasApi;
            return new Dictionary<string, bool> {
                { "mouseKeyboardHooks", hasApi("user32.dll", "SetWindowsHookExW") &&
                    hasApi("user32.dll", "CallNextHookEx") && hasApi("user32.dll", "UnhookWindowsHookEx") },
                { "inputInjection", hasApi("user32.dll", "SendInput") },
                { "windowControl", hasApi("user32.dll", "GetForegroundWindow") &&
                    hasApi("user32.dll", "SetWindowPos") },
                { "windowMessageFilter", hasApi("user32.dll", "ChangeWindowMessageFilterEx") },
                { "processMessageFilter", hasApi("user32.dll", "ChangeWindowMessageFilter") },
                { "perMonitorDpi", hasApi("shcore.dll", "GetDpiForMonitor") }
            };
        }

        public static string[] MissingRequired(IDictionary<string, bool> capabilities)
        {
            var missing = new List<string>();
            foreach (var name in new[] { "mouseKeyboardHooks", "inputInjection", "windowControl" })
            {
                bool available;
                if (!capabilities.TryGetValue(name, out available) || !available) missing.Add(name);
            }
            return missing.ToArray();
        }
    }
}
