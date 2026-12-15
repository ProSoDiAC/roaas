#!/bin/sh
# PX4 v1.14.3 SITL with SIH (PX4's own physics), headless, on this Mac only. Never connected to the real drone.
B=$HOME/dev/px4/PX4-Autopilot/build/px4_sitl_default
W=$HOME/dev/px4/run/instance0
mkdir -p "$W" && cd "$W"
export PX4_SIM_MODEL=sihsim_quadx
exec "$B/bin/px4" -d "$B/etc" -w "$W" -s etc/init.d-posix/rcS
