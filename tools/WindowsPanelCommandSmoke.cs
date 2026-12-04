using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

// All executed commands belong to this temporary fixture. No user profile or
// user-authored command is read or executed by this suite.
internal static class WindowsPanelCommandSmoke
{
    const BindingFlags Members = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static;
    static Assembly app;
    static Type itemType, commandType;
    static string output;
    static int checks;
    static Exception uiError;
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll")] static extern IntPtr GetConsoleWindow();
    [DllImport("kernel32.dll")] static extern bool FreeConsole();
    static object Field(object obj, string name) { return obj.GetType().GetField(name, Members).GetValue(obj); }
    static object Property(object obj, string name) { return obj.GetType().GetProperty(name, Members).GetValue(obj); }
    static object Invoke(Type type, object obj, string name, params object[] args)
    {
        try { return type.GetMethod(name, Members).Invoke(obj, args); }
        catch(TargetInvocationException e) { throw e.InnerException ?? e; }
    }
    static object Call(object obj, string name, params object[] args) { return Invoke(obj.GetType(),obj,name,args); }
    static void Check(bool value, string message) { checks++; if(!value)throw new InvalidOperationException(message); }
    static void Pump(int ms=70)
    {
        var timer=Stopwatch.StartNew();
        do { Application.DoEvents();Thread.Sleep(2); } while(timer.ElapsedMilliseconds<ms);
        if(uiError!=null)throw new InvalidOperationException("Native UI failure",uiError);
    }
    static string Quote(string value) { return "'"+value.Replace("'","''")+"'"; }
    static object Item(string command,string file=null,string directory=null,bool? keep=false)
    {
        var value=new JObject { ["id"]="command-fixture",["label"]="运行命令测试",["type"]="command",["target"]=command };
        if(file!=null)value["commandFile"]=file;
        if(directory!=null)value["workingDirectory"]=directory;
        if(keep.HasValue)value["keepTerminalOpen"]=keep.Value;
        return value.ToObject(itemType);
    }
    static ProcessStartInfo Build(object item) { return (ProcessStartInfo)Invoke(commandType,null,"CreateStartInfo",item); }
    static string Recorder(string report) { return "& "+Quote(Assembly.GetExecutingAssembly().Location)+" '--record' "+Quote(report); }
    static JObject Run(object item,string report,bool keep)
    {
        var info=Build(item);
        Check(Path.IsPathRooted(info.FileName)&&info.FileName.EndsWith(@"WindowsPowerShell\v1.0\powershell.exe",StringComparison.OrdinalIgnoreCase),"Shell must be the system PowerShell executable");
        Check(!info.UseShellExecute&&!info.CreateNoWindow,"Command did not request a visible terminal process");
        Check(info.Arguments.Contains("-NoExit")==keep,"Keep-terminal option changed its launch meaning");
        using(var process=Process.Start(info)) {
            try {
                var wait=Stopwatch.StartNew();
                while(!File.Exists(report)&&wait.ElapsedMilliseconds<15000&&!process.HasExited)Pump();
                Check(File.Exists(report),"Temporary command recorder did not run: "+report);
                var value=JObject.Parse(File.ReadAllText(report));
                Check((long)value["consoleWindow"]!=0,"The command recorder had no terminal console");
                if(keep) { Pump(700);Check(!process.HasExited,"Default retained terminal closed after its command"); }
                else Check(process.WaitForExit(15000)&&process.ExitCode==0,"Close-after-command did not exit successfully");
                return value;
            } finally { if(!process.HasExited){process.Kill();process.WaitForExit(5000);} }
        }
    }
    static void RuntimeCases()
    {
        string directory=Path.Combine(output,"work 中文 ' & % ! $ space");Directory.CreateDirectory(directory);
        int index=0;
        foreach(string filename in new[]{"plain.txt","含空格 ' & % ! $ ( ) [ ] ;.txt","%PATH% !PATH! `$value.txt","智能 ‘ ’ ‚ ‛ “ ” „ 引号.txt"}) {
            var file=Path.Combine(directory,filename);File.WriteAllText(file,"fixture");
            foreach(string marker in new[]{"{file}","'{file}'","\"{file}\"",""}) {
                var report=Path.Combine(output,"argv-"+(index++)+".json");
                var item=Item(Recorder(report)+(marker.Length>0?" "+marker:""),file);
                var result=Run(item,report,false);
                Check(((JArray)result["arguments"]).Count==1&&(string)result["arguments"][0]==file,"A selected file was split, expanded or changed");
                Check((string)result["workingDirectory"]==directory,"Selected-file parent was not the default working directory");
            }
        }
        var explicitDirectory=Path.Combine(output,"explicit directory");Directory.CreateDirectory(explicitDirectory);
        var directReport=Path.Combine(output,"direct.json");
        var direct=Run(Item(Recorder(directReport)+" 'literal % ! & 中文'",directory:explicitDirectory),directReport,false);
        Check((string)direct["arguments"][0]=="literal % ! & 中文"&&(string)direct["workingDirectory"]==explicitDirectory,
            "Direct command or explicit working directory changed");
        var retainedReport=Path.Combine(output,"retained.json");
        var retained=Run(Item(Recorder(retainedReport),keep:null),retainedReport,true);
        Check((string)retained["workingDirectory"]==Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),"No-file command did not start at the user home");
        var exitReport=Path.Combine(output,"explicit-exit.json");
        var exitInfo=Build(Item(Recorder(exitReport)+"; exit 0",keep:true));
        using(var process=Process.Start(exitInfo)) {
            try { Check(process.WaitForExit(15000)&&process.ExitCode==0&&File.Exists(exitReport),"Explicit user exit was not respected with retained terminal"); }
            finally { if(!process.HasExited)process.Kill(); }
        }
        foreach(var invalid in new[]{Item("Write-Output {file}"),Item("Write-Output {file}",Path.Combine(output,"missing-file")),
            Item("Get-Date",directory:Path.Combine(output,"missing-directory"))}) {
            bool rejected=false;try{Build(invalid);}catch(InvalidDataException){rejected=true;}catch(FileNotFoundException){rejected=true;}catch(DirectoryNotFoundException){rejected=true;}
            Check(rejected,"Invalid command launch was not rejected before starting a process");
        }
    }
    static void Layout(Control parent)
    {
        foreach(Control child in parent.Controls) {
            if(!child.Visible)continue;
            Check(parent.ClientRectangle.Contains(child.Bounds),"Command editor control was clipped: "+child.GetType().Name+" "+child.Text);
            Layout(child);
        }
    }
    static void UiCases()
    {
        var file=Path.Combine(output,"editor file ' & %.txt");File.WriteAllText(file,"fixture");
        var report=Path.Combine(output,"ui-execute.json");
        var command="  "+Recorder(report)+" {file}\n";
        object saved=null;
        using(var editor=(Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.PanelItemDialog"),new object[]{null,"command"})) {
            editor.Show();Pump();
            Check(((CheckBox)Field(editor,"_keepTerminalOpen")).Checked,"New command must retain its terminal by default");
            Check(!((CheckBox)Field(editor,"_runAsAdministrator")).Visible&&!((CheckBox)Field(editor,"_activateIfRunning")).Visible,
                "Application-only options appeared on the command editor");
            ((TextBox)Field(editor,"_target")).Text=command;
            ((TextBox)Field(editor,"_commandFile")).Text=file;
            ((TextBox)Field(editor,"_workingDirectory")).Text=output;
            ((CheckBox)Field(editor,"_keepTerminalOpen")).Checked=false;
            Layout(editor);
            using(var image=new Bitmap(editor.Width,editor.Height)){editor.DrawToBitmap(image,new Rectangle(Point.Empty,image.Size));image.Save(Path.Combine(output,"command-editor.png"),ImageFormat.Png);}
            Call(editor,"SaveClick",null,EventArgs.Empty);
            saved=Property(editor,"ResultItem");
            Check(saved!=null&&!File.Exists(report),"Saving a command executed it or failed to produce an item");
            Check((string)Property(saved,"Target")==command&&(string)Property(saved,"CommandFile")==file&&!(bool)Property(saved,"KeepTerminalOpen"),"Editor changed command fields");
        }
        using(var editor=(Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.PanelItemDialog"),new object[]{saved,null})) {
            editor.Show();Pump();
            Check(((TextBox)Field(editor,"_target")).Text==command&&((TextBox)Field(editor,"_commandFile")).Text==file&&
                ((TextBox)Field(editor,"_workingDirectory")).Text==output&&!((CheckBox)Field(editor,"_keepTerminalOpen")).Checked,"Command edit did not restore all fields");
            var type=(ComboBox)Field(editor,"_type");type.SelectedIndex=3;Pump();
            Check(!((TextBox)Field(editor,"_commandFile")).Visible,"Command fields leaked into URL editor");
            type.SelectedIndex=4;Pump();Check(((TextBox)Field(editor,"_commandFile")).Visible&&!((CheckBox)Field(editor,"_keepTerminalOpen")).Checked,"Type round trip lost command UI state");
            editor.Close();
        }
        using(var panel=(Form)Activator.CreateInstance(app.GetType("WGestures.App.QuickPanel.QuickPanelForm"),new object[]{new Func<string>(()=>"graphite")})) {
            var errors=new List<string>();panel.GetType().GetProperty("NotifyError").SetValue(panel,new Action<string>(errors.Add));
            Call(panel,"ShowAt",new Point(500,400));Pump();
            var tile=((Button[])Field(panel,"_tiles"))[0];Call(panel,"ShowItemMenu",tile,0,null);Pump();
            var menu=(ContextMenuStrip)Property(panel,"ActiveItemMenu");
            Check(menu.Items.OfType<ToolStripMenuItem>().Any(i=>i.Text=="运行命令"),"Empty-slot menu is missing Run Command");
            menu.Close();Pump();Call(panel,"ClosePanel");Call(panel,"Execute",saved);
            var wait=Stopwatch.StartNew();while(!File.Exists(report)&&wait.ElapsedMilliseconds<15000)Pump();
            Check(errors.Count==0&&File.Exists(report),"Panel Execute did not launch the saved command: "+string.Join(";",errors));
            var result=JObject.Parse(File.ReadAllText(report));Check((string)result["arguments"][0]==file,"Panel launch changed the selected file");
        }
    }
    [STAThread] static int Main(string[] args)
    {
        if(args.Length>=2&&args[0]=="--record") {
            File.WriteAllText(args[1],JsonConvert.SerializeObject(new {arguments=args.Skip(2).ToArray(),workingDirectory=Environment.CurrentDirectory,
                consoleWindow=GetConsoleWindow().ToInt64()},Formatting.Indented),new UTF8Encoding(false));return 0;
        }
        if(args.Length!=2)return 2;
        output=Path.GetFullPath(args[1]);Directory.CreateDirectory(output);
        Environment.SetEnvironmentVariable("CROSSGESTURES_USER_DATA_DIRECTORY",Path.Combine(output,"profile"));
        Environment.SetEnvironmentVariable("CROSSGESTURES_SKIP_AUTOSTART","1");
        try {
            // Match the production GUI process: new PowerShell children must
            // receive a console without inheriting one from this test runner.
            FreeConsole();
            SetProcessDPIAware();Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            Application.ThreadException+=(s,e)=>uiError=e.Exception;Control.CheckForIllegalCrossThreadCalls=true;
            app=Assembly.LoadFrom(Path.GetFullPath(args[0]));itemType=app.GetType("WGestures.App.QuickPanel.PanelItem");commandType=app.GetType("WGestures.App.QuickPanel.PanelCommand");
            RuntimeCases();UiCases();
            File.WriteAllText(Path.Combine(output,"result.json"),JsonConvert.SerializeObject(new {passed=true,checks,shell="Windows PowerShell",temporaryFixtureOnly=true},Formatting.Indented));
            Console.WriteLine("Windows command checks passed: "+checks);return 0;
        } catch(Exception e) {
            File.WriteAllText(Path.Combine(output,"result.json"),JsonConvert.SerializeObject(new {passed=false,checks,error=e.ToString()},Formatting.Indented));
            Console.Error.WriteLine(e);return 1;
        }
    }
}
