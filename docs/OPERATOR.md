# Operator guide (lab mini PC)

This guide is for the person at the robot. There are two ways to run (D27):

- **on site** (default): every job waits for you to type `ENABLE <code>` at the robot;
- **automatic** (`--approval auto`): jobs from listed buyers start by themselves, while you are on duty and have
  not paused. See "Automatic mode" below.

`ROAAS_LAB_TOKEN` must be set in the PowerShell window (`$env:ROAAS_LAB_TOKEN = "…"`). Replace
`<cloud>` below with `https://roaas.<subdomain>.workers.dev`.

## Start of a session

1. Prepare the robot:
   - controller on, no alarm;
   - **TCP mode** selected in DobotStudio Pro, then DobotStudio Pro **closed**;
   - robot **disabled** (mode 4).
2. Window 1, the agent:

   ```powershell
   roaas agent --cloud <cloud> --robot-info C:\dobot_kit\robot_info_cr3a.json --host 192.168.5.1 --live --keys-dir C:\dobot_kit\keys --out C:\roaas\episodes
   ```

   It prints `connected to wss://…`. Leave this window open: the approval prompts appear **here**.
3. Window 2, your commands. `roaas ops status --cloud <cloud>` must say `ACCEPTING JOBS`. If it does not, the
   reason is printed next to it:
   - `robot not ready`: alarm, wrong mode, or DobotStudio Pro connected;
   - `operator off duty`;
   - `paused by the operator`;
   - `lab agent not connected`.

## When a job arrives

You get an email (if configured) when a deal is funded. In window 1 the job appears:

```text
  ======== JOB WAITING FOR APPROVAL ========
  job job-4c857d3b49dbc518e1f8abcd   commitment 0x4c857d3b49dbc5…   buyer 0x42e0…
  deliver before 2026-11-27 10:15
  robot DOBOT CR3A, task joint_waypoints, order …
    MovJ home  [0, 0, 0, 0, 0, 0]
    …
  Type  ENABLE ABCD  to run,  DECLINE  to refuse it,  or Enter to leave it:
```

| You type | What happens |
|---|---|
| `ENABLE ABCD` (the code shown: the job's last 4 characters) | The robot runs, the recording starts **after** your approval, and the result is uploaded and delivered. Stay at the emergency stop until the robot is home and disabled |
| `DECLINE` | The job is refused for good. Nothing moves. The buyer gets the payment back after the delivery deadline |
| Enter, or anything else | Nothing moves; the job waits. `roaas ops retry <job>` asks again |

`ENABLE` alone is not enough. The code makes sure that a prompt left on screen cannot approve a different job
by mistake. Anything typed **before** the prompt appears is thrown away: type only once you have read the
program.

Before asking you, the agent has already checked the deal's terms with Crow. A job whose terms do not name the
order, or that does not suit the robot (rehearsal terms need the simulator, real deals the real robot), is
declined without asking. After your `ENABLE` the deadline is checked again: if too little time is left, nothing
starts.

## Commands (window 2)

| Command | Effect |
|---|---|
| `roaas ops status --cloud <cloud>` | Agent online? Robot ready? On duty? Paused? Queue |
| `roaas ops queue --cloud <cloud>` | The last 50 jobs, with their states and deadlines |
| `roaas ops close` / `roaas ops open` (with `--cloud <cloud>`) | Off duty or on duty: no new quotes while off duty; funded jobs stay queued |
| `roaas ops pause` / `roaas ops resume` (with `--cloud <cloud>`) | A temporary stop for new quotes, for example during maintenance |
| `roaas ops retry <job> --cloud <cloud>` | Sends a waiting, failed or declined job to the agent again (refused in the last 10 min before its deadline) |
| `roaas ops decline <job> --cloud <cloud> --reason "…"` | Refuses a job without being at the robot |

## End of a session

Run `roaas ops close`, then Ctrl+C in window 1. With the agent stopped, Crow quotes are refused automatically.

## When something goes wrong

- **The run aborts or fails verification.** The job becomes `failed` with the reason. Fix the cause, then run
  `roaas ops retry <job>`. Nothing was delivered, so a new run is fine.
- **"The deal's checks would refuse this delivery".** The agent ran the deal's own checks on the delivery and at
  least one failed, so it kept the delivery in the lab. The reason names the check. Fix the cause and retry.
- **"Interrupted: the lab agent stopped during the run".** The agent crashed or was closed during a run. The
  job is never run again by itself: check the robot, then `roaas ops retry <job>` if there is time left.
- **The robot needs maintenance.** Run `roaas ops pause`. For jobs already funded, use `roaas ops decline` or
  let them wait if you will be back before their deadline.
- **A delivery deadline passes without a delivery.** Crow refunds the buyer the price and the fee
  automatically. There is no penalty beyond not being paid.
- **Emergency.** The emergency stop always comes first. The software leaves the robot disabled at the end of
  every run and on every error.

## Automatic mode (D27, D28)

The rules for automatic runs are the robot's **signed policy**: buyers allowed, highest speed, runs a day,
warning length. The administrator publishes it from their own computer, and the lab PC checks the signature with
the administrator's public key, which is the only thing it needs to keep:

```powershell
roaas agent --cloud <cloud> --robot-info C:\dobot_kit\robot_info_cr3a.json --host 192.168.5.1 --live `
    --approval auto --policy-key C:\roaas\admin-policy.pub --keys-dir C:\dobot_kit\keys --out C:\roaas\episodes
```

The agent prints the policy it applies, for example `policy v1 for dobot_cr3a: 1 buyer(s), speed up to 75%, at most
10 runs a day, 10 s warning`. `roaas ops status` shows `approval: AUTOMATIC` and the policy's version.

- **Before anyone enters the cell: `roaas ops pause`.** While paused or off duty, funded jobs wait in the cloud;
  `roaas ops resume` (or `open`) sends them.
- **Each run shows a warning** with the program before the arm is enabled. A pause typed during the warning still
  stops it, and nothing will have moved. The emergency stop always works.
- **A job is declined, never run,** if its buyer is not in the policy, or its speed or task type is not allowed.
  Above the daily limit it fails and can be retried the next day with `roaas ops retry`.
- **No policy, or none signed by the administrator:** nothing runs automatically; funded jobs wait.
- **Ctrl+C in the agent window stops the agent, not the switches.** When it starts again, jobs that never reached
  the robot are sent again and may start. Pause first if you do not want that.
- **Still missing (D27):** the camera and the university safety office's approval. Until then the pause switch is
  the only protection while someone is in the cell.

### Changing the rules (administrator, on the Mac)

```bash
cd ~/dev/roaas
export ROAAS_LAB_TOKEN=...            # the lab token
PYTHONPATH=provider provider/.venv/bin/python -m roaas.cli policy set --cloud <cloud> --key secrets/admin-policy.pem \
    --buyers 0x...,0x... --max-speed 75 --jobs-per-day 10 --warning-s 10
PYTHONPATH=provider provider/.venv/bin/python -m roaas.cli policy show --cloud <cloud> --policy-key secrets/admin-policy.pem.pub
```

Each `set` publishes the next version; the agent picks it up at once if connected, or when it connects.

