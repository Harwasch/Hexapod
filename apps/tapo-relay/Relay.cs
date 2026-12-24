using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Net.WebSockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

internal static class Ports {
    [DllImport("iphlpapi.dll")]
    static extern uint GetExtendedTcpTable(IntPtr data, ref int length, bool order, int family, int table, uint reserved);
    [DllImport("iphlpapi.dll")]
    static extern uint GetExtendedUdpTable(IntPtr data, ref int length, bool order, int family, int table, uint reserved);
    static uint Query(bool tcp, int family, IntPtr data, ref int len) {
        return tcp ? GetExtendedTcpTable(data, ref len, false, family, 3, 0) :
            GetExtendedUdpTable(data, ref len, false, family, 1, 0);
    }
    // TCP_TABLE_OWNER_PID_LISTENER and UDP_TABLE_OWNER_PID for both address families.
    public static bool OnlyLoopback(int pid) {
        var found = new List<int>();
        foreach (bool tcp in new bool[]{true,false}) foreach (int family in new int[]{2,23}) {
            int len=0;
            if (Query(tcp,family,IntPtr.Zero,ref len)!=122 || len<4) throw new IOException();
            len+=8192;
            IntPtr data=Marshal.AllocHGlobal(len);
            try {
                if (Query(tcp,family,data,ref len)!=0) throw new IOException();
                int size=tcp ? (family==2?24:56) : (family==2?12:28);
                int count=Marshal.ReadInt32(data);
                if (count<0 || count>(len-4)/size) throw new IOException();
                for (int i=0;i<count;i++) {
                    int pos=4+i*size;
                    if (Marshal.ReadInt32(data,pos+size-4)!=pid) continue;
                    if (!tcp || family!=2 || Marshal.ReadInt32(data,pos+4)!=0x0100007f) throw new IOException();
                    int port=Marshal.ReadByte(data,pos+8)*256+Marshal.ReadByte(data,pos+9);
                    if (port!=1984 && port!=8554) throw new IOException();
                    found.Add(port);
                }
            } finally { Marshal.FreeHGlobal(data); }
        }
        return found.Count==2 && found.Contains(1984) && found.Contains(8554);
    }
    public static void CheckFree() {
        var ip=IPGlobalProperties.GetIPGlobalProperties();
        var used=ip.GetActiveTcpListeners().Concat(ip.GetActiveUdpListeners()).ToList();
        foreach (int port in new int[]{1984,8554}) {
            try {
                if (used.Any(e=>e.Port==port)) throw new IOException();
                using (Socket socket=new Socket(AddressFamily.InterNetwork,SocketType.Stream,ProtocolType.Tcp)) {
                    socket.ExclusiveAddressUse=true;
                    socket.Bind(new IPEndPoint(IPAddress.Loopback,port));
                }
            } catch { throw new SafeError("Port "+port+" is busy or unavailable. No programs were stopped."); }
        }
    }
}
internal sealed class SafeError : Exception {
    public SafeError(string msg) : base(msg) {}
}

