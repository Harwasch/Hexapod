using System;
using System.IO;
using System.Runtime.InteropServices;

// The generic credential is scoped to this user on this PC. No enumeration,
// fallback targets or import from another application.
internal static class PublisherCredential {
    const int Generic=1, LocalMachine=2, NotFound=1168;

    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]
    struct Credential {
        public int Flags,Type;
        public string Target;
        public IntPtr Comment;
        public System.Runtime.InteropServices.ComTypes.FILETIME LastWritten;
        public int Size;
        public IntPtr Blob;
        public int Persist,AttributeCount;
        public IntPtr Attributes,Alias;
        public string User;
    }

    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool CredRead(string target,int type,int flags,out IntPtr value);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool CredWrite(ref Credential credential,int flags);
    [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool CredDelete(string target,int type,int flags);
    [DllImport("advapi32.dll")]
    static extern void CredFree(IntPtr value);

    internal static string Load() {
        if (!CredRead(Identity.CredentialTarget,Generic,0,out var ptr)) {
            if (Marshal.GetLastWin32Error()==NotFound) return "";
            throw new IOException();
        }
        try {
            var saved=Marshal.PtrToStructure<Credential>(ptr);
            if (saved.Size!=86 || saved.Blob==IntPtr.Zero) throw new InvalidDataException();
            string token=Marshal.PtrToStringUni(saved.Blob,43);
            if (!Bridge.Valid(token,43)) throw new InvalidDataException();
            return token;
        } finally { CredFree(ptr); }
    }

    internal static void Save(string token) {
        if (!Bridge.Valid(token,43)) throw new InvalidDataException();
        var saved=new Credential {
            Type=Generic, Target=Identity.CredentialTarget, Persist=LocalMachine, User=Identity.App,
            Size=token.Length*2, Blob=Marshal.StringToCoTaskMemUni(token)
        };
        try {
            if (!CredWrite(ref saved,0)) throw new IOException();
        } finally { Marshal.ZeroFreeCoTaskMemUnicode(saved.Blob); }
    }

    internal static void Forget() {
        if (!CredDelete(Identity.CredentialTarget,Generic,0) && Marshal.GetLastWin32Error()!=NotFound)
            throw new IOException();
    }
}
