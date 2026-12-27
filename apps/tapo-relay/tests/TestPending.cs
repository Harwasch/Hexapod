using System;
using System.IO;
using System.Reflection;
using System.Linq;
using System.Security.Cryptography;
class TestPending {
    static string Hash(string path) {
        using(var h=SHA256.Create()) using(var f=File.OpenRead(path))
            return BitConverter.ToString(h.ComputeHash(f)).Replace("-","");
    }
    static void Need(bool b) { if(!b) throw new InvalidOperationException(); }
    static bool TryRun(MethodInfo m) {
        try {m.Invoke(null,null);return true;}catch(TargetInvocationException){return false;}
    }
    static int Main() {
        var dir=AppDomain.CurrentDomain.BaseDirectory;
        var testDir=Path.Combine(dir,"RealityViewPlayer");
        var pending=Path.Combine(dir,"rv-player.js.pending");
        var active=Path.Combine(testDir,"rv-player.js");
        string stage="initial checks";
        try {
            var assembly=Assembly.LoadFile(Path.Combine(dir,"TapoRelay.exe"));
            var m=assembly.GetType("Relay",true).GetMethod("ApplyPendingPlayer",BindingFlags.NonPublic|BindingFlags.Static);
            string next=Hash(Path.Combine(dir,"rv-player.js")), prior=Hash(active);
            Need(prior!=next && Directory.GetFileSystemEntries(testDir).Length==4);
            stage="tampered pending file";
            File.WriteAllText(pending,"/* invalid */");
            Need(!TryRun(m) && Hash(active)==prior);
            File.Copy(Path.Combine(dir,"rv-player.js"),pending,true);
            stage="active asset lock";
            using (var f=File.Open(active,FileMode.Open,FileAccess.Read,FileShare.Read)) {
                Need(!TryRun(m) && Hash(active)==prior && Hash(pending)==next);
            }
            stage="promotion";
            Need(TryRun(m) && !File.Exists(pending) && Hash(active)==next);
            Need(Directory.GetFileSystemEntries(testDir).Length==4 && TryRun(m) && Hash(active)==next);
            Console.WriteLine("Staged launcher verified on a copy: invalid script refused, lock respected, atomic update after release, safe second launch.");
            return 0;
        } catch(Exception e) {Console.WriteLine("Failed at "+stage+": "+e.GetType().Name);return 1;}
    }
}
