# Charging limits and timing

## Shared targets and target time

| Setting | Guest | Selected vehicle |
|---|---|---|
| **Energy target** | Additional wallbox kWh from when the positive target was saved | Same |
| **Cost target** | An amount in Home Assistant's currency from when it was saved; it sets the energy target | Same |
| **Target time** | Ends the charge at this time; start is immediate | With planning enabled: be ready for the next trip |
| **Vehicle charge target** | Ignored; its saved value remains | Stop at the reported battery percentage |

Energy and cost values are estimates from an uncalibrated meter reading (no
MID or Eichrecht conformity) and must not be used to bill others.

Choose **either kWh or a money amount**. Saving one replaces the other.
For guests, you can also set a **Target time**, alone or alongside that limit.
Charging ends at the first limit reached. With none set, no automatic limit is added. Set the
energy, cost or vehicle charge target to **0** to disable it. Clear the time separately; in the Mushroom example, hold the time chip. **Clear targets** removes all of them at once.

Saving a positive kWh value starts a fresh baseline. Guest start uses that
baseline, including energy already delivered since it was set. It does not
restart the counter. Change or disable an already reached goal before resuming.
Vehicle-profile changes cannot replace an active guest's target time; edit it
explicitly in HA or the app. There is one target time, and the wallbox service
keeps it: a time changed while a guest charges stays as changed afterwards, and
a time can only be set while the service is reachable.

## Guest charging

**Requires write access.** No vehicle profile is needed.

1. Plug in the car.
2. Optionally choose **Energy target** (kWh) or **Cost target** (money). You can also set a future **Target time**. In the app, save each changed field before starting.
3. Press **Start guest charging**. This requests release and start together,
   lifts a manual pause and grants this plug-in permission even with virtual
   Plug & Charge enabled. A hardware write interval may still delay execution.
4. Check **Total power** and **Charging wait reason**. **Guest charging** is on
   while the guest charges. To stop early, use the normal pause switch, the
   app's **Pause guest charging** button, or unplug.

The guest uses the normal current setting. Its vehicle percentage target and
vehicle plan are ignored. Locks, faults, local RFID authorization and electrical
limits still apply. Unplugging ends permission; a waiting guest start must not
release another car.

With the app, an HA Core restart leaves the app running; a direct entry's
service restarts with HA. After a service restart, guest permission and limits
are restored only when wallbox readings establish the same plug-in. A
deliberate pause stays paused. Without sufficient evidence, or if the saved
time is inconsistent, the service stops charging and needs a new guest start. Check the
limits first.

## Understand the readings

By default, the wallbox status updates every five seconds and measurements
every 30 seconds. When the wallbox reports idle, measurements update at most
once a minute. A change of charging state triggers a fresh reading. The
heartbeat runs separately while control is enabled.

**Total power** is actual charging power; **Signaled current** is what the wallbox
offers. **Session energy** counts the current session; **Total energy** is the
lifetime counter. **Vehicle connected** alone does not mean charging is allowed.

For a waiting charge, start with **Charging status** and **Charging wait
reason**; its attributes show a queued change and the active limits. **Connection quality** includes the `heartbeat` attribute (`ok` or
`problem`). [All entities and their meanings](entities.md).

