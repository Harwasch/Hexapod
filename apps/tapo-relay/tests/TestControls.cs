using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows.Forms;
class TestControls {
    const BindingFlags B=BindingFlags.Instance | BindingFlags.NonPublic;
    static void Check(bool ok) { if(!ok) throw new InvalidOperationException(); }
    [STAThread] static int Main() {
        try {
            var a=Assembly.LoadFile(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"TapoRelay.exe"));
            var t=a.GetType("Window",true);
            using(var form=(Form)Activator.CreateInstance(t,true)) {
                var fields=(TextBox[,])t.GetField("fields",B).GetValue(form);
                var labels=form.Controls.OfType<Button>().Select(b=>b.Text).ToArray();
                Check(labels.Contains("Start and check") && labels.Contains("Open Edge") && labels.Contains("Close") && labels.Contains("Forget entries"));
                for(int i=0;i<3;i++) Check(fields[i,2].UseSystemPasswordChar);
                foreach(TextBox box in fields) { Check(box.TextLength==0); box.Text="x"; }
                t.GetMethod("CacheEntries",B).Invoke(form,null);
                foreach(TextBox box in fields) {box.Clear();box.Enabled=false;}
                t.GetMethod("Reset",B).Invoke(form,new object[]{"Test",false});
                foreach(TextBox box in fields) Check(box.Enabled && box.TextLength==1);
                var forget=(Button)t.GetField("forget",B).GetValue(form);
                typeof(Button).GetMethod("OnClick",B).Invoke(forget,new object[]{EventArgs.Empty});
                foreach(TextBox box in fields) Check(box.TextLength==0);
                Console.WriteLine("Hidden blank form passed: existing controls, masked inputs, in-memory restore and forget. No relay started.");
            }
            return 0;
        } catch(Exception ex) {Console.WriteLine("Control test failed: "+ex.GetType().Name);return 1;}
    }
}
