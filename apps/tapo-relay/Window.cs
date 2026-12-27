using System;
using System.Drawing;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Security;
using System.Runtime.InteropServices;

internal sealed class Window : Form {
    static readonly Color Ink=Color.FromArgb(20,43,63), Muted=Color.FromArgb(69,89,106),
        Green=Color.FromArgb(0,105,91), Red=Color.FromArgb(165,51,36);
    readonly TextBox[,] fields=new TextBox[3,3];
    readonly Label[] rows=new Label[3];
    readonly Label status, heading,saveNote;
    readonly Button run,stop,open,forget,save;
    const string Privacy="Passwords stay in memory until you close this window. Forget entries also removes saved details.";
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
        Font=new Font("Segoe UI",10); ForeColor=Ink; Icon=SystemIcons.Application;
        Line("TAPO   /   LOCAL VIEWER",26,15,470,23,9,Green,true);
        Line("go2rtc   1.10.0",687,15,130,23,9,Muted);
        heading=Line("Connect your three cameras",24,41,785,42,19,Ink,true);
        Line("All three IP addresses and usernames save on Start or close. You can also save them without passwords.",26,85,788,26,10,Muted);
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
                if (k<2) box.TextChanged+=delegate {changed=true;};
            }
            rows[i]=Line("Waiting",652,y-2,155,31,10,Muted,true);
        }
        status=Line("Enter all three sets of details, then select Start and check.",26,279,780,43,10,Muted);
        run=ActionButton("Start and check",26,168,true); run.TabIndex=9;
        open=ActionButton("Open Edge",206,131,false); open.Enabled=false;open.TabIndex=10;
        save=ActionButton("Save details",349,140,false);save.TabIndex=11;
        forget=ActionButton("Forget entries",501,151,false);forget.TabIndex=12;
        stop=ActionButton("Close",664,134,false);stop.TabIndex=13;
        Line("RealityView can read live frames while the relay runs. Stop relay ends both local listeners.",26,381,782,28,9,Muted,true);
        saveNote=Line(Privacy,26,407,782,28,9,Muted);
        AcceptButton=run;CancelButton=stop;
        run.Click+=async delegate { if (!busy) await BeginChecks(); };
        open.Click+=delegate { LaunchViewer(); };
        save.Click+=delegate {
            if (relay==null && SaveDetails(true)) {
                status.Text="IP addresses and usernames saved for your Windows account. Passwords are not saved.";
                status.ForeColor=Green;SetTitle("Waiting for input");fields[0,2].Focus();
            }
        };
        stop.Click+=delegate { if(relay==null) Close(); else Reset("Relay stopped. Both local listeners were closed.",false); };
        forget.Click+=delegate {
            if (relay!=null) return;
            ClearEntries();
            foreach (TextBox box in fields) {box.Clear();box.ClearUndo();}
            changed=false;
            try {
                CameraSettings.Forget();
                saveNote.Text=Privacy;saveNote.ForeColor=Muted;
                status.Text="Saved details and current entries cleared.";status.ForeColor=Muted;
                SetTitle("Waiting for input");
            } catch {
                saveNote.Text="The saved file could not be removed. Close other launchers and try Forget entries again.";
                saveNote.ForeColor=Red;Warn("Fields cleared. Saved details may still be on this laptop.");
            }
            fields[0,0].Focus();
        };
        FormClosing+=delegate {
            if (relay==null && changed) SaveDetails(false);
            Shutdown();ClearEntries();
            foreach (TextBox box in fields) {box.Clear();box.ClearUndo();}
        };
        monitor.Tick+=delegate {
            if (relay==null) return;
            try { if (relay.Verified()) return; } catch {}
            Reset("Listener verification failed. The relay has been stopped.",true);
        };
        LoadDetails();
        Shown+=delegate {
            SetTitle("Waiting for input");
            try { Ports.CheckFree(); Relay.ApplyPendingPlayer(); fields[0,fields[0,0].TextLength==0?0:2].Focus(); }
            catch(SafeError e) { Warn(e.Message); }
            catch { Warn("Could not check local ports. Try again."); }
        };
    }
    void LoadDetails() {
        try {
            string[] ips,users;
            if (!CameraSettings.Load(out ips,out users)) return;
            for(int i=0;i<3;i++) {
                fields[i,0].Text=ips[i];fields[i,1].Text=users[i];
                fields[i,0].ClearUndo();fields[i,1].ClearUndo();
            }
            status.Text="Saved details loaded. Enter all three camera passwords, then select Start and check.";
            ActiveControl=fields[0,2];
        } catch {
            saveNote.Text="Saved details could not be loaded. Re-enter them to replace the file, or select Forget entries.";
            saveNote.ForeColor=Red;
        } finally {changed=false;}
    }
    bool SaveDetails(bool explain) {
        var ips=new string[3];
        var users=new string[3];
        for(int i=0;i<3;i++) {
            ips[i]=Relay.LocalIP(fields[i,0].Text);
            users[i]=fields[i,1].Text;
            if (ips[i]==null || ips.Take(i).Contains(ips[i]) || users[i].Length==0) {
                if(explain) {
                    Warn("Enter a unique private IPv4 address and a camera username for each view.");
                    fields[i,ips[i]==null || ips.Take(i).Contains(ips[i])?0:1].Focus();
                }
                return false;
            }
        }
        try {
            CameraSettings.Save(ips,users);
            changed=false;saveNote.Text=Privacy;saveNote.ForeColor=Muted;
            return true;
        } catch {
            saveNote.Text="Could not save these details. Check access to the private launcher folder and try again.";
            saveNote.ForeColor=Red;
            if(explain) Warn("The settings were not saved.");
            return false;
        }
    }
    void SetTitle(string state) { Text="Tapo relay  |  "+state; }
    void Warn(string s) { status.Text=s;status.ForeColor=Red;SetTitle("Check inputs or ports"); }
    void Shutdown() {
        monitor.Stop();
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
    void RestoreEntries() {
        try {
            for (int i=0;i<3;i++) for (int k=0;k<3;k++) {
                var box=fields[i,k];box.Enabled=true;
                var value=entries[i,k];
                if (value==null) continue;
                var p=Marshal.SecureStringToBSTR(value);
                try {box.Text=Marshal.PtrToStringBSTR(p);box.ClearUndo();}
                finally {Marshal.ZeroFreeBSTR(p);}
            }
        } finally {ClearEntries();}
    }
    void Reset(string message,bool error) {
        Shutdown();busy=false;
        bool edited=changed;RestoreEntries();changed=edited;forget.Enabled=true;save.Enabled=true;
        foreach(Label label in rows) {label.Text="Waiting";label.ForeColor=Muted;}
        run.Enabled=true;run.Text="Start and check";open.Enabled=false;stop.Text="Close";
        heading.Text="Connect your three cameras";
        status.Text=message;status.ForeColor=error?Red:Muted;
        SetTitle(error?"Stopped - check settings":"Stopped");fields[0,0].Focus();
    }
    bool StartRelay() {
        string[] sources=new string[3];
        try {
            var ips=new string[3];
            for(int i=0;i<3;i++) {
                ips[i]=Relay.LocalIP(fields[i,0].Text);
                if (ips[i]==null) { Warn("Enter a private home IPv4 address for view-0"+(i+1)+"."); fields[i,0].Focus();return false; }
                if (ips.Take(i).Contains(ips[i])) { Warn("Use a different home address for each camera.");fields[i,0].Focus();return false; }
                for(int k=1;k<3;k++) if (fields[i,k].TextLength==0) {
                    Warn("Complete both camera account fields for view-0"+(i+1)+".");fields[i,k].Focus();return false;
                }
            }
            Ports.CheckFree();
            for(int i=0;i<3;i++) sources[i]=Relay.Source(ips[i],fields[i,1].Text,fields[i,2].Text);
            relay=new Relay();
            relay.Start(sources);
            if (changed) SaveDetails(false);
            CacheEntries();forget.Enabled=false;save.Enabled=false;
            foreach(TextBox box in fields) {box.Clear();box.ClearUndo();box.Enabled=false;}
            changed=false;
            stop.Text="Stop relay";monitor.Start();
            return true;
        } catch (SafeError e) {Shutdown();ClearEntries();Warn(e.Message);}
          catch { Shutdown();ClearEntries();Warn("Unable to start or verify the relay. Check the local installation and ports."); }
        finally { Array.Clear(sources,0,sources.Length); }
        return false;
    }
    void LaunchViewer() {
        if (relay==null) return;
        try { relay.OpenViewer(); }
        catch { Warn("Could not open the viewer. Check Edge and the local relay files."); }
    }
    async Task<bool> One(int i,CancellationToken token) {
        bool ok=await VideoCheck.Check(i+1,token);
        if (!token.IsCancellationRequested) {
            rows[i].Text=ok?"H.264 verified":"No H.264";
            rows[i].ForeColor=ok?Green:Red;
        }
        return ok;
    }
    async Task BeginChecks() {
        busy=true;run.Enabled=false;open.Enabled=false;
        if (relay==null && !StartRelay()) {busy=false;run.Enabled=true;return;}
        if (cancel!=null) cancel.Dispose();
        cancel=new CancellationTokenSource();var token=cancel.Token;
        SetTitle("Loopback verified - checking video");
        heading.Text="Checking all three feeds";
        status.ForeColor=Muted;status.Text="Both ports are local. Waiting up to 22 seconds for H.264 video from each camera.";
        foreach(Label label in rows) {label.Text="Checking...";label.ForeColor=Muted;}
        try {
            bool[] ok=await Task.WhenAll(Enumerable.Range(0,3).Select(i=>One(i,token)));
            if (token.IsCancellationRequested) return;
            if (!relay.Verified()) {Reset("Loopback check failed. Stopped the relay.",true);return;}
            int passed=ok.Count(b=>b);
            SetTitle(passed+"/3 H.264 - loopback verified");
            heading.Text=passed==3?"All three feeds are live":passed+" of 3 feeds verified";
            status.ForeColor=passed==3?Green:Red;
            status.Text=passed==3?"H.264 video received on all three views. Edge opens the local viewer in an InPrivate window.":
                "Check camera accounts, Wi-Fi and H.264 support. Retry checks, or stop the relay to re-enter details.";
            run.Text="Check again";run.Enabled=true;open.Enabled=true;busy=false;
            if (passed==3) LaunchViewer();
        } catch { if (!token.IsCancellationRequested) Reset("Video checks failed. The relay was stopped.",true); }
    }
    [STAThread] static void Main() {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException+=delegate { Application.Exit(); };
        using (var form=new Window()) Application.Run(form);
    }
}
