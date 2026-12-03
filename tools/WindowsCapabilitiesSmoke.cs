using System;
using WGestures.Common.OsSpecific.Windows;

internal static class WindowsCapabilitiesSmoke
{
    private static void Require(bool value, string message)
    {
        if (!value) throw new Exception(message);
    }

    public static int Main()
    {
        var all = RuntimeCapabilities.Probe((module, api) => true);
        Require(RuntimeCapabilities.MissingRequired(all).Length == 0, "Available APIs rejected");
        var oldApis = RuntimeCapabilities.Probe((module, api) =>
            api != "ChangeWindowMessageFilterEx" && api != "GetDpiForMonitor");
        Require(RuntimeCapabilities.MissingRequired(oldApis).Length == 0, "Optional APIs blocked startup");
        Require(oldApis["processMessageFilter"] && !oldApis["windowMessageFilter"], "Legacy filter fallback missing");
        var broken = RuntimeCapabilities.Probe((module, api) => api != "SendInput");
        Require(Array.IndexOf(RuntimeCapabilities.MissingRequired(broken), "inputInjection") >= 0,
            "Missing input API was accepted");
        Require(RuntimeCapabilities.MissingRequired(RuntimeCapabilities.Probe((module, api) => false)).Length == 3,
            "Absent backend was accepted");
        Console.WriteLine("Windows capability selection: 4 cases passed");
        return 0;
    }
}
