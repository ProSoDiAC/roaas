# First real ROaaS job (phase 8): run-day guide

> **Superseded (2026-12-09).** Phase 8 was done another way: a production purchase by a throwaway buyer,
> `scripts/real_test_buyer.py`, approved by email (D35, D39). Stages B and C below assume Crow hosting our adapter,
> which D33 replaced. Stage A (automatic mode with the simulated robot) still applies to automatic mode.

Three stages. Each one proves a part of the chain before the arm moves for a buyer. The commands run on the lab
PC (Windows PowerShell) unless stated otherwise. The cloud is `https://roaas.roaas-cloud.workers.dev`.

The token goes in at a hidden prompt, so it is not shown and not kept in the history. Use these lines wherever
this guide says **(token)**:

```powershell
Set-PSReadLineOption -HistorySaveStyle SaveNothing
$s = Read-Host "LAB_TOKEN" -AsSecureString
$env:ROAAS_LAB_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
```

## Stage A: automatic mode with the simulated robot (no Crow deal, the arm does not move)

1. **Update the code:**

   ```powershell
   git -C C:\roaas pull
   cd C:\roaas\provider; Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass; .venv\Scripts\Activate.ps1
   pip install -e ".[agent,test]"; pytest -q
   ```

   Expect no `failed`.
2. **The administrator's public key.** It is not secret; it is the line in `roaas-ops/admin-policy.pub`. Write it
   once:

   ```powershell
   Set-Content -Path C:\roaas\admin-policy.pub -Value "ed25519:vOuYiZieFVkLpvz96MTNmhd6X5bF9ZjG4bsiIyDb8hU=" -Encoding ascii
   ```

3. **Window A:** `python C:\roaas\kits\dobot_kit\fake_dobot.py`.
4. **Window B:** activate the environment, then **(token)**, then:

   ```powershell
   roaas agent --cloud https://roaas.roaas-cloud.workers.dev --robot-info C:\roaas\kits\dobot_kit\lab_limits_cr3a.json --keys-dir C:\dobot_kit\keys --out C:\roaas\rehearsal\episodes --approval auto --policy-key C:\roaas\admin-policy.pub
   ```

   Expect:
   - `AUTOMATIC MODE`;
   - `connected to wss://…`;
   - `policy v1 for dobot_cr3a … (from the cloud, signature verified)`.
5. **Window C:** activate, then **(token)**, then `roaas ops status --cloud https://roaas.roaas-cloud.workers.dev`.
   Expect `ACCEPTING JOBS` and `approval: AUTOMATIC (no ENABLE)   signed policy: v1`.
6. **Quote check, from the administration side:**
   - a 3-waypoint order at 75% is quoted 200 tUSDC;
   - the same order at 80% is refused by the policy;
   - J1 = 25° is refused by the lab limits.
7. **Stop:** Ctrl+C in window B, then window A.

## Stage B: a rehearsal deal on Sepolia (simulated robot, with Crow)

Needs Rafa hosting the **rehearsal** adapter files (`crow/rehearsal/`) with our secrets, and his buyer agent
holding its quote credential.

1. Windows A, B and C as in stage A. Window C must show `ACCEPTING JOBS`.
2. Rafa's buyer agent asks for a quote, agrees and funds. Follow the job with `roaas ops queue --cloud …`:
   `started → claimed → awaiting_approval → running → packaged → delivered`.
3. Window B shows the 10 s warning, then the simulated run, then `the deal's checks` and `delivered to the cloud`.
4. Crow releases the payment. Rafa confirms, or read `escrowState` at
   `https://api.crow.direct/v1/commitments/<id>`.
5. Stop as in stage A.

## Stage C: the first real job on the CR3A (with Crow, the operator watching)

Needs Rafa switching his adapter to the **production** files (`crow/`).

**Preparation:**

1. **The robot:** controller on, no alarm. In DobotStudio Pro select **TCP mode**, then disconnect and **close
   it**.
2. **Check the robot:** `python C:\dobot_kit\probe.py --host 192.168.5.1`. Expect no alarm, the robot disabled
   (mode 4) and ready.
3. **The cell:** nobody inside. The operator stands at the emergency stop and stays there for the whole run.
4. **Window C:** **(token)**, then `roaas ops pause --cloud …`. Nothing may start until you resume.

**Run:**

5. **Window B:** **(token)**, then the serial salt the same way:

   ```powershell
   $t = Read-Host "DOBOT_SERIAL_SALT" -AsSecureString
   $env:DOBOT_SERIAL_SALT = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($t))
   ```

   Then start the agent:

   ```powershell
   roaas agent --cloud https://roaas.roaas-cloud.workers.dev --robot-info C:\dobot_kit\robot_info_cr3a.json --host 192.168.5.1 --live --approval auto --policy-key C:\roaas\admin-policy.pub --keys-dir C:\dobot_kit\keys --out C:\roaas\episodes
   ```

   Expect `AUTOMATIC MODE`, `connected`, and `policy v1 … signature verified`.
6. **Window C:** `roaas ops status --cloud …` must show the robot ready, `approval: AUTOMATIC`, `policy v1`
   and paused. When you are at the emergency stop: `roaas ops resume --cloud …`.
7. **Tell Rafa to go.** His buyer agent quotes and funds; the job reaches the agent.
8. **Window B:**
   - it shows `AUTOMATIC RUN: the arm starts in 10 s` and the program;
   - the arm runs the order and is left disabled;
   - then `the deal's checks` and `delivered to the cloud`.
   - **Any doubt during the warning:** `roaas ops pause` in window C stops it, and nothing will have moved. The
     emergency stop always works.
9. Crow releases the payment.

**Afterwards:**

10. **Stop:** `roaas ops pause --cloud …`, then Ctrl+C in window B, then close every window so the tokens are
    gone.
11. **The numbers:** `samples`, `duration_s` and the violations, from the manifest's `stats` in the episode
    folder under `C:\roaas\episodes`, plus the times (funded, warning, delivered, released). They go into the
    next decision.
