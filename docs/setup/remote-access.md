# Remote access to the lab PC: Tailscale and Remote Desktop (D40)

**What for.** Maintenance from home: start the lab agent again after it stopped, log on after a Windows Update
restart, `git pull`, read the agent's window, copy files. The service needs the agent online, and today each of these
needs someone in the lab.

**Not for moving the arm.** Nothing in this guide drives the robot, and the rules in part C keep it so.

**How it works.**

- Tailscale puts the lab PC in the operator's private network (the *tailnet*), next to the operator's own computer.
- Windows Remote Desktop opens the lab PC's own session, the one where the agent runs in its window (D31).
- The firewall lets only Tailscale addresses reach Remote Desktop; the university network cannot.
- Tailscale changes nothing in how the PC reaches the robot (Ethernet) or the internet (Wi-Fi). On this PC it:
  - accepts no subnet routes from other devices;
  - offers none itself;
  - uses no exit node;
  - leaves DNS to Windows.

  If another device in the tailnet routed a network that contains `192.168.5.1`, accepting its routes could send this
  PC's robot commands to that other network.

**Who does what.** Part A is written for the **coding agent on the lab PC** (the Claude app, or another agent with a
PowerShell), with the person at the PC. Parts B and C are for **the person**.

## Hard rules for the coding agent

- **Never move the robot.**
  - Never run anything with `--live`.
  - Never send commands to `192.168.5.1`.
  - Never type `ENABLE`, and never send keystrokes to the window titled "ROaaS agent - approvals appear here".
  - Never close, stop or restart the ROaaS agent, and never start a second one.
- **Secrets.** Never print, copy or send the lab token, the lab key (`C:\dobot_kit\keys`), the serial salt or
  `robot_info_cr3a.json`. Do not open them.
- **What only the person does:**
  - clicks **Yes** in Windows' administrator prompts (UAC);
  - logs in to Tailscale in the browser;
  - types passwords;
  - works in the Tailscale admin console.

  Never run the Claude app or a PowerShell "as administrator" yourself: the script below asks for elevation only when
  it needs it.
- **Never use these Tailscale options on this PC:**
  - `--accept-routes` (or "Use Tailscale subnets");
  - `--advertise-routes`, `--advertise-exit-node` or `--exit-node`;
  - `tailscale serve` or `tailscale funnel`.
- **Ask the person before installing anything.** Stop at every **STOP**.
- **If an output differs from "Expect", or the report prints a `STOP` line:** stop, show it to the person, and do not
  work around it.
- **Shell.** The commands below are PowerShell. From a Bash shell, run each one through
  `powershell -NoProfile -ExecutionPolicy Bypass -Command "..."`.

## Part A: set it up (coding agent, with the person at the PC)

### A0. Before you start (the person)

- Not during a buyer's test.
- In a "ROaaS ops" window: `roaas ops pause`. Check with `roaas ops job` that no job is `running`. Installing Tailscale
  adds a network adapter, and no job should start meanwhile.

### A1. Update and first report (agent)

```powershell
git -C C:\roaas pull
powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\remote-access.ps1
```

- If the pull changed anything under `provider\`, tell the person: the running agent keeps the old code until it is
  restarted. That is the person's decision, not part of this guide.
- The report prints one line per check (`OK`, `INFO`, `TODO`, `STOP`) and ends with `RESULT:`.
- **Expect:**
  - `OK Windows edition Professional` (or Enterprise, Education). `Core` means Windows Home: **STOP**, see "Windows
    Home" below.
  - `OK Robot 192.168.5.1 via <Ethernet adapter> ... answers ping`.
  - `OK Internet via <Wi-Fi adapter>`.
  - `OK Windows Firewall on for every network profile`.
  - `TODO` lines for Tailscale and Remote Desktop.
- Without administrator rights the report may say `INFO Could not read Windows Firewall`: the elevated run in A5
  checks it.

**STOP:** show the report to the person.

### A2. Install Tailscale (agent, after the person's yes)

```powershell
winget install --id Tailscale.Tailscale --exact --source winget --accept-package-agreements --accept-source-agreements
```

- Windows asks for administrator rights: the person clicks **Yes**.
- Without `winget`: the person downloads the Windows installer from <https://tailscale.com/download/windows> and runs
  it.
- **If a Tailscale login page or window opens by itself, close it without logging in.** A login from there keeps
  Tailscale's Windows defaults, which accept other devices' subnet routes. The login is step A3.
- **Expect:** `Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe"` is `True`. Run the report again:
  - `Tailscale ... installed but not connected`;
  - the robot and internet lines unchanged.