internal sealed class Relay : IDisposable {
    const string ExeHash="2BD3BBECEB099EB24474E00EFDB3F50477EB252295CD30C2EA2EE99709E7AF96";
    static readonly string Folder=AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Exe=Path.Combine(Folder,"go2rtc.exe");
    static readonly string Config=Path.Combine(Folder,"relay.yaml");
    static readonly string Viewer=Path.Combine(Folder,"viewer.html");
    static readonly string Player=Path.Combine(Folder,"RealityViewPlayer");
    readonly List<FileStream> playerLocks=new List<FileStream>();
    IntPtr job=IntPtr.Zero;
    Process process;
    FileStream configGuard;
    FileStream exeGuard;
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool SetInformationJobObject(IntPtr hJob, int type, IntPtr info, uint length);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
    void ArmJob() {
        job=CreateJobObject(IntPtr.Zero,null);
        if (job==IntPtr.Zero || IntPtr.Size!=8) throw new IOException();
        // x64 JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.
        const int size=144;
        IntPtr buf=Marshal.AllocHGlobal(size);
        try {
            Marshal.Copy(new byte[size],0,buf,size);
            Marshal.WriteInt32(buf,16,0x2000);
            if (!SetInformationJobObject(job,9,buf,size)) throw new IOException();
        } finally { Marshal.FreeHGlobal(buf); }
    }
    static FileStream Guard(string path,string digest) {
        var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.Read);
        try {
            using (var sha=SHA256.Create()) {
                if (BitConverter.ToString(sha.ComputeHash(f)).Replace("-","")!=digest)
                    throw new SafeError("A relay file has changed. Launch cancelled.");
            }
            return f;
        } catch { f.Dispose(); throw; }
    }
    public static string LocalIP(string value) {
        string[] parts=value.Trim().Split('.');
        if (parts.Length!=4) return null;
        var b=new byte[4];
        for (int i=0;i<4;i++) {
            if (!byte.TryParse(parts[i],out b[i]) || b[i].ToString()!=parts[i]) return null;
        }
        if (!(b[0]==10 || (b[0]==172 && b[1]>=16 && b[1]<=31) || (b[0]==192 && b[1]==168))) return null;
        return new IPAddress(b).ToString();
    }
    // Escape UTF-8 bytes independently in each userinfo field. Only RFC 3986 unreserved bytes pass through.
    internal static string Encode(string raw) {
        byte[] data=new UTF8Encoding(false,true).GetBytes(raw);
        var result=new StringBuilder();
        try {
            foreach (byte ch in data) {
                if ((ch>=65 && ch<=90) || (ch>=97 && ch<=122) || (ch>=48 && ch<=57) ||
                    ch==45 || ch==46 || ch==95 || ch==126) result.Append((char)ch);
                else result.Append('%').Append(ch.ToString("X2"));
            }
            return result.ToString();
        } finally { Array.Clear(data,0,data.Length); }
    }
    public static string Source(string ip,string user,string pass) {
        if (LocalIP(ip)==null || String.IsNullOrEmpty(user) || String.IsNullOrEmpty(pass)) throw new ArgumentException();
        return "rtsp"+"://"+Encode(user)+":"+Encode(pass)+"@"+LocalIP(ip)+":554/stream1#media=video";
    }
    // v1.10.0 merges the second -c YAML object over the guarded, secret-free template.
    // The only inline value is the local static directory. Camera inputs stay in the child environment.
    internal static string PlayerConfig(string dir) {
        string path=Path.GetFullPath(dir).Replace('\\','/');
        if(path.StartsWith("//") || path.IndexOfAny(new char[]{'"','\r','\n'})>=0) throw new IOException();
        return " -c \"{api: {static_dir: '"+path.Replace("'","''")+"'}}\"";
    }
    internal static bool PlayerLayout(string dir) {
        var folder=new DirectoryInfo(dir);
        for (var d=folder;d!=null;d=d.Parent) {
            if (!d.Exists || (d.Attributes & FileAttributes.ReparsePoint)!=0) return false;
        }
        var entries=folder.GetFileSystemInfos();
        return entries.Length==Checks.Names.Length && entries.All(f=>f is FileInfo &&
            (f.Attributes & FileAttributes.ReparsePoint)==0 && Checks.Names.Contains(f.Name));
    }
    // Apply only this verified, local one-time update. The live relay locks all four assets.
    // Run after checking the ports. Never touch other versions, other assets or other processes.
    internal static void ApplyPendingPlayer() {
        string pending=Path.Combine(Folder,"rv-player.js.pending");
        if (!File.Exists(pending)) return;
        if (!PlayerLayout(Player) || (File.GetAttributes(pending) & FileAttributes.ReparsePoint)!=0)
            throw new SafeError("Player update cancelled. Unexpected files or links.");
        string dest=Path.Combine(Player,"rv-player.js");
        int which=Array.IndexOf(Checks.Names,"rv-player.js");
        for(int i=0;i<Checks.Names.Length;i++) {
            using(Guard(Path.Combine(Player,Checks.Names[i]),i==which ? Checks.PriorPlayer : Checks.Hashes[i])) {}
        }
        using(Guard(pending,Checks.Hashes[which])) {}
        try { File.Replace(pending,dest,null); }
        catch(IOException) {
            throw new SafeError("Player update is pending. Close the previous launcher, then try again.");
        }
        using(Guard(dest,Checks.Hashes[which])) {}
    }
    internal void ProtectPlayer(string dir) {
        if (!PlayerLayout(dir)) throw new SafeError("Unexpected files or links in the local player directory. Launch cancelled.");
        for (int i=0;i<Checks.Names.Length;i++) {
            var file=Guard(Path.Combine(dir,Checks.Names[i]),Checks.Hashes[i]);
            playerLocks.Add(file);
        }
        if (!PlayerLayout(dir)) throw new IOException();
    }
    public void Start(string[] sources) {
        Ports.CheckFree();
        ApplyPendingPlayer();
        if (sources.Length!=3 || sources.Any(String.IsNullOrEmpty)) throw new ArgumentException();
        exeGuard=Guard(Exe,ExeHash);
        configGuard=Guard(Config,Checks.Yaml);
        ProtectPlayer(Player);
        ArmJob();
        var psi=new ProcessStartInfo(Exe,"-c relay.yaml"+PlayerConfig(Player)) {
            WorkingDirectory=Folder, UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardOutput=true,RedirectStandardError=true
        };
        psi.EnvironmentVariables.Clear();
        foreach (var name in new string[]{"SystemRoot","WINDIR","SystemDrive","TEMP","TMP","USERPROFILE","LOCALAPPDATA","APPDATA","PATH"}) {
            var value=Environment.GetEnvironmentVariable(name);
            if (!String.IsNullOrEmpty(value)) psi.EnvironmentVariables[name]=value;
        }
        try {
            for (int i=0;i<3;i++) psi.EnvironmentVariables["TAPO_RELAY_CAMERA_0"+(i+1)]=sources[i];
            process=new Process { StartInfo=psi };
            if (!process.Start() || !AssignProcessToJobObject(job,process.Handle)) throw new IOException();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
        } finally {
            psi.EnvironmentVariables.Clear();
            Array.Clear(sources,0,sources.Length);
        }
        for (int i=0;i<65;i++) {
            if (process.HasExited) break;
            if (Verified()) return;
            Thread.Sleep(65);
        }
        throw new SafeError("Could not verify both loopback ports. The relay has stopped.");
    }
    public bool Verified() {
        return process!=null && !process.HasExited && PlayerLayout(Player) && Ports.OnlyLoopback(process.Id) && !process.HasExited;
    }
    public void Dispose() {
        if (job!=IntPtr.Zero) { CloseHandle(job); job=IntPtr.Zero; }
        if (process!=null) {
            try { if (!process.WaitForExit(1200)) { process.Kill(); process.WaitForExit(1200); } } catch {}
            process.Dispose(); process=null;
        }
        if (configGuard!=null) { configGuard.Dispose(); configGuard=null; }
        if (exeGuard!=null) { exeGuard.Dispose(); exeGuard=null; }
        foreach(var f in playerLocks) f.Dispose();
        playerLocks.Clear();
    }
    public void OpenViewer() {
        if (!Verified()) throw new IOException();
        using (var guard=Guard(Viewer,Checks.Html)) {
            foreach (var folder in new[]{Environment.SpecialFolder.ProgramFilesX86,Environment.SpecialFolder.ProgramFiles,Environment.SpecialFolder.LocalApplicationData}) {
                string edge=Path.Combine(Environment.GetFolderPath(folder),@"Microsoft\Edge\Application\msedge.exe");
                if (!File.Exists(edge)) continue;
                // The viewer page URL and camera sources are never command-line arguments.
                using (var p=Process.Start(new ProcessStartInfo(edge,"--inprivate --new-window \""+new Uri(Viewer).AbsoluteUri+"\"") { UseShellExecute=false,WorkingDirectory=Folder })) {}
                return;
            }
        }
        throw new SafeError("Microsoft Edge could not be opened.");
    }
}

