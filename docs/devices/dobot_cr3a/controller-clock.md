# Setting the CR3A controller's clock

The controller's clock is off: on 2026-12-01 the PC was ahead of it by 25,246 s, about 7 h (D26). Nothing
depends on it: absolute times in the manifest come from the PC's clock, and the controller's timestamps are used
only for intervals. Setting it makes the controller's logs readable. Decision D17.

## Where

Source: [DobotStudio Pro user guide v4.7.0](https://a.storyblok.com/f/298593/x/b0023b1862/dobotstudio-pro-user-guide_v4-7-0_20251014_en.pdf),
section 10.1 "System settings" (pages 124–125) and the permission table (page 129). The TCP/IP protocol
([remote control interface guide v4.6.6](https://a.storyblok.com/f/298593/x/ce7fbaa06a/dobot-tcp_ip-remote-control-interface-guide-v4-6-6_20260527_en.pdf))
has no command to set the time, so DobotStudio Pro is the only way.

The guide says:

- **Where to find it:** **Settings → System settings → System time** shows the controller's time.
- **When it can be changed:** in **Default** or **Manual** mode, while **no project is running**.
- **The software offers the fix itself:** when the PC's time differs from the controller's, DobotStudio Pro
  shows a prompt that recommends matching them.
- **Who can change it:** "System time settings" is open to the **administrator** role only.

## Steps (on the mini PC)

1. **Before you start:** check the PC's clock (Windows settings, "Set time automatically" on). The PC must be
   right, since the controller takes its time from it.
2. **Change the time:** open DobotStudio Pro, connect to the robot with an administrator account, and go to
   **Settings → System settings → System time**. Accept the prompt to match the PC, or set the time by hand.
3. **Leave TCP mode set:** select **TCP mode** again, then disconnect and **close DobotStudio Pro**. The lab
   agent and Crow's pilot bridge need the dashboard free (D16).
4. **Check that the robot is ready again:** `python C:\dobot_kit\probe.py --host 192.168.5.1`, with no alarm and
   the robot disabled.

## What to expect afterwards

- **What to read:** the next recording's `pc_minus_controller_clock_ms` (in the manifest's `stats`) should drop
  from about 25,246,000 ms to near zero.
- **If it shows about ±3,600,000 ms instead:** the controller probably keeps local time (Italy is UTC+1, or
  UTC+2 in summer), while the PC's figure is in UTC. That is fine: only the spread matters, and it stays at a few
  milliseconds.
