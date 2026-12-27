using System;

// Each child keeps its own retry deadline. A successful launch alone doesn't
// clear the backoff: a child that dies immediately is still in a crash loop.
internal sealed class RestartPolicy {
    int ceiling=8000;
    long started;
    internal long RetryAt {get; private set;}
    internal string Message {get; private set;}
    internal bool Running {get; private set;}

    internal void Check(long now,Action start,Func<bool> healthy,Action stop) {
        if (now<RetryAt) return;
        Message=null;
        try {
            if (!Running) {
                start();
                started=now;
                Running=true;
                return;
            }
            if (healthy()) {
                if (now-started>=30000) ceiling=8000;
                return;
            }
        } catch (Exception e) {
            // Startup may have acquired locks or spawned a child before failing.
            // Only errors explicitly written for the user may reach the UI.
            Message=(e as SafeError)?.Message;
        }
        Running=false;
        stop();
        RetryAt=now+Random.Shared.Next(ceiling/2,ceiling+1);
        ceiling=Math.Min(60000,ceiling*2);
    }
}

// All calls, including release, must run on the same UI thread.
internal sealed class PowerRequest(Func<uint,uint> apply) {
    bool? active=false;

    internal bool Set(bool enable) {
        if (active==enable) return true;
        uint flags=enable?0x80000001u:0x80000000u;
        // The result is the previous state. Confirm a zero once before
        // reporting failure, and always release even after an uncertain result.
        if (apply(flags)==0 && apply(flags)==0) {
            active=null;
            return false;
        }
        active=enable;
        return true;
    }
}

// One schedule per view. A refusal must not restart either relay or stall
// health checks of the other two cameras.
internal sealed class VideoSchedule {
    int ceiling=4000;
    internal int NextDelay(bool verified) {
        if (verified) { ceiling=4000; return 10000; }
        int delay=Random.Shared.Next(ceiling/2,ceiling+1);
        ceiling=Math.Min(30000,ceiling*2);
        return delay;
    }
}
