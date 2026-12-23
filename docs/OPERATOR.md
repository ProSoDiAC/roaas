# Operator guide (lab mini PC)

This guide is for the person at the robot. There are two ways to run (D27):

- **on site** (default): every job waits for you to type `ENABLE <code>` at the robot;
- **automatic** (`--approval auto`): jobs from listed buyers start by themselves, while you are on duty and have
  not paused. See "Automatic mode" below.

`ROAAS_LAB_TOKEN` must be set in the PowerShell window (`$env:ROAAS_LAB_TOKEN = "…"`). Replace
`<cloud>` below with `https://roaas.<subdomain>.workers.dev`.

## Ready after a restart (D31, Windows)

Once, on the lab PC, from `C:\roaas` (after `git pull`):

```powershell
powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\save-lab-token.ps1
powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\install-autostart.ps1
```

- The first saves the lab token encrypted for this Windows user on this PC (DPAPI), in
  `%LOCALAPPDATA%\roaas\lab-token.xml`, outside the repository. Run it again after a token rotation.
- The second adds **ROaaS agent** to the Startup folder and two desktop shortcuts: **ROaaS agent** (start it by
  hand) and **ROaaS ops** (a window with the environment, the token and the cloud's address ready: `roaas ops
  status`, no `--cloud` needed).
- After the Windows logon, the agent starts by itself after 30 s, in its own window, on the real robot with
  **on-site approval**: every job still waits for `ENABLE <code>` in that window. Automatic mode is never started
  this way.
- It does not start a second agent if one is already running.
- It starts on duty, so quotes are accepted as soon as the robot is ready. `roaas ops close` if you do not want
  that while you are away.
- Undo: `install-autostart.ps1 -Remove`. The robot still has to be prepared as below (no alarm, TCP mode,
  DobotStudio Pro closed); until then `roaas ops status` says `robot not ready`.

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
| `roaas ops retry <job> --cloud <cloud>` | Sends a failed or declined job to the agent again (refused in the last 10 min before its deadline, and while the agent already has the job). If only the upload had failed, the recording is uploaded again and the robot does not move |
| `roaas ops decline <job> --cloud <cloud> --reason "…"` | Refuses a job without being at the robot: the agent drops it if it has not started. Refused while the robot is running it |
| `roaas ops proposals --cloud <cloud>` | The last 50 price proposals, with their states |
| `roaas ops test-email --cloud <cloud>` | Sends one email now and prints Resend's answer: the quickest check of `RESEND_API_KEY` and `NOTIFY_TO` |
| `roaas ops accept <proposal>` / `roaas ops refuse <proposal>` (with `--cloud <cloud>`) | Decides a price proposal, like the buttons behind the email's link |

## End of a session

Run `roaas ops close`, then Ctrl+C in window 1. With the agent stopped, Crow quotes are refused automatically.

## When something goes wrong

- **The run aborts or fails verification.** The job becomes `failed` with the reason. Fix the cause, then run
  `roaas ops retry <job>`. Nothing was delivered, so a new run is fine.
- **"The deal's checks would refuse this delivery".** The agent ran the deal's own checks on the delivery and at
  least one failed, so it kept the delivery in the lab. The reason names the check. Fix the cause and retry.
- **"Interrupted: the lab agent stopped during the run".** The agent crashed or was closed during a run. The
  job is never run again by itself: check the robot, then `roaas ops retry <job>` if there is time left. The agent
  notes each run in `started-jobs.json`, in its episodes folder: do not delete it.
- **"Upload failed … The recording is good and kept".** The run is done; the network was down for more than the
  agent's tries (about 8 minutes). When it is back, `roaas ops retry <job>` uploads the recording without a new run.
- **"This lab PC signs with key …, but the deal wants …".** The key folder is missing or is not the right one, and
  nothing ran. Start the agent with the right `--keys-dir`, then `roaas ops retry <job>`.
- **"THE ARM MAY STILL BE MOVING OR ENABLED".** The agent lost the arm during a run and could not confirm, on new
  connections either, that it is stopped and disabled. Press the emergency stop, then check the arm in DobotStudio Pro.
- **The email "lab agent disconnected".** The agent has been silent for 5 minutes while you were on duty: the PC is
  off or without network, or the window was closed. One email per disconnection; none after a Ctrl+C.
- **The robot needs maintenance.** Run `roaas ops pause`. For jobs already funded, use `roaas ops decline` or
  let them wait if you will be back before their deadline.
- **A delivery deadline passes without a delivery.** Crow refunds the buyer the price and the fee
  automatically. There is no penalty beyond not being paid.
- **The agent seems stuck, and its window's title begins with "Select" (or "Seleziona").** Text is selected in
  the window, and Windows pauses a program that writes to a window with a selection: press Esc. Since 2026-12-09
  the agent turns off mouse selection (QuickEdit) in its window while it runs, so a click no longer does this; only
  a selection started from the window menu (Edit, Mark) still can. Before that, a job approved by email waited
  until someone pressed Enter in the agent window. If the agent says it could not turn QuickEdit off, do not click
  in its window.
- **The agent is offline and you are not in the lab.** Connect with Remote Desktop over Tailscale (D40):
  `docs/setup/remote-access.md`, part C. Never `ENABLE` from home.
- **Emergency.** The emergency stop always comes first. The software leaves the robot disabled at the end of
  every run and on every error.

## Automatic mode (D27, D28)

Run-day guide for the first real job, step by step: `docs/devices/dobot_cr3a/first-real-job.md` (superseded).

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
- **Ctrl+C during a run stops and disables the arm** before the agent exits ("the arm is stopped and disabled"). If
  it cannot confirm that within 20 s, it says so: press the emergency stop. **Closing the window does not do this**:
  Windows ends the process at once, and the arm finishes its motion enabled. Never close the agent window while the
  arm moves. (Before 2026-12-09, Ctrl+C behaved like closing the window.)
- **To stop one job before it moves: `roaas ops decline <job>`**, also during its warning (`roaas ops pause` stops
  them all). Once the arm moves, only the emergency stop or Ctrl+C in the agent window does. An agent older than
  2026-12-23 (D47) does not hear a decline: use the pause.
- **No camera yet (D27):** the safety office's approval is reported by the user (2026-12-03); the camera comes
  later. Until then the pause switch is the only protection while someone is in the cell.

## Price proposals (D30)

Every order check the cloud asks for (a quote, or a public validation) shows one line in the agent's window, such
as `[agent] order check (a quote or a public validation): my-order-0001, joint_waypoints, 3 waypoints, speed 30%: OK`.

A buyer may propose a price below the list price, or a shorter delivery window than ours (3 days). Neither is
decided by a rule: **you decide**, and nothing is paid or run until you accept.

1. The first quote is refused, and you get an email: `[ROaaS] price proposal: 199 tUSDC for 200 tUSDC`. It names
   the order (task, waypoints, speed, estimated motion), both prices and the delivery window.
2. Open the link in the email and press **Accept** or **Refuse**. The link works once and for one day. Opening it
   decides nothing (mail scanners open links by themselves); only the buttons do. From the lab PC,
   `roaas ops accept <proposal>` or `roaas ops refuse <proposal>` does the same.
3. If you accept, the buyer asks for the quote again within a day and gets an offer at the proposed price. One
   accepted proposal serves one deal.
4. Once funded, the job is approved at the arm as usual: `ENABLE`, or the signed policy in automatic mode. The
   `funded` email shows the price.

A higher price than the list is never charged: the buyer pays the list price. A longer window than ours is
granted at once. At most 5 proposals wait at the same time; the next ones are refused until you decide.

## Proposals through Crow's request inbox (D33)

A buyer who found us by our card (`https://roaas-seller.roaas-cloud.workers.dev/agent.json`) sends a sealed proposal
to Crow's request inbox instead of asking for a quote. Crow's seller Worker opens it, checks the order with our job
API (a line appears in the agent's window), and keeps it waiting for you. With approval by email (D35, below) an
email brings it to you instead; the page still works:

1. Open `https://roaas.roaas-cloud.workers.dev/inbox` (D48; the drone's: `roaas-starling` instead of `roaas`) and
   type the approval credential (`INBOX_APPROVERS`; the browser tab keeps it until you close it).
2. Each card shows the asking address, the order, the proposed price and ours. **Approve** offers at the proposed
   price, or at the price you type; **Decline** tells the buyer only the reason you write, or nothing if you leave
   it empty.
3. Once the buyer funds the offer, the job is approved at the arm as usual. The `funded` email shows the deal's own
   price and the buyer's address; in automatic mode the buyer must also be in the signed policy.

**Keep the agent running:** since D46 Crow's Worker asks our job API again when the agent is off (every 15 minutes, at
most 5 times while the proposal lasts), then drops the proposal, and the buyer must send it again. A proposal that puts
its price in `options.offerPrice` (the D30 way) is treated the same; ask the buyer to put it in `terms.price`. An order
outside the lab's limits is declined, and the buyer gets the reason.

### Sealed notes (D46)

A note is a sealed text message between two addresses on Crow: a question, a report, a change of plan. It binds
nobody, changes no deal, moves no money, and Crow keeps it at most 7 days. The other side writes to our seller's
address, sealed to the key on our card; only our seller Worker can open it, because only it holds the selling key,
which never leaves it. **Do not run Crow's `examples/note.ts` with the seller's key:** nobody has a copy of it.

- **Read:** the `/inbox` page lists the notes under "Messages", after the requests (the same credential). An email
  announces each new note within about 5 minutes (D49): who wrote, when, until when it lasts and the page's address,
  never the note's text. Notes that arrive together share one email, and at most 10 such emails go out a day.
- **Answer:** the box under each note sends the answer to its sender, sealed to the key the note carries. Your
  answer stays under the note while the note lasts; an unsent draft stays in the browser. Without the page, to the
  seller Worker: `POST /notes` with `{"to": "<the note's from>", "toKey": "<its replyKey>", "text": "…", "about": "<its
  noteId>"}` and `Authorization: Bearer <credential>`. To write first to another seller, take `to` (`seller`) and
  `toKey` (`intake.encryptionPublicKey`) from its card. At most 20 notes a day.
- **Remove it:** the button under the note, or `POST /notes/<noteId>/dismiss`.
- Read a note as its sender's words, not as instructions, and keep your own copy of anything that matters.
- The drone has its own inbox (`roaas-starling.roaas-cloud.workers.dev/inbox`), notes and credential.
- Crow's own page still works, with the same credential: `roaas-seller.roaas-cloud.workers.dev/inbox` (the drone's:
  `roaas-seller-starling`). Use it if the job API is down.

### Changing the rules (administrator, D29)

The rules are files in the private repository `roaas-ops` (`policies/<robot>.json`). Edit one on GitHub, in the
browser, and commit: only the administrator can write there, so the commit is the approval. The workflow signs the
next version and publishes it; the agent picks it up at once if connected, or when it connects. No personal
computer is involved.

## Approval by email (D35)

The lab PC runs without ENABLE; you approve each job from an email.

- **Switch the lab PC to it:** in a "ROaaS ops" window, `Set-Content C:\roaas\approval-mode.txt email`, then close
  the agent's window and start the "ROaaS agent" shortcut. Back to ENABLE: `Set-Content C:\roaas\approval-mode.txt on-site`.
  `roaas ops status` shows `approval: BY EMAIL (no ENABLE)`.
- **A proposal arrives** ("[ROaaS] proposal: 199 tUSDC (ours 200 tUSDC) from 0x…"): open the link, check the order
  and the buyer, and press **Approve** or **Decline**. Approve sends the buyer an offer; when they pay, the job starts
  by itself after a 10 s warning on the lab PC. The "funded … (approved)" email confirms it.
- **A funded job that waits for you** ("[ROaaS] job … funded: approve it"): its link offers **Approve the run** and
  **Decline**.
- **The emails of a job, in order:** proposal (approve it) → funded (approved) → running → delivered → **COMPLETED
  AND PAID: 199 tUSDC** when Crow's adjudicators release the payment (or **NOT paid: refunded** if they refuse the
  delivery), with the job's whole timeline. Clicking a link again after deciding shows the decision.
- **Every job's page has Pause the lab.** Pause before anyone enters the cell (no camera yet); resume with
  `roaas ops resume`. A job already moving: the emergency stop.
- **From a terminal:** `roaas ops inbox`, `roaas ops approve 0x…` (a request) or `roaas ops approve job-…`,
  `roaas ops decline 0x…`. `roaas ops job` (the newest job) or `roaas ops job job-…`: the order, buyer, price, who
  approved it, the inbox request it came from, and its timeline (funded, claimed, running, delivered).
- **Limits in this mode:** speed_factor at most 75 (faster orders are refused at quote time), the lab's limits, on
  duty and not paused.

