# The drone's lab PC: the CR3A's mini PC (D42, D44)

The ModalAI Starling 2's lab agent runs on the same Windows mini PC as the DOBOT CR3A's, as a **second agent**, with
its own lab token, job API, signing key and episodes. Both reach their device on their own network: the CR3A over the
Ethernet cable (192.168.5.x), the drone over the Wi-Fi the mini PC already uses (Stack4Things). The drone is reached
over SSH with this Windows user's key (probe, logger, files) and over MAVLink, UDP port 14550 (PX4: its state, and the
flight). The agent flies the drone only for a funded and approved `field_survey`, and only while the pilot's
transmitter is connected.

Everything below runs in PowerShell, as the Windows user that runs the agents, with the drone on and its propellers
off (nothing below flies). Replace `192.168.44.124` if the drone's address changed; better, ask the network's administrator to reserve it
(the drone takes its address by DHCP, and runs no mDNS, so it has no name on the network).

## 1. SSH from the mini PC to the drone

```powershell
# the SSH client and the drone (TcpTestSucceeded : True). No ssh? As administrator:
#   Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0
Get-Command ssh
Test-NetConnection 192.168.44.124 -Port 22

# this PC's key: Enter twice (no passphrase: the agent starts by itself). In the user's .ssh folder, which only this
# user can read (OpenSSH refuses a key that others can read)
ssh-keygen -t ed25519 -f $HOME\.ssh\roaas_starling_ed25519 -C roaas-minipc-starling

# the key on the drone: answer "yes" to the drone's host key (it is saved in known_hosts; the agent refuses unknown
# hosts), then the root password
$pub = (Get-Content $HOME\.ssh\roaas_starling_ed25519.pub -Raw).Trim()
ssh root@192.168.44.124 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && echo '$pub' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"

# without a password now: prints m0054
ssh -i $HOME\.ssh\roaas_starling_ed25519 -o IdentitiesOnly=yes -o BatchMode=yes root@192.168.44.124 hostname

# a new root password (ModalAI's default is public); keep it with the lab's other passwords
ssh -t -i $HOME\.ssh\roaas_starling_ed25519 root@192.168.44.124 passwd
```

`adb shell` over USB-C still reaches the drone as root without a password: physical access is the fallback.

## 2. The code, and the drone's status from the mini PC

When no CR3A job is running:

```powershell
git -C C:\roaas pull
cd C:\roaas\provider
# the drone's extra: pymavlink (MAVLink), numpy and Pillow (the field's image); once, and after a pull that changes it
.\.venv\Scripts\python.exe -m pip install -e ".[agent,drone]"
.\.venv\Scripts\python.exe -m roaas.cli probe --robot modalai_starling_2 --host 192.168.44.124 --connection "ssh_key=$HOME\.ssh\roaas_starling_ed25519"
```

It reads only. Over SSH: the camera, IMU, VIO and vision-hub services, whether `voxl-logger` runs, free space, battery
and VIO. Over MAVLink, listening (it sends only the lab PC's heartbeat, which tells the drone where to answer): PX4's
heartbeat, armed or not, on the ground, local position, battery, the pilot's transmitter, PX4's pre-arm checks. It ends
with `"ready": true`; otherwise `reason` says why: VIO not OKAY and "no local position (VIO)" (the lens caps are on,
or the room is dark: PX4 answers, but has no position), "the pilot's transmitter is not connected" (switch it on),
"PX4 not reachable over MAVLink" (no heartbeat at all: the drone off, the Windows firewall, or the drone's
`voxl-mavlink-server`).

## 3. The second agent (once the drone's job API exists)

The drone's job API is `roaas-starling` (production, D45) or `roaas-starling-staging`; its lab token comes from the
administrator, as the CR3A's did. The production signing key was made before the first start (2026-12-17), so that its
fingerprint could go into the terms first:

```powershell
.\.venv\Scripts\python.exe -c "from roaas.core import signing; s = signing.make_signer('software', r'C:\roaas\keys-starling'); print(signing.fingerprint(s.public_key()))"
```

It makes the key only if the folder holds none; otherwise it prints the existing key's fingerprint. Production's is
`2191fe903c9a0d41540c88e8ed6b5e00cbd34b3e15ba0223c254e05ac86bade2` (D45).

The key folder inherits `C:\roaas`'s permissions, under which every user of the PC may read the key. Keep it to the
user the agent runs as, SYSTEM and Administrators (by SID, so it works in any Windows language), then check both lines:

```powershell
icacls C:\roaas\keys-starling /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"
icacls C:\roaas\keys-starling
icacls C:\roaas\keys-starling\recorder_key.pem
```

Neither may list `Users` or `Authenticated Users`. If the file still does, `icacls
C:\roaas\keys-starling\recorder_key.pem /reset` makes it take the folder's. The CR3A's key folder, `C:\dobot_kit\keys`
(`start-agent.ps1`'s default), inherits the same and can get the same fix.

```powershell
powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\save-lab-token.ps1 -Robot modalai_starling_2
powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\install-autostart.ps1 -Robot modalai_starling_2
```

This adds "ROaaS drone agent" (Startup and Desktop) and "ROaaS drone ops" (Desktop); the CR3A's shortcuts and token
stay as they are, and each agent refuses to start twice but not beside the other. The drone's agent:

- signs with its own key, made on its first start in `C:\roaas\keys-starling` (software key: the mini PC has no
  usable TPM). The fingerprint it prints goes into the drone's Crow terms (`roaas offers build --robot
  modalai_starling_2 --fingerprint ...`);
- writes `C:\roaas\starling_info.json` (the drone's description in every manifest) if it is missing;
- keeps its episodes in `C:\roaas\episodes-starling`;
- takes its approval mode from `C:\roaas\approval-mode-modalai_starling_2.txt` (`on-site` or `email`; no file: on-site).
  On-site: a funded flight waits in its window for `ENABLE <code>`, typed after checking that the pilot holds the
  transmitter, propellers and guards are on, lens caps off, the field clear and the drone on its pad facing the mark.
  Email (D35): no ENABLE; a flight approved from the email takes off after a 10 s warning;
- in both modes, flies **only while the pilot's transmitter is connected**: with it off the agent is "not ready", gets
  no quotes and starts no flight. Switching the transmitter off is the pilot's way to stop new flights;
- shows "not ready" while the drone is off, its battery is below 40 % or it is not on the ground, and then gets no
  quotes: nothing else to do.

`C:\roaas\approval-mode.txt` is the CR3A's only; each agent reads its own file.