The charging status distinguishes **Checking status** (briefly differing readings),
**State is ambiguous** (still differing after two polls and at least ten seconds)
and **Waiting for readings** (required values missing). A confirmed fault is
shown immediately. [What these messages mean](../guide/troubleshooting.md#charging-status-is-being-checked).
The app and Mushroom examples show **Connection interrupted** for lost
communication; native HA entities remain **Unavailable**.

## Waiting between charging changes

The default state-change wait is **300 seconds**, configurable from 0–3600.
Current-register writes always keep a **five-second minimum interval**. A fresh,
confirmed absence of a car can remove the longer wait; unknown data cannot.
Reached energy/time limits bypass the longer wait but retain the write floor.

A pending action is accepted, not completed. Wait for its due time and readback.
Do not restart the app to force it. MENNEKES recommends more than five minutes;
use, for example, 360 seconds if you want to exceed that recommendation.

## Cancel a queued change

Use **Cancel pending change** to remove an unsent request. This does not reverse
a command already applied. The latest ordinary current request replaces an
older waiting current request. [A change did not run](../guide/troubleshooting.md#the-charging-current-does-not-follow).

## Configuration and options

Connection settings belong to the connection owner: **Reconfigure** for a direct
entry, or the app's **Connection** page. App current caps, waits and polling live
under **Settings → Runtime**. Configure vehicle profiles, costs and optional
planning in HA. [Settings map and restart requirements](../guide/README.md#where-do-i-change-settings-later).

## Energy target

A positive value limits additional energy measured at the wallbox; it is not
battery energy. The goal and baseline survive a restart. A missing or reset
meter causes a protective pause rather than a claim that the target was reached.
A meter reading or poll that fails for less than a minute is no outage and
pauses nothing.

A temporary meter outage can resume only a pause caused by that outage, with the
same goal and no intervening manual command. A reset counter needs a new goal;
a reached goal stays stopped while the car is plugged in. After an owner
restart, resume explicitly.

A reached energy or cost target belongs to the charge that reached it. Once
the wallbox confirms that the car was unplugged, the target is cleared and the
pause ends, whoever set it, so the next car charges without the previous limit. A
target that is not reached yet stays for the next plug-in.
[Target troubleshooting](../guide/troubleshooting.md#targets-and-departure-planning).

## Cost target

With charging costs configured, **Cost target** limits a charge by an amount
of money instead of energy. The service keeps the amount together with the
**Energy target** that carries it: at the price that applies now it arms the
energy the amount buys. The app's **Charging** page can set it, too, at the
last price Home Assistant reported. Home Assistant tells it each new price, at most once
a minute and only for a change of at least 0.1 ct/kWh; the service then books
the energy so far at the old price and re-arms the rest at the new one. It
therefore stops the charge on its own; while Home Assistant is down it keeps
the last price. With a dynamic price the amount is kept to within one 0.1 kWh
step per price change, and it rests on the same estimate as the charging
costs — it is not for billing.

Setting **Energy target** by hand ends the cost target, and setting the cost
target to zero clears both. Like the energy target it never starts or resumes
a charge. Without a current price a new amount is refused, and an armed one
keeps its last price.

## Phase switching

On supported wallboxes, use **Requested phases** to select single phase or all available phases.

**Pause before switching phases** is on by default. With a vehicle plugged in, the controller pauses, waits for confirmation and the configured grace period, then requests the new phases. If the vehicle was charging, the controller queues a return to its previous current after the state-change interval. A deliberate pause, a reached target, a withdrawn release or a different plug-in prevents a restart. The queue shows **Resume** while it waits.

If every vehicle using this wallbox supports switching during charging, you can turn the option off. In direct mode, open the integration’s advanced wallbox settings. With the Modbus app, open the integration’s wallbox settings or the app’s runtime settings; both save the value in the app. The controller then changes only the requested phases. The wallbox handles the electrical switch and its own switching pause: for about two minutes it gives no charging signal, and **Charging status** shows **Switching phases**. The car continues on its own afterwards. The setting also applies to guest vehicles. [Phase-switch help](../guide/troubleshooting.md#phase-switching-leaves-charging-paused).

## Heartbeat and Home Assistant restarts

| What happens? | Expected behavior |
|---|---|
| HA Core restarts, app keeps running | App heartbeat, accepted limits and handed-over vehicle planning continue |
| HA restarts with a direct USB/LAN entry | The service inside HA stops with it; heartbeat stops and wallbox fallback applies until HA is back |
| App, host or adapter fails/restarts | Heartbeat can stop; wallbox fallback applies |
| App starts again | Ordinary intent/limits are loaded; guest permission needs same-plug-in evidence |
| HA loses only its link to the app | HA controls are unavailable; this alone does not prove the app heartbeat stopped |

A restart of the service (the app, or HA for a direct entry) cancels unsent
queued commands. A restart is not permission to
undo a deliberate pause. [Configure fallback](../safety.md#the-heartbeat-and-what-happens-without-it)
and use [Repairs help](../guide/troubleshooting.md#heartbeat-or-service-connection-repair) when a fault remains.

## Energy dashboard and database size

Add **Total energy** to the HA Energy dashboard. This is monitoring, not a billing
meter. Use [Recorder settings](recorder.md) to keep useful energy history while
excluding noisy diagnostic values. No per-heartbeat history is required.
