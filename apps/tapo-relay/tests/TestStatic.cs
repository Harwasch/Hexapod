using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Diagnostics;
using System.Linq;
using System.Net.WebSockets;
using System.Security.Cryptography;
using System.Threading;
using System.Text;
using System.Text.RegularExpressions;

internal static class TestStatic {
    static int port;
    static string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),@"TapoRelay\go2rtc-1.10.0");
    static string player=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"RealityViewPlayer");
    static string baseAddress;
    static void Require(bool ok) { if (!ok) throw new InvalidOperationException(); }
    static string Read(string path,int status,string hash=null) {
        var req=(HttpWebRequest)WebRequest.Create(baseAddress+path);
        req.AllowAutoRedirect=false;req.Timeout=2500;req.Proxy=null;req.UseDefaultCredentials=false;
        req.Headers["Origin"]="https://example.invalid";
        HttpWebResponse res;
        try { res=(HttpWebResponse)req.GetResponse(); }
        catch(WebException e) { res=(HttpWebResponse)e.Response; if (res==null) throw; }
        using(res) {
            if ((int)res.StatusCode!=status) Console.WriteLine("Static test status for {0}: {1}",path,(int)res.StatusCode);
            Require((int)res.StatusCode==status);
            if (status==301) Require(new Uri(req.RequestUri,res.Headers["Location"]).AbsoluteUri==baseAddress);
            Require(res.Headers["Access-Control-Allow-Origin"]==null);
            if (status!=200)return "";
            using(var stream=res.GetResponseStream())
            using(var ms=new MemoryStream()) {
                stream.CopyTo(ms);
                var bytes=ms.ToArray();
                if(hash!=null) {
                    using (var sha=SHA256.Create()) Require(BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","")==hash);
                }
                return new UTF8Encoding(false,true).GetString(bytes);
            }
        }
    }
    static bool OneListener(int pid) {
        var options=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"netstat.exe"),"-ano") {
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true
        };
        string output;
        using(var p=Process.Start(options)) {output=p.StandardOutput.ReadToEnd();p.WaitForExit();}
        int count=0;
        foreach (string s in output.Split('\n')) {
            var fields=Regex.Split(s.Trim(),@"\s+");
            if (fields.Length<4 || fields.Last()!=pid.ToString()) continue;
            if (fields[0]=="UDP") return false;
            if (fields[0]!="TCP" || fields[3]!="LISTENING") continue;
            if(fields[1]!="127.0.0.1:"+port) return false;
            count++;
        }
        return count==1;
    }
    public static int Main() {
        string stage="asset integrity";Process instance=null;
        using(var guard=new Relay()) try {
            guard.ProtectPlayer(player);
            stage="free test port";
            using(var s=new Socket(AddressFamily.InterNetwork,SocketType.Stream,ProtocolType.Tcp)) {
                s.ExclusiveAddressUse=true;s.Bind(new IPEndPoint(IPAddress.Loopback,0));port=((IPEndPoint)s.LocalEndPoint).Port;
            }
            Require(port>1024 && port!=1984 && port!=8554);
            baseAddress="http://127.0.0.1:"+port+"/";
            string empty="-c \"{app: {modules: [api, ws, rtsp, mp4]}, api: {listen: '127.0.0.1:"+port+
                "', allow_paths: ['/', '/api/ws']}, rtsp: {listen: ''}, log: {level: disabled, output: ''}, streams: {}}\"";
            var psi=new ProcessStartInfo(Path.Combine(root,"go2rtc.exe"),empty+Relay.PlayerConfig(player)) {
                WorkingDirectory=AppDomain.CurrentDomain.BaseDirectory, UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true
            };
            psi.EnvironmentVariables.Clear();
            foreach(var name in new[]{"SystemRoot","WINDIR","SystemDrive","TEMP","TMP"}) {
                var value=Environment.GetEnvironmentVariable(name);
                if (!String.IsNullOrEmpty(value)) psi.EnvironmentVariables[name]=value;
            }
            stage="empty isolated instance";
            instance=Process.Start(psi);instance.BeginOutputReadLine();instance.BeginErrorReadLine();
            Thread.Sleep(700);Require(!instance.HasExited && OneListener(instance.Id));
            Console.WriteLine("Isolated test uses one temporary IPv4 loopback listener, no UDP listeners and no camera sources.");
            stage="four exact static responses";
            for(int i=0;i<Checks.Names.Length;i++) {
                string page=Read(Checks.Names[i],200,Checks.Hashes[i]);
                if(i==0) Require(!page.Contains("<link") && page.Split(new[]{"rv-player.js"},StringSplitOptions.None).Length==2);
            }
            stage="directory boundaries";
            string listing=Read("",200);
            Console.WriteLine("Root listing: {0} link tags, expected names present: {1}.",Regex.Matches(listing,"<a href=").Count, Checks.Names.All(s=>listing.Contains(s)));
            Require(Regex.Matches(listing,"<a href=").Count==4 && Checks.Names.All(s=>listing.Contains(s)));
            Read("index.html",301);
            foreach(string path in new[]{"viewer.html","relay.yaml","go2rtc.exe","TapoRelay.exe","api/config","api/streams","api/log","Original-Launcher/TapoRelay.exe","Before-RealityView-Timing/rv-player.js","rv-player.js.pending"}) Read(path,404);
            Console.WriteLine("Four matching assets only. No CORS header. Built-in page, app files, backups and admin APIs unavailable.");
            stage="WebSocket upgrade without a stream";
            using(var ws=new ClientWebSocket()) using(var cts=new CancellationTokenSource(3000)) {
                ws.Options.Proxy=new WebProxy();
                ws.ConnectAsync(new Uri("ws://127.0.0.1:"+port+"/api/ws"),cts.Token).GetAwaiter().GetResult();
                Require(ws.State==WebSocketState.Open);ws.Abort();
            }
            Console.WriteLine("WebSocket endpoint accepted a no-media handshake.");
            return 0;
        } catch(Exception ex) {
            Console.WriteLine("Test did not pass at {0} ({1}).",stage,ex.GetType().Name);return 1;
        } finally {
            if(instance!=null) {
                if(!instance.HasExited) {instance.Kill();instance.WaitForExit(3000);}
                Console.WriteLine("Disposable process exited: "+instance.HasExited);
                instance.Dispose();
            }
        }
    }
}
