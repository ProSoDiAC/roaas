# PX4's simulator for the Starling 2's flights (D44)

`field_survey`'s flight code (`provider/roaas/robots/modalai_starling_2/flight.py`) is tested against PX4's own
simulator on a test computer: PX4 v1.14.3 (the drone runs 1.14) built for SITL, with SIH (PX4's built-in physics, no
Gazebo, no window). It listens on localhost only. It is never connected to the real drone.

Built on the Mac on 2026-12-15 (Apple M1, Xcode's clang 21, Homebrew's cmake 4.2), in `~/dev/px4`:

```sh
git clone --depth 1 --branch v1.14.3 --recurse-submodules --shallow-submodules \
    https://github.com/PX4/PX4-Autopilot.git ~/dev/px4/PX4-Autopilot
python3.11 -m venv ~/dev/px4/.venv
~/dev/px4/.venv/bin/pip install "empy==3.3.4" jinja2 pyyaml kconfiglib jsonschema future toml packaging numpy \
    pyros-genmsg setuptools psutil pymavlink lxml cerberus pyserial pyulog
cd ~/dev/px4/PX4-Autopilot
git -C platforms/nuttx/NuttX/nuttx tag nuttx-11.0.0                   # a shallow clone has no tags; PX4's version script wants one
sed -i '' '71s/-Werror/-Wno-error/' cmake/px4_add_common_flags.cmake  # clang 21 warns where PX4 1.14's code did not expect it
PATH=~/dev/px4/.venv/bin:$PATH CMAKE_POLICY_VERSION_MINIMUM=3.5 CCACHE_DISABLE=1 make px4_sitl_default
```

`CCACHE_DISABLE=1` because Homebrew's ccache on that Mac is broken (a missing libfmt); `CMAKE_POLICY_VERSION_MINIMUM`
because cmake 4 refuses PX4 1.14's oldest submodules otherwise.

Run it (`sitl.sh`, here): PX4 with the `sihsim_quadx` airframe, MAVLink on localhost (14540 for an onboard API such as
the lab agent, 14550 for a ground station). Then, from `provider/`:

```sh
ROAAS_PX4_SITL=udpin:127.0.0.1:14540 .venv/bin/python -m pytest tests/test_starling_flight.py
```

Two flights (the whole plan; Ctrl+C half-way: hold, then land) take about a minute. SIH's simulated GPS wanders about
half a metre, so the simulator's tests accept 0.7 m where the real drone, on VIO, gets 0.2 m.