### A3. Connect it, with this PC's settings from the first moment (agent, then the person)

```powershell
& "$env:ProgramFiles\Tailscale\tailscale.exe" up --unattended --accept-routes=false --accept-dns=false --hostname=roaas-lab --timeout=10m
```

- **Run it in the background** (or in a new PowerShell window) and show the person the line
  `To authenticate, visit: https://login.tailscale.com/...`.
- **The person** opens that address and logs in with the account of the tailnet they already use from home. That
  account must have two-factor authentication on: whoever holds it can reach this PC.
- If the admin console asks to approve the new device, the person approves it.
- **Expect:** the command ends with `Success.` (or without an error). The report then shows:
  - `OK Tailscale ... connected as roaas-lab...`;
  - `OK Tailscale ignores other devices' subnet routes`;
  - `OK Tailscale runs unattended`;
  - the robot still `via <Ethernet adapter> ... answers ping`;
  - the internet still via Wi-Fi.
- If `tailscale up` refuses a flag:
  - `--unattended`: the person ticks *Run unattended* in the Tailscale icon's menu (Preferences);
  - `--accept-routes`: the person unticks *Use Tailscale subnets* there.

  Then run the report again. Any `STOP`: **STOP**.

### A4. The person's settings in the Tailscale admin console

At <https://login.tailscale.com/admin/machines>:

1. **Machines → roaas-lab → ⋯ → Disable key expiry.** Otherwise, after about 180 days the PC drops off Tailscale
   until someone logs it in again at the PC.
2. **Users.** Is the person the only user of this tailnet?
   - If yes, nothing to do.
   - If others share it, they can reach this PC's Remote Desktop too (they still need the Windows password). The
     person adds an access rule so that only their own devices reach `roaas-lab`. Write it from the tailnet's current
     policy file, not here.

### A5. Turn Remote Desktop on, for Tailscale only (agent; the person clicks Yes)

