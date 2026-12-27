# Windows x64 check

1. Leave TapoRelay and its settings in place. Extract
   `WorldOpsBridge-win-x64.zip` into `%LOCALAPPDATA%` so the new launcher is
   `%LOCALAPPDATA%\WorldOpsBridge\WorldOpsBridge.exe`. Keep the full folder
   together. Never copy `camera-settings.dat`. Leave the firewall closed.
2. Start TapoRelay as usual. Run `WorldOpsBridge.exe`, leave **Use TapoRelay
   (shared)** checked and click **Start**. Expect three green dots. Use
   **Open Edge** to verify the three views. Select **Stop relay**.
3. After the WorldOps release, sign into the web scene for your place.
   Select **Pair Tapo**, then **Copy**. Within three minutes select **Paste
   code** in WorldOps Bridge. Check **Paired** and **Start at login**, then
   **Start**. Expect **Publishing**. Minimize and restore from the green W
   tray icon. Launch again and check there is only one WorldOps window.

## Side by side

1. Play the existing Reality View test ground throughout this check. Open
   the WorldOps viewer too. Check both sets of listeners in PowerShell.

   ```powershell
   netstat -ano -p tcp | Select-String ':(1984|8554|11984|18554)\s+.*LISTENING'
   ```

   Expect only `127.0.0.1`, with one PID for 1984/8554 and another for
   11984/18554. Match the PIDs to the executable paths in Task Manager.

2. End only `WorldOpsBridge.exe`. Its publisher and `WorldOpsGo2rtc.exe`
   should exit and 11984/18554 disappear. Confirm the old PID and ports
   stay put and Reality View keeps playing without a reload.
3. Restart WorldOps and verify both views. Now end only `TapoRelay.exe`.
   WorldOps must retain its PID, tray and listeners. Shared feeds should
   turn red and retry. Restart TapoRelay normally and check both viewers
   recover. Confirm the old saved addresses and usernames remain unchanged.
4. End only the WorldOps embedded Python child. Its Edge viewer should keep
   playing and publishing should resume. End only `WorldOpsGo2rtc.exe` and
   check recovery. Reality View should play through both checks.

## Recovery and removal

1. Check `powercfg /requests` while publishing and after **Stop relay**.
   Start again. Sign out and back in. WorldOps should retry until TapoRelay
   is streaming. Disconnect one camera, check only its dot turns red and
   reconnect it. Check Idle, Watch, Live and Scan after a network interruption.
2. Show textured surfaces covered by a phone depth scan. Check placement and
   quality. Pan one camera, then cover it. Expect a new position or **lost**.
   Uncover it and check recovery.
3. Select **Revoke Tapo** on the web. Check that publishing stops and the
   cameras disappear. From the WorldOps folder, run
   `.\WorldOpsBridge.exe --remove-autostart` or uncheck **Start at login**.
   **Forget entries** should clear `worldops-settings.dat` and Credential
   Manager target `WorldOpsBridge/Publisher/v1`. Close WorldOps and remove
   only its folder. Check Reality View again.
