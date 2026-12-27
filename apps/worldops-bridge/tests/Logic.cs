using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;

class Logic {
    static void Require(bool condition) {
        if (!condition) throw new InvalidOperationException();
    }

    static void CheckRestarts() {
        var local=new RestartPolicy();
        var hub=new RestartPolicy();
        int relays=0, starts=0, stops=0;
        void Launch() {
            starts++;
            if (starts<=2) throw new IOException();
        }
        void Tick(long now,bool healthy=true) {
            local.Check(now,()=>relays++,()=>true,()=>throw new InvalidOperationException());
            hub.Check(now,Launch,()=>healthy,()=>stops++);
        }
        Tick(0);
        Require(local.Running && !hub.Running && starts==1 && stops==1);
        Require(hub.RetryAt>=4000 && hub.RetryAt<=8000);
        Tick(3500);
        Require(starts==1);
        long retry=hub.RetryAt;
        Tick(retry);
        Require(starts==2 && stops==2 && !hub.Running);
        Require(hub.RetryAt-retry>=8000 && hub.RetryAt-retry<=16000);
        for (int i=0;i<10;i++) {
            long start=hub.RetryAt;
            Tick(start);
            Require(hub.Running);
            Tick(start+3500,false);
            long delay=hub.RetryAt-start-3500;
            Require(!hub.Running && delay>=16000 && delay<=60000);
            if (i>0) Require(delay>=30000);
        }
        long stable=hub.RetryAt;
        Tick(stable);
        Tick(stable+31000);
        Tick(stable+32000,false);
        Require(hub.RetryAt-stable-32000<=8000 && relays==1);
    }

    static void CheckOwnership() {
        // Same executable, different owner. No cleanup by name, even if
        // assigning the new child to the Windows job would have failed.
        var start=new ProcessStartInfo("/bin/sleep","30") {UseShellExecute=false};
        using var other=Process.Start(start);
        try {
            Process witness;
            using (var child=OwnedChild.Launch(start,_=>true)) {
                Require(child.Id!=other.Id && !child.HasExited);
                witness=Process.GetProcessById(child.Id);
            }
            using (witness) Require(witness.WaitForExit(2000));
            Require(!other.HasExited);
            bool attempted=false;
            try {
                using var failed=OwnedChild.Launch(start,_=>{attempted=true;return false;});
                throw new InvalidOperationException();
            } catch (IOException) { Require(attempted && !other.HasExited); }
        } finally { if (!other.HasExited) other.Kill(); other.WaitForExit(); }
    }

    static void CheckSharedMode() {
        var sources=Relay.Sources(true,(_,_)=>throw new InvalidOperationException());
        for (int i=0;i<6;i++)
            Require(sources[i]=="rtsp://127.0.0.1:8554/view-0"+(i%3+1)+"#media=video#backchannel=0");
        var schedule=new VideoSchedule();
        for (int i=0;i<10;i++) {
            int delay=schedule.NextDelay(false);
            int limit=Math.Min(30000,4000<<i);
            Require(delay>=limit/2 && delay<=limit);
        }
        Require(schedule.NextDelay(true)==10000 && schedule.NextDelay(false)<=4000);
    }