internal static class VideoCheck {
    // Require an H.264 MIME response, an AVC initialization segment, then two media fragments.
    public static async Task<bool> Check(int index,CancellationToken quit) {
        using (var timeout=CancellationTokenSource.CreateLinkedTokenSource(quit))
        using (var ws=new ClientWebSocket()) {
            timeout.CancelAfter(22000);
            var token=timeout.Token;
            try {
                ws.Options.Proxy=new WebProxy();
                var endpoint=new Uri("ws://127.0.0.1:1984/api/ws?src=view-0"+index);
                await ws.ConnectAsync(endpoint,token).ConfigureAwait(false);
                var request=Encoding.ASCII.GetBytes("{\"type\":\"mse\",\"value\":\"avc1.640029\"}");
                await ws.SendAsync(new ArraySegment<byte>(request),WebSocketMessageType.Text,true,token).ConfigureAwait(false);
                byte[] buf=new byte[65536];
                bool h264=false, avc=false, moof=false;
                int fragments=0;
                while (!token.IsCancellationRequested) {
                    using (var msg=new MemoryStream()) {
                        WebSocketReceiveResult part;
                        do {
                            part=await ws.ReceiveAsync(new ArraySegment<byte>(buf),token).ConfigureAwait(false);
                            if (part.MessageType==WebSocketMessageType.Close || msg.Length+part.Count>16777216) return false;
                            msg.Write(buf,0,part.Count);
                        } while (!part.EndOfMessage);
                        byte[] bytes=msg.GetBuffer();
                        int n=(int)msg.Length;
                        if (part.MessageType==WebSocketMessageType.Text) {
                            string info=Encoding.UTF8.GetString(bytes,0,n);
                            if (info.Contains("\"error\"")) return false;
                            if (info.Contains("\"mse\"") && info.Contains("avc1.")) h264=true;
                            continue;
                        }
                        for (int pos=0;pos+8<=n;) {
                            int size=IPAddress.NetworkToHostOrder(BitConverter.ToInt32(bytes,pos));
                            if (size<8 || size>n-pos) return false;
                            string atom=Encoding.ASCII.GetString(bytes,pos+4,4);
                            if (atom=="moov") {
                                string head=Encoding.ASCII.GetString(bytes,pos,size);
                                avc=head.Contains("avc1") && head.Contains("avcC");
                            } else if (atom=="moof") moof=true;
                            else if (atom=="mdat" && moof && size>12) {
                                moof=false;
                                if (++fragments>=2 && h264 && avc) return true;
                            }
                            pos+=size;
                        }
                    }
                }
            } catch { return false; }
            finally { try { ws.Abort(); } catch {} }
        }
        return false;
    }
}
