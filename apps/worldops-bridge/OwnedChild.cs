using System;
using System.Diagnostics;
using System.IO;

// The only way to obtain a stoppable child is to start it here. Keep the
// process handle even when assignment to our private job fails. Never look
// up a replacement by PID, listener, executable name or installation path.
internal sealed class OwnedChild : IDisposable {
    readonly Process process;
    OwnedChild(Process process) { this.process=process; }
    internal int Id => process.Id;
    internal bool HasExited => process.HasExited;
    internal StreamWriter Input => process.StandardInput;

    internal static OwnedChild Launch(ProcessStartInfo info,Func<IntPtr,bool> attach,
                                      DataReceivedEventHandler output=null) {
        var process=new Process {StartInfo=info};
        if (output!=null) process.OutputDataReceived+=output;
        try {
            if (!process.Start()) throw new IOException();
        } catch { process.Dispose(); throw; }
        var child=new OwnedChild(process);
        try {
            if (!attach(process.Handle)) throw new IOException();
            if (info.RedirectStandardOutput) process.BeginOutputReadLine();
            if (info.RedirectStandardError) process.BeginErrorReadLine();
            return child;
        } catch { child.Dispose(); throw; }
    }

    public void Dispose() {
        try {
            if (!process.HasExited) process.Kill();
            process.WaitForExit(1200);
        } catch (InvalidOperationException) {
            // The job may already have closed.
        } catch (System.ComponentModel.Win32Exception) {
            // An exit racing Kill can also report access denied.
        } finally { process.Dispose(); }
    }
}
