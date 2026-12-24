using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows.Forms;
using System.Drawing;
using System.Security.Cryptography;
using System.Text;

internal class TestSettings {
    const BindingFlags Hidden=BindingFlags.Instance|BindingFlags.NonPublic;
    static readonly string Home=AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Saved=Path.Combine(Home,"camera-settings.dat");
    static Type window;
    static TextBox[,] fields;
    static string stage;
    static void Require(bool ok) { if(!ok) throw new InvalidOperationException(); }
    static string Address(int i) {return "192.168.93."+(100+i);}
    static string User(int i,bool changed) {return "sample-\u00e9#"+i+(changed?"-revised":"");}
    static void Enter(bool edited) {
        for(int i=0;i<3;i++) {
            fields[i,0].Text=Address(i);fields[i,1].Text=User(i,edited);
            fields[i,2].Text=Guid.NewGuid().ToString("N");
        }
    }
    static void VerifyFields(bool blank,bool edited) {
        for(int i=0;i<3;i++) {
            Require(fields[i,0].Text==(blank?"":Address(i)));
            Require(fields[i,1].Text==(blank?"":User(i,edited)));
            Require(fields[i,2].TextLength==0 && fields[i,2].UseSystemPasswordChar);
        }
    }
    static void CheckFile(bool edited) {
        Require(File.Exists(Saved));
        var b=File.ReadAllBytes(Saved);
        var enc=Encoding.UTF8.GetString(b);
        for(int i=0;i<3;i++)Require(!enc.Contains(Address(i)) && !enc.Contains(User(i,edited)));
        var clear=ProtectedData.Unprotect(b,Encoding.ASCII.GetBytes("TapoRelay.CameraSettings.v1"),DataProtectionScope.CurrentUser);
        try {
            using(var r=new BinaryReader(new MemoryStream(clear))) {
                Require(r.ReadInt32()==1);
                for(int i=0;i<3;i++){
                    Require(r.ReadString()==Address(i));
                    Require(r.ReadString()==User(i,edited));
                }
                Require(r.BaseStream.Position==r.BaseStream.Length);
            }
        } finally {Array.Clear(clear,0,clear.Length);}
        Require(Directory.GetFiles(Home,"camera-settings.dat.*.tmp").Length==0);
    }
    static void Click(Form f,string which) {
        var b=(Button)window.GetField(which,Hidden).GetValue(f);
        Require(b.Enabled);
        typeof(Button).GetMethod("OnClick",Hidden).Invoke(b,new object[]{EventArgs.Empty});
    }
    static void Close(Form form) {
        typeof(Form).GetMethod("OnFormClosing",Hidden).Invoke(form,new object[]{new FormClosingEventArgs(CloseReason.UserClosing,false)});
    }
    [STAThread] static int Main(string[] args) {
        stage=args[0];
        try {
            var assembly=Assembly.LoadFile(Path.Combine(Home,"TapoRelay.exe"));
            window=assembly.GetType("Window",true);
            using (var form=(Form)Activator.CreateInstance(window,true)) {
                fields=(TextBox[,])window.GetField("fields",Hidden).GetValue(form);
                if (stage=="save") {
                    Require(!File.Exists(Saved));VerifyFields(true,false);
                    foreach (var c in form.Controls.OfType<Button>()) {
                        Require(c.Right<=form.ClientSize.Width && TextRenderer.MeasureText(c.Text,c.Font).Width+6<=c.Width);
                    }
                    foreach(var c in form.Controls.OfType<Label>()) {
                        int width=TextRenderer.MeasureText(c.Text,c.Font).Width;
                        if(width>c.Width && c.Height<2*TextRenderer.MeasureText(c.Text,c.Font).Height)
                            Console.WriteLine("Potential label overflow at y="+c.Top+" width="+width+" available="+c.Width);
                    }
                    Enter(false);
                    for(int i=0;i<3;i++)fields[i,2].Clear();
                    Click(form,"save");CheckFile(false);Close(form);
                } else if(stage=="relaunch") {
                    VerifyFields(false,false);Enter(true);Close(form);CheckFile(true);
                } else if(stage=="update") {
                    VerifyFields(false,true);
                    Enter(false);Click(form,"save");CheckFile(false);
                    fields[1,0].Text=fields[0,0].Text;Click(form,"save");Close(form);CheckFile(false);
                } else if(stage=="forget") {
                    VerifyFields(false,false);Click(form,"forget");VerifyFields(true,false);
                    Close(form);Require(!File.Exists(Saved));
                } else if(stage=="blank") {
                    VerifyFields(true,false);Close(form);Require(!File.Exists(Saved));
                } else if(stage=="corrupt") {
                    VerifyFields(true,false);Require(File.Exists(Saved));Click(form,"forget");Close(form);Require(!File.Exists(Saved));
                } else return 2;
            }
            Console.WriteLine("Offline settings test passed: "+stage);return 0;
        } catch(Exception ex) { Console.WriteLine("Test failed: "+stage+" ("+ex.GetType().Name+")");return 1; }
    }
}
