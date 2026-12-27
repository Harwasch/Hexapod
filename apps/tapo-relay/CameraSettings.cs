using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;

// Only the six editable, non-password values belong in this format.
// Keep the encrypted file next to the launcher, outside RealityViewPlayer.
internal static class CameraSettings {
    const int Version=1;
    static readonly UTF8Encoding Utf8=new UTF8Encoding(false,true);
    static readonly string FileName=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"camera-settings.dat");
    static readonly byte[] Purpose=Encoding.ASCII.GetBytes("TapoRelay.CameraSettings.v1");
    static bool Exists() {
        for (var d=new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);d!=null;d=d.Parent)
            if ((d.Attributes & FileAttributes.ReparsePoint)!=0) throw new IOException();
        try {
            var attr=File.GetAttributes(FileName);
            if ((attr & (FileAttributes.Directory|FileAttributes.ReparsePoint))!=0) throw new IOException();
            return true;
        } catch (FileNotFoundException) { return false; }
    }
    static void Validate(string[] ips,string[] usernames) {
        if (ips.Length!=3 || usernames.Length!=3) throw new InvalidDataException();
        for (int i=0;i<3;i++) {
            if (String.IsNullOrEmpty(ips[i]) || ips[i]!=Relay.LocalIP(ips[i]) ||
                Array.IndexOf(ips,ips[i])!=i || String.IsNullOrEmpty(usernames[i]) || usernames[i].Length>256 ||
                usernames[i].IndexOfAny(new char[]{'\0','\r','\n'})>=0) throw new InvalidDataException();
        }
    }
    internal static void Save(string[] ips,string[] usernames) {
        Validate(ips,usernames);
        bool replace=Exists();
        byte[] encrypted;
        using (var plain=new MemoryStream()) {
            try {
                using (var output=new BinaryWriter(plain,Utf8,true)) {
                    output.Write(Version);
                    for(int i=0;i<3;i++) {output.Write(ips[i]);output.Write(usernames[i]);}
                }
                byte[] bytes=plain.ToArray();
                try { encrypted=ProtectedData.Protect(bytes,Purpose,DataProtectionScope.CurrentUser); }
                finally { Array.Clear(bytes,0,bytes.Length); }
            } finally { Array.Clear(plain.GetBuffer(),0,(int)plain.Length); }
        }
        string staging=FileName+"."+Guid.NewGuid().ToString("N")+".tmp";
        bool created=false;
        try {
            using(var f=new FileStream(staging,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                created=true;f.Write(encrypted,0,encrypted.Length);f.Flush(true);
            }
            if (replace) File.Replace(staging,FileName,null);
            else File.Move(staging,FileName);
            created=false;
        } finally {
            if (created) try { File.Delete(staging); } catch {}
        }
    }
    internal static bool Load(out string[] ips,out string[] usernames) {
        ips=new string[3];usernames=new string[3];
        if (!Exists()) return false;
        byte[] encrypted;
        using(var f=new FileStream(FileName,FileMode.Open,FileAccess.Read,FileShare.Read)) {
            if (f.Length<1 || f.Length>16384) throw new InvalidDataException();
            using(var input=new BinaryReader(f)) encrypted=input.ReadBytes((int)f.Length);
        }
        byte[] plain=ProtectedData.Unprotect(encrypted,Purpose,DataProtectionScope.CurrentUser);
        try {
            using(var input=new BinaryReader(new MemoryStream(plain,false),Utf8)) {
                if(input.ReadInt32()!=Version) throw new InvalidDataException();
                for(int i=0;i<3;i++) { ips[i]=input.ReadString(); usernames[i]=input.ReadString(); }
                if(input.BaseStream.Position!=input.BaseStream.Length) throw new InvalidDataException();
                Validate(ips,usernames);
            }
            return true;
        } finally {Array.Clear(plain,0,plain.Length);}
    }
    internal static void Forget() { if (Exists()) File.Delete(FileName); }
}
