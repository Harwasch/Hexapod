using System;
using System.Drawing;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Security;
using Microsoft.Win32;
using System.Runtime.InteropServices;

internal sealed class Window : Form {
    static readonly Color Ink=Color.FromArgb(20,43,63), Muted=Color.FromArgb(69,89,106),
        Green=Color.FromArgb(0,105,91), Red=Color.FromArgb(165,51,36);
    readonly TextBox[,] fields=new TextBox[3,3];
    readonly Label[] rows=new Label[3];
    readonly Label status, heading,saveNote;
    readonly Button run,stop,open,forget,save,pair;
    readonly CheckBox shared=new CheckBox { Text="Use TapoRelay (shared)",Checked=true,
        AutoSize=true,Location=new Point(26,85) };
    readonly CheckBox login=new CheckBox { Text="Start at login",AutoSize=true,Location=new Point(26,400) };
    readonly NotifyIcon tray=new NotifyIcon {Text=Identity.Title,Icon=BridgeIcon()};
    string credential="";
    readonly PowerRequest power=new PowerRequest(SetThreadExecutionState);
    RestartPolicy local=new RestartPolicy(), hub=new RestartPolicy();
    const string RegistryPath=@"Software\Microsoft\Windows\CurrentVersion\Run";
    const string StartupName=Identity.App;
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);

    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);
    static Icon BridgeIcon() {
        using var bitmap=new Bitmap(32,32);
        using var graphics=Graphics.FromImage(bitmap);
        graphics.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        using var background=new SolidBrush(Green);
        graphics.FillEllipse(background,0,0,32,32);
        using var pen=new Pen(Color.White,3);
        graphics.DrawLines(pen,new Point[]{new(6,10),new(11,22),new(16,13),new(21,22),new(26,10)});
        var handle=bitmap.GetHicon();
        try { return (Icon)Icon.FromHandle(handle).Clone(); }
        finally { DestroyIcon(handle); }
    }

    static void Autostart(bool enable) {
        using var key=Registry.CurrentUser.CreateSubKey(RegistryPath);
        if(enable) key.SetValue(StartupName,"\""+Environment.ProcessPath+"\" --login");
        else key.DeleteValue(StartupName,false);
    }
    const string Privacy="Windows · Current user";
    bool changed;
    readonly SecureString[,] entries=new SecureString[3,3];
    readonly System.Windows.Forms.Timer monitor=new System.Windows.Forms.Timer {Interval=3500};
    Relay relay;
    CancellationTokenSource cancel;
    bool busy;
    Label Line(string s,int x,int y,int w,int h,float pt,Color color,bool bold=false) {
        var t=new Label {Text=s, Location=new Point(x,y),Size=new Size(w,h),ForeColor=color,
            Font=new Font("Segoe UI",pt,bold?FontStyle.Bold:FontStyle.Regular),UseMnemonic=false,
            TextAlign=ContentAlignment.MiddleLeft};
        Controls.Add(t);return t;
    }
    Button ActionButton(string text,int x,int w,bool primary) {
        var b=new Button { Text=text,Location=new Point(x,330),Size=new Size(w,42),FlatStyle=FlatStyle.Flat,
            BackColor=primary?Green:Color.White,ForeColor=primary?Color.White:Ink,Cursor=Cursors.Hand,
            Font=new Font("Segoe UI",10,FontStyle.Bold),UseVisualStyleBackColor=false };
        b.FlatAppearance.BorderColor=primary?Green:Color.FromArgb(195,207,216);
        Controls.Add(b);return b;
    }
    Window() {
        AutoScaleMode=AutoScaleMode.Dpi; AutoScaleDimensions=new SizeF(96,96);
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;
        ClientSize=new Size(824,465); BackColor=Color.FromArgb(246,249,251);
        Font=new Font("Segoe UI",10); ForeColor=Ink; Icon=tray.Icon;
        heading=Line("WorldOps Bridge",24,35,785,42,19,Ink,true);
        pair=ActionButton("Paste code",652,146,false);
        pair.Top=75;
        pair.Click+=async delegate {
            if (relay!=null || busy || !SaveDetails(true)) return;
            busy=true; Enabled=false;
            try {
                string code=Clipboard.GetText().Trim();
                credential=await Bridge.Pair(code);
                if (IsDisposed) return;
                try { if (Clipboard.GetText().Trim()==code) Clipboard.Clear(); } catch {}
                try { PublisherCredential.Save(credential); }
                catch {
                    credential="";
                    Warn("Credential save failed · Revoke Tapo on the web before pairing again");
                    return;
                }
                pair.Text="Paired"; pair.Enabled=false;
                status.Text="Paired"; status.ForeColor=Green;
                login.Checked=true;
            } catch {if (!IsDisposed) Warn("Pairing failed");}
            finally {busy=false;if (!IsDisposed) Enabled=true;}
        };
        Line("View",26,125,85,23,9,Muted,true);
        Line("Home IPv4 address",113,125,158,23,9,Muted,true);
        Line("Camera username",285,125,162,23,9,Muted,true);
        Line("Camera password",461,125,178,23,9,Muted,true);
        Line("Video check",652,125,150,23,9,Muted,true);
        int[] x={113,285,461},width={159,163,177};
        for (int i=0;i<3;i++) {
            int y=154+42*i;
            Line("view-0"+(i+1),26,y-2,84,31,10,Ink,true);
            for(int k=0;k<3;k++) {
                var box=new TextBox{Location=new Point(x[k],y),Width=width[k],MaxLength=k==0?15:256,
                    UseSystemPasswordChar=k==2,Font=new Font("Segoe UI",11),
                    AccessibleName="View "+(i+1)+" "+new string[]{"IP address","Camera username","Camera password"}[k],
                    TabIndex=i*3+k,AutoCompleteMode=AutoCompleteMode.None};
                fields[i,k]=box;Controls.Add(box);
                box.TextChanged+=delegate {changed=true;};
            }
            rows[i]=Line("Waiting",652,y-2,155,31,10,Muted,true);
        }
        status=Line("Ready",26,279,780,43,10,Muted);
        run=ActionButton("Start",26,168,true); run.TabIndex=9;
        open=ActionButton("Open Edge",206,131,false); open.Enabled=false;open.TabIndex=10;
        save=ActionButton("Save",349,140,false);save.TabIndex=11;
        forget=ActionButton("Forget entries",501,151,false);forget.TabIndex=12;
        stop=ActionButton("Close",664,134,false);stop.TabIndex=13;
        saveNote=Line(Privacy,460,395,338,32,9,Muted);
        Controls.Add(shared);
        shared.CheckedChanged+=delegate { changed=true; EnableCameraFields(); };
        Controls.Add(login);
        using (var key=Registry.CurrentUser.OpenSubKey(RegistryPath))
            login.Checked=key?.GetValue(StartupName)!=null;
        login.CheckedChanged+=delegate {
            try { Autostart(login.Checked); }
            catch { Warn("Login change failed"); }
        };
        tray.DoubleClick+=delegate {Show(); WindowState=FormWindowState.Normal; Activate();};
        Resize+=delegate { if(WindowState==FormWindowState.Minimized) Hide(); };
        tray.Visible=true;
        AcceptButton=run;CancelButton=stop;
        run.Click+=delegate { if (!busy) BeginChecks(); };
        open.Click+=delegate { LaunchViewer(); };
        save.Click+=delegate {
            if (relay==null && SaveDetails(true)) {
                status.Text="Saved";
                status.ForeColor=Green;SetTitle("Waiting for input");fields[0,2].Focus();
            }
        };
        stop.Click+=delegate { if(!monitor.Enabled) Close(); else Reset("Stopped",false); };
        forget.Click+=delegate {
            if (relay!=null) return;
            ClearEntries();
            foreach (TextBox box in fields) {box.Clear();box.ClearUndo();}
            changed=false;
            try {
                PublisherCredential.Forget();
                CameraSettings.Forget();
                shared.Checked=true;
                changed=false;
                login.Checked=false;
                credential=""; pair.Enabled=true;pair.Text="Paste code";
                saveNote.Text=Privacy;saveNote.ForeColor=Muted;
                status.Text="Cleared";status.ForeColor=Muted;
                SetTitle("Waiting for input");
            } catch {
                saveNote.Text="Forget failed";
                saveNote.ForeColor=Red;Warn("Forget failed");
            }
            fields[0,0].Focus();
        };
        FormClosing+=delegate {
            tray.Dispose();
            Shutdown();ClearEntries();
            foreach (TextBox box in fields) {box.Clear();box.ClearUndo();}
        };
        monitor.Tick+=delegate { if (MonitorChildren()) CheckVideo(); };
        bool loaded=LoadDetails();
        EnableCameraFields();
        Shown+=delegate {
            SetTitle("Ready");
            if (loaded && Environment.GetCommandLineArgs().Contains("--login")) {
                BeginChecks();
                if (monitor.Enabled) WindowState=FormWindowState.Minimized;
            }
        };
    }
    void EnableCameraFields() {
        foreach (TextBox box in fields) box.Enabled=!shared.Checked;
    }
    bool LoadDetails() {
        try {
            bool saved=CameraSettings.Load(out var ips,out var users,out var passwords,out bool direct);
            credential=PublisherCredential.Load();
            shared.Checked=!direct;
            if (credential.Length>0) {pair.Text="Paired";pair.Enabled=false;}
            if (!saved) return false;
            for(int i=0;i<3;i++) {
                fields[i,0].Text=ips[i];fields[i,1].Text=users[i];fields[i,2].Text=passwords[i];fields[i,2].ClearUndo();
                fields[i,0].ClearUndo();fields[i,1].ClearUndo();
            }
            status.Text="Loaded";
            if (direct) ActiveControl=fields[0,2];
            return true;
        } catch {
            saveNote.Text="Load failed";
            saveNote.ForeColor=Red;
            return false;
        } finally {changed=false;}
    }
    bool SaveDetails(bool explain) {
        var ips=new string[3];
        var users=new string[3];
        for(int i=0;!shared.Checked && i<3;i++) {
            ips[i]=Relay.LocalIP(fields[i,0].Text);
            users[i]=fields[i,1].Text;
            if (ips[i]==null || ips.Take(i).Contains(ips[i]) || users[i].Length==0) {
                if(explain) {
                    Warn("Check address and username");
                    fields[i,ips[i]==null || ips.Take(i).Contains(ips[i])?0:1].Focus();
                }
                return false;
            }
        }
        try {
            CameraSettings.Save(ips,users,Enumerable.Range(0,3).Select(i=>fields[i,2].Text).ToArray(),!shared.Checked);
            changed=false;saveNote.Text=Privacy;saveNote.ForeColor=Muted;
            return true;
        } catch {
            saveNote.Text="Save failed";
            saveNote.ForeColor=Red;
            if(explain) Warn("Save failed");
            return false;
        }
    }
    void SetTitle(string state) { Text=Identity.Title+"  |  "+state; }
    void Warn(string s) { status.Text=s;status.ForeColor=Red;SetTitle("Check inputs or ports"); }
    void Shutdown() {
        monitor.Stop();
        StopLocal();
        local=new RestartPolicy();
    }
    void StopLocal() {
        hub=new RestartPolicy();
        power.Set(false);
        busy=false;
        run.Enabled=open.Enabled=false;
        if (cancel!=null) { cancel.Cancel();cancel.Dispose();cancel=null; }
        if (relay!=null) { relay.Dispose();relay=null; }
    }
    void ClearEntries() {
        for (int i=0;i<3;i++) for (int k=0;k<3;k++) {
            var value=entries[i,k];entries[i,k]=null;
            if (value!=null) value.Dispose();
        }
    }
    void CacheEntries() {
        ClearEntries();
        for (int i=0;i<3;i++) for (int k=0;k<3;k++) {
            var value=new SecureString();
            entries[i,k]=value;
            foreach(char c in fields[i,k].Text) value.AppendChar(c);
            value.MakeReadOnly();
        }
    }
    string Entry(int i,int k) {
        var p=Marshal.SecureStringToBSTR(entries[i,k]);
        try {return Marshal.PtrToStringBSTR(p);}
        finally {Marshal.ZeroFreeBSTR(p);}
    }
    void RestoreEntries() {
        try {
            for (int i=0;i<3;i++) for (int k=0;k<3;k++) {
                var box=fields[i,k];box.Enabled=true;
                if (entries[i,k]==null) continue;
                box.Text=Entry(i,k);box.ClearUndo();
            }
        } finally {ClearEntries();}
    }
    void Reset(string message,bool error) {
        Shutdown();busy=false;
        bool edited=changed;RestoreEntries();changed=edited;forget.Enabled=true;save.Enabled=true;
        shared.Enabled=true;EnableCameraFields();
        foreach(Label label in rows) {label.Text="Waiting";label.ForeColor=Muted;}
        run.Enabled=true;run.Text="Start";pair.Enabled=credential.Length==0;open.Enabled=false;stop.Text="Close";
        heading.Text="WorldOps Bridge";
        status.Text=message;status.ForeColor=error?Red:Muted;
        SetTitle(error?"Stopped - check settings":"Stopped");fields[0,0].Focus();
    }
    bool PrepareRelay() {
        var ips=new string[3];
        for(int i=0;!shared.Checked && i<3;i++) {
            ips[i]=Relay.LocalIP(fields[i,0].Text);
            if (ips[i]==null) { Warn("Enter a private home IPv4 address for view-0"+(i+1)+"."); fields[i,0].Focus();return false; }
            if (ips.Take(i).Contains(ips[i])) { Warn("Use a different home address for each camera.");fields[i,0].Focus();return false; }
            for(int k=1;k<3;k++) if (fields[i,k].TextLength==0) {
                Warn("Complete both camera account fields for view-0"+(i+1)+".");fields[i,k].Focus();return false;
            }
        }
        if (changed && !SaveDetails(true)) return false;
        CacheEntries();
        shared.Enabled=run.Enabled=pair.Enabled=forget.Enabled=save.Enabled=false;
        foreach(TextBox box in fields) {box.Clear();box.ClearUndo();box.Enabled=false;}
        changed=false;
        stop.Text="Stop relay";monitor.Start();
        return true;
    }
    void StartRelay() {
        string[] sources=Relay.Sources(shared.Checked,Entry);
        try {
            relay=new Relay();
            relay.Start(sources);
        } finally { Array.Clear(sources,0,sources.Length); }
    }
    void ShowStatus() {
        bool publishing=Bridge.Awake(relay.State,relay.Silence);
        status.Text=credential.Length==0?"Local":!hub.Running?"Local · retrying publisher":
            publishing?"Publishing":"Connecting";
        status.ForeColor=publishing?Green:Muted;
        if (!power.Set(publishing)) status.Text+=" · Power request failed";
    }
    // Only a newly started local relay needs a new round of video checks.
    bool MonitorChildren() {
        if (!monitor.Enabled) return false;
        if (relay?.State=="revoked") {
            credential="";
            Reset("Revoked",true);
            try { PublisherCredential.Forget(); } catch { Warn("Could not remove revoked credential"); }
            pair.Text="Paste code";pair.Enabled=true;
            return false;
        }
        if (!shared.Checked) {
            // Yield camera capacity if TapoRelay starts during standalone use.
            try {
                if (Ports.LegacyListener()) {
                    Reset("TapoRelay ports in use · Select Use TapoRelay (shared)",true);
                    return false;
                }
            } catch { Reset("Cannot verify standalone mode",true);return false; }
        }
        bool wasRunning=local.Running;
        local.Check(Environment.TickCount64,StartRelay,()=>relay.Verified(),StopLocal);
        if (!local.Running) {
            status.Text=(local.Message??"Relay unavailable")+" · retrying";status.ForeColor=Red;
            heading.Text="Reconnecting";
            SetTitle("Reconnecting");
            foreach(Label label in rows) {label.Text="Waiting";label.ForeColor=Muted;}
            return false;
        }
        if (credential.Length>0)
            hub.Check(Environment.TickCount64,()=>relay.Publish(credential,!shared.Checked),relay.PublisherHealthy,relay.StopPublishing);
        ShowStatus();
        return !wasRunning;
    }
    void LaunchViewer() {
        if (relay==null) return;
        try { relay.OpenViewer(); }
        catch { Warn("Viewer unavailable"); }
    }
    void BeginChecks() {
        if (monitor.Enabled || (PrepareRelay() && MonitorChildren())) CheckVideo();
    }
    void CheckVideo() {
        cancel?.Cancel();
        cancel?.Dispose();
        cancel=new CancellationTokenSource();
        heading.Text=shared.Checked?"WorldOps Bridge · TapoRelay":"WorldOps Bridge · Direct";
        SetTitle("Loopback verified");
        run.Text="Check again";run.Enabled=open.Enabled=true;
        for (int i=0;i<3;i++) _=MonitorView(i,cancel.Token);
    }
    async Task MonitorView(int i,CancellationToken token) {
        var schedule=new VideoSchedule();
        rows[i].Text="Checking…";rows[i].ForeColor=Muted;
        try {
            while (!token.IsCancellationRequested) {
                bool ok=await VideoCheck.Check(i+1,token);
                if (token.IsCancellationRequested) return;
                rows[i].Text=ok?"● Live":"● Retrying";
                rows[i].ForeColor=ok?Green:Red;
                await Task.Delay(schedule.NextDelay(ok),token);
            }
        } catch (OperationCanceledException) when (token.IsCancellationRequested) {}
    }
    [STAThread] static void Main(string[] args) {
        if (args.Contains("--remove-autostart")) { Autostart(false);return; }
        using var instance=new Mutex(false,Identity.MutexName,out bool first);
        if (!first) return;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException+=delegate { Application.Exit(); };
        using (var form=new Window()) Application.Run(form);
    }
}