    // Run with the legacy fixture already streaming. Use the production
    // launch/stop path with Linux go2rtc and no Windows job API.
    static async Task SideBySide(string binary,string config) {
        Require(Ports.LegacyListener());
        Ports.CheckFree();
        var psi=new ProcessStartInfo(binary) {
            UseShellExecute=false, RedirectStandardOutput=true, RedirectStandardError=true
        };
        psi.ArgumentList.Add("-c");
        psi.ArgumentList.Add(config);
        psi.Environment.Clear();
        Relay.SetSources(psi,Relay.Sources(true,(_,_)=>throw new InvalidOperationException()));
        using (var child=OwnedChild.Launch(psi,_=>true)) {
            for (int i=0;i<100;i++) {
                if (System.Net.NetworkInformation.IPGlobalProperties.GetIPGlobalProperties()
                    .GetActiveTcpListeners().Any(e=>e.Port==Identity.Web)) break;
                await Task.Delay(50);
            }
            try { Ports.CheckFree();throw new InvalidOperationException(); }
            catch (SafeError) { Require(!child.HasExited); }
            var results=await Task.WhenAll(VideoCheck.Check(1,CancellationToken.None),
                                           VideoCheck.Check(2,CancellationToken.None));
            Require(!results[0] && results[1] && !child.HasExited);
        }
        Require(Ports.LegacyListener());
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(psi.Environment));
    }

    static void CheckPower() {
        int calls=0;
        var request=new PowerRequest(flags=>++calls==1?0u:flags);
        Require(request.Set(true) && calls==2);
        Require(request.Set(true) && calls==2);
        Require(request.Set(false) && calls==3);
        uint last=0;
        var failed=new PowerRequest(flags=>{last=flags;return 0;});
        Require(!failed.Set(true) && last==0x80000001u);
        Require(!failed.Set(false) && last==0x80000000u);
    }

    static async Task<int> Main(string[] args) {
        try {
            if (args.Length==3 && args[0]=="--side-by-side") {
                await SideBySide(args[1],args[2]);
                return 0;
            }
            if (args.Length==1) {
                // Exercise the production exchange. The private pipe feeds the hub.
                var endpoint=new Uri(args[0]);
                Require(endpoint.IsLoopback);
                var token=await Bridge.Pair(Console.ReadLine(),endpoint.AbsoluteUri);
                await using var pipe=new FileStream("/dev/fd/"+Environment.GetEnvironmentVariable("TEST_PIPE"),FileMode.Open,FileAccess.Write);
                await pipe.WriteAsync(System.Text.Encoding.ASCII.GetBytes(token+"\n"));
                return 0;
            }
            var pass="fake:"+Guid.NewGuid()+"@/#";
            var user="fake-"+Guid.NewGuid();
            var ip="10.0.0."+Random.Shared.Next(1,250);
            Require(Relay.LocalIP(ip)==ip && Relay.LocalIP("example.invalid")==null);
            foreach (var high in new[]{true,false}) {
                var source=Relay.Source(ip,user,pass,high);
                Require(source.EndsWith((high?"stream1":"stream2")+"#media=video"));
                Require(!source.Contains(pass) && source.Contains(Uri.EscapeDataString(pass)));
            }
            Require(Bridge.Valid(Guid.NewGuid().ToString("N"),32));
            Require(!Bridge.Valid(new string('a',31)+"\n",32));
            Require(Bridge.Awake("publishing",50) && !Bridge.Awake("publishing",9000));
            Require(!Bridge.Awake("idle",1) && !Bridge.Awake("revoked",1));
            var root=Path.GetFullPath(Path.Combine(AppContext.BaseDirectory,"../../../.."));
            string Digest(string file) => Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(Path.Combine(root,file))));
            Require(Digest("relay.yaml")==Checks.Yaml && Digest("viewer.html")==Checks.Html);
            for (int i=0;i<Checks.Names.Length;i++) {
                string file=Checks.Names[i];
                Require(file!="rv-player.js");
                Require(Digest((file=="stream.html"?"player/":"../tapo-relay/player/")+file)==Checks.Hashes[i]);
            }
            string config=File.ReadAllText(Path.Combine(root,"relay.yaml"));
            Require(config.Contains("127.0.0.1:11984") && config.Contains("127.0.0.1:18554"));
            Require(!config.Contains(":1984") && !config.Contains(":8554"));
            Require(Identity.Web==11984 && Identity.Rtsp==18554);
            Require(File.ReadAllText(Path.Combine(root,"viewer.html")).Contains("127.0.0.1:"+Identity.Web+"/"));
            Require(Identity.App=="WorldOpsBridge" && Identity.Title=="WorldOps Bridge");
            Require(Identity.MutexName==@"Local\WorldOpsBridge.SingleInstance");
            Require(Identity.CredentialTarget.StartsWith("WorldOpsBridge/"));
            Require(Identity.Settings=="worldops-settings.dat" && Identity.Player!="RealityViewPlayer");
            Require(Identity.Purpose!="TapoRelay.CameraSettings.v1" && Identity.Purpose.StartsWith("WorldOpsBridge."));
            CheckSharedMode();
            CheckOwnership();
            CheckRestarts();
            CheckPower();
            Console.WriteLine("C# identity, ports, ownership, shared video retry, alias, escaping, pairing, restart and power checks passed");
            return 0;
        } catch {
            Console.Error.WriteLine("Bridge check failed");
            return 1;
        }
    }
}