```powershell
$me = whoami
Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\remote-access.ps1 -Apply -User `"$me`" -Log C:\ProgramData\roaas\remote-access.log"
Get-Content C:\ProgramData\roaas\remote-access.log
```

The elevated run refuses to change anything if Tailscale is not connected with this guide's settings, or if Windows
Firewall is off for a network. Otherwise it:

1. adds the firewall rule `ROaaS-RDP-Tailscale`: TCP 3389 from `100.64.0.0/10` and `fd7a:115c:a1e0::/48` only;
2. turns off every other rule that would open Remote Desktop to any network;
3. turns Remote Desktop on, with Network Level Authentication (the password before the session);
4. adds the account to *Remote Desktop Users*;
5. sets sleep and hibernation on mains power to *never*;
6. prints the report.

- **Expect** the log to end with `RESULT: remote access ready.`, and in it:
  - `OK Remote Desktop on (port 3389), reachable only from Tailscale addresses`;
  - `OK The PC never sleeps on mains power`.
- **Note** the address on the `Internet via ...` line, for the test in A6.

### A6. First connection, from the person's computer

1. **Install the client.**
   - Mac: *Windows App* by Microsoft (Mac App Store; it used to be called Microsoft Remote Desktop).
   - Windows: *Remote Desktop Connection* (`mstsc`).
2. **Connect.** Tailscale must be on there too, logged in to the same tailnet. Add the PC `roaas-lab` (or its
   `100.x.y.z` address from the report).
   - Log in with this PC's Windows account and its **password**, not the PIN.
   - For a Microsoft account, the user name is its e-mail address. If the password is refused, log on once at the lab
     PC with the password instead of the PIN, then try again.
3. **Expect:** the lab PC's desktop, with the agent's window as it was.
4. **Leave** by closing the client's window.
   - Never use Windows' *Sign out*. In an Italian Windows, the Start menu's *Disconnetti* **is** sign out: it ends the
     session and the agent.
5. **Optional check that the university network is shut out.** Turn Tailscale off on the client (on the university
   network) and connect to the `Internet via` address noted in A5. It must fail. Turn Tailscale on again.

### A7. Back to work (agent, then the person)

- **The agent** reports to the person, in a short table:
  - the Windows edition;
  - the Tailscale name and address;
  - the robot route before and after;
  - the internet route;
  - the Remote Desktop lines;
  - the `RESULT:` line.
- **The person** runs `roaas ops resume` in a "ROaaS ops" window.

### Windows Home

Windows Home cannot accept Remote Desktop. Stop after A1 and tell the person. The choices are:

- upgrade the PC to Windows Pro;
- or plan another way in: SSH, plus a way to start the agent in the person's session.

That other way is not in this guide.

## Part B: the restart test (the person, once, in the lab)

This proves that the PC comes back by itself after a Windows Update restart. Do it when no buyer is expected: the
agent is off until the logon.

1. Restart Windows. **Do not log on at the PC.**
2. From the other computer, within a few minutes, `roaas-lab` shows as connected in Tailscale.
   - **If it never does:** the Wi-Fi connects only after a logon, which an `eduroam` profile with personal
     credentials does. Write it down; the fix is a Wi-Fi profile for the machine (the university's IT) or a wired
     internet port.
3. Connect with Remote Desktop and log on. After about 30 s the agent's window opens by itself (the Startup shortcut,
   D31).
4. In a "ROaaS ops" window, `roaas ops status` shows the agent online.

## Part C: using it from home (the person)

**Connect:** Windows App → `roaas-lab`. **Leave:** close the window, never *Sign out* / *Disconnetti*.

| Situation | What to do |
| --- | --- |
| The PC restarted (Windows Update) | Connect and log on: the agent starts by itself after 30 s |
| The agent's window says "The agent stopped" | Close that window, then double-click **ROaaS agent** on the desktop |
| `roaas ops status` says offline but the window looks alive | Wait a minute: the agent reconnects by itself. Still offline, and `roaas ops job` shows nothing `running`: Ctrl+C in its window, close it, then the desktop shortcut |
| A run looks wrong | Ctrl+C in the agent's window stops and disables the arm, and the job fails. This is a software stop, not an emergency stop |
| Update the code | In a "ROaaS ops" window: `git -C C:\roaas pull`. If `provider\` changed: `cd C:\roaas\provider; pip install -e ".[agent,test]"`, then restart the agent as above, only while no job is `running` |
| Copy files to or from the lab PC | Windows App → the PC's settings → *Folders*: a folder of your computer appears in the lab PC's File Explorer |

**Never from home:**

- **Type `ENABLE`.** On-site approval means someone at the arm. For runs while you are away, use approval by email
  (D35).
- **Clear an alarm, enable the arm, open DobotStudio Pro, or start anything that moves the robot.** Nobody sees the
  cell: there is no camera yet.
- **Close the agent's window (X) during a run.** Windows ends the agent at once and the arm may keep moving. Use
  Ctrl+C.
- **Turn on Remote Desktop from Windows' Settings.** That switch opens it to every network again. Use the script's
  `-Apply`.
- **Change Tailscale's preferences on the lab PC** (subnets, exit node, DNS). Run the report after any doubt:

  ```powershell
  powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\remote-access.ps1
  ```

**What this does not cover:** knowing that the agent dropped. Until notifications other than email exist, check
`roaas ops status` (or the site) before you count on the lab.

## Undo

1. In an elevated PowerShell, run the command below. It turns Remote Desktop off and removes the
   `ROaaS-RDP-Tailscale` rule. Windows' own Remote Desktop rules stay off.

   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\remote-access.ps1 -Remove
   ```

2. Uninstall Tailscale from Settings → Apps, and remove `roaas-lab` from the Tailscale admin console.
