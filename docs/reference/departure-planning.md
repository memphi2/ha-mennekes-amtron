# Charge for your next departure

[User guide](../guide/README.md) · [Dashboard cards](../guide/README.md#dashboard) · [Help](../guide/troubleshooting.md)

Choose a target percentage and one departure time. The integration starts
charging as late as it safely can, charges at full current and reduces to 6 A
toward the end, so the car reaches the target at departure. Full current is
the **Charging current limit** you set, or the wallbox maximum without a limit.
This is optional; ordinary percentage and kWh targets work without a departure
plan.

**A departure plan may lift a manual charging pause.** Clear **Target time**
when you want the vehicle to stay paused. **Clear targets** removes the target
time together with the energy, cost and vehicle charge targets. A percentage target on its own never
resumes charging.

The departure belongs to a car's [vehicle profile](vehicle-setup.md).

[First trip](#example-ready-tomorrow-at-0730) · [Choose a time](#choose-a-time-for-this-trip) · [Cancel](#change-or-cancel-a-trip) · [Climate](#climate-before-departure) · [How it plans](#how-the-service-plans)

## Example: ready tomorrow at 07:30

1. Configure the car's [charge level](vehicle-setup.md) and set **Vehicle charge
   target** to the percentage you want, for example **80%**.
2. Enable departure planning and provide **usable** battery capacity. Choose
   a fixed value or a suitable HA entity; a configured BavarianData profile can
   supply it when that source is available. Optionally set a
   [minimum charge level](#minimum-charge-level) the car charges to at once.
3. Set **Target time** to tomorrow's full date and **07:30**, or copy that
   trip from a calendar or vehicle timer.
4. Check the displayed date, time, target and planning status.
   The `planned_start` attribute of **Charging wait reason** shows when
   charging starts, or started, for this trip. Unlock and authorize the car as required. The plan cannot bypass those restrictions.
5. To add climate, install the [preconditioning blueprint](blueprints.md#start-vehicle-climate-before-departure)
   and choose the HA action and lead time you want.

Manual time, calendar and vehicle import can all remain available. You choose
which one supplies the next trip; importing a recurring vehicle timer still
creates only one HA departure plan.

## Enable planning

Set up a vehicle charge-level source and a positive **Vehicle charge target**
first. Open the profile under **Configure → Vehicles**; after its name and charge level, the setup reaches **Next departure**. Choose **Configure departure planning** and enable departure planning. Choose
a fixed **usable battery capacity** in kWh, a suitable value from the active
vehicle profile, or an entity that reports it in kWh or Wh. Only the chosen
capacity input appears. The integration never guesses
it from the nominal model capacity.

## Choose a time for this trip

Manual entry is available once planning is enabled. Calendar, dated entity
and vehicle-provider inputs are separate optional choices; select only the
ones you want to use. They do not require each other.

Set **Target time** to a full date and time. This is a one-trip target, not
a repeating daily plan. Manual entry, calendar selection and optional vehicle timer
selection can coexist; choose the source you want for each trip.

### Calendar

For a calendar, enable the calendar option in **Next departure**, then select a
**Departure calendar** and enter the **exact event title**. Run the
`mennekes_amtron_rtu.use_calendar_departure` action to copy the first
matching timed event within the next 14 days into **Target time**. All-day
events are ignored. Calendar changes after selection do not alter the copied
time; run the action again to import the updated event. The
[calendar blueprint](blueprints.md#plan-the-next-trip-from-a-calendar) can
perform this selection ahead of the next trip using a Toggle helper.

### BavarianData climate timer

To use the active BavarianData profile's timers, enable **Use vehicle departure
timers** in **Next departure**. You do not need to select the integration and car
again. Run the `mennekes_amtron_rtu.use_vehicle_departure` action when you want
to copy the next active climate timer. Other vehicle integrations can supply the generic SoC, capacity and dated
departure entities described here.
The adapter reads the vehicle's last locally
published Home Assistant states; it does not fetch BMW cloud data or change the
vehicle's timers. Those states may be cached, so check **Target time** after
importing, especially after changing the timer in your car or the BMW app.

**Not every car sends its timers.** On an i4 and an i5, BMW CarData reported
only that a departure timer is set, not its time, even with the timer fields
ticked in the data selection ([BavarianData #308](https://github.com/JustChr/BavarianData/issues/308)).
**Use vehicle departure timers** is offered only when
BavarianData has enabled action, hour and minute sensors of at least one timer;
**Target time** names the timer entities in use. Otherwise, take the
departure from a calendar or a date/time entity instead.

- BMW streams the timers only when they are ticked in the car's data selection.
  BavarianData's **Choose streamed data** does not tick them, even with the
  *Metadata* cluster selected. In the BMW portal, open the car's **BMW CarData**
  page, choose **Change data selection** under **CarData Stream**, and tick the
  action, hour and minute fields of each climate timer you want to use (German
  portal: *Aktion/Stunde/Minute für Überschreiben der Klimazeitautomatik* for
  the one-off timer, *… Zeitautomatik 1/2 an Wochentagen* for the weekly ones).
  Save, then change the timer once in the car or the MyBMW app: the sensors
  only appear after the car has sent their values.
- Enable the **action**, **hour** and **minute** sensor for each timer you want
  to use in the BavarianData device's entity list. These diagnostic entities
  start disabled. The timer's action must report `activate`; missing or
  unavailable values are ignored.
- The one-off timer (`overwriteTimer`) supplies a clock time, without a date.
  The import uses its next occurrence within the coming 24 hours.
- For recurring timer 1 or 2, select the timer's weekdays
  to match the days configured in your vehicle. BavarianData does
  not expose those days. Leave a timer's day selection empty to ignore it.
- **Vehicle time zone** defaults to Home Assistant's time zone. Override it
  when the vehicle's timer uses another zone, for example `Europe/Berlin`.
  Nonexistent clock times during a daylight-saving change are skipped.

The vehicle departure button selects the earliest usable upcoming occurrence once. It does
not turn a recurring vehicle timer into a recurring HA charging plan. A copied
vehicle or calendar time stays selected until you replace or clear it.

### An existing departure-time entity

A vehicle integration that already supplies a full dated timestamp can instead
be selected by enabling the optional **Departure time entity** source. An `input_datetime` with both date
and time also works. This optional source can automatically select a new future
timestamp. A manual, calendar or vehicle selection takes priority over the source's
current timestamp; it can be replaced when that timestamp changes to a new
trip. A different time-zone representation of the same instant is still the
same trip and does not reactivate a cleared plan. Clearing **Target time** cancels the selected plan without changing the
percentage ceiling. A pause the plan itself had set ends with it, so the car
charges again; any other setting of the wallbox stays as it is.

## Change or cancel a trip

Disabling departure planning clears its selected trip and cancels commands queued
by that plan. It keeps the ordinary percentage target. A pause the plan set
ends, so the car charges as it would without planning; a pause you set by hand
stays.

## What the plan changes while charging

The planner uses the current vehicle SoC, remaining time, usable capacity,
known wallbox limits and phase information. It works in three steps:

1. **Wait.** Charging stays paused until the energy still needed takes the
   remaining time at full current, plus the
   [reserve](#reserve-before-the-start) you set, none by default. The
   `planned_start` attribute of **Charging wait reason** shows that time.
2. **Full current.** Charging runs at the **Charging current limit** you set,
   or at the wallbox's maximum current without a limit. Step 1 plans with the
   same current, so a lower limit starts earlier. Changing the limit replans
   the trip.
3. **Finish at 6 A.** Once the rest fits the remaining time at 6 A, the plan
   reduces to 6 A and lands on the target at departure instead of early.

Because the current changes at most every five minutes, the plan looks one such
window ahead near the end. Instead of jumping straight from full current to
6 A, it can set an intermediate current for that window, rounded up to whole
amperes and never above the current cap, so that only the energy above the 6 A
path is spent early. A last window shorter than five minutes uses the time that
is actually left. A charge that is already ahead never goes below 6 A and does
not pause again just to use up time.

### Minimum charge level

Waiting for a late start leaves the car at its arrival level for hours. Set
**Minimum charge level (%)** in the departure planning options to keep a
reserve for an unplanned trip: while the car is below that level, the plan
charges at once at full current and shows **Charging to the minimum level**.
At the level it pauses and waits for the planned start as usual; the
`planned_start` attribute keeps showing that start. The level is part of the
target, not extra, and **0** switches it off. It applies per
[vehicle profile](vehicle-setup.md).

The current still changes at most every five minutes, so charging can run a
little past the level. A car whose charge level drops below it again while it
waits charges back up to it.

### Reserve before the start

Without a reserve the plan starts just in time for the estimated charging
power. A car that charges slower than estimated, e.g. in the cold, then
reaches the target late. Set **Reserve before the start (min)** in the
departure planning options, from 0 to 120 minutes, to start that much
earlier. The plan uses the extra time up at 6 A at the end where it can; with
6 A as the limit the car is ready up to that much earlier and stops at the
target. It applies per [vehicle profile](vehicle-setup.md).

Each SoC report recalculates this. A charge that is faster than estimated never
pauses again once it has started; it reaches the 6 A step sooner. A slower one
returns to full current. **An active departure plan can lift even a
manually set charging pause** to meet the selected time. To prevent that,
clear **Target time**. The ordinary percentage target without a departure
time still only limits charging and never resumes a pause.

With [Virtual Plug & Charge](vehicle-setup.md#optional-virtual-plug--charge)
plugging in a recognized car does not start charging ahead of
an armed plan. The release waits until the plan has paused until its start or
set its current.

The plan applies only after the selected car confirms the
plug-in. Another car shows **Car not confirmed** and gets no plan; a pause the
plan set earlier ends. See
[the car's rules apply only to that car](vehicle-setup.md#the-cars-rules-apply-only-to-that-car).

## Climate before departure

The optional [calendar and preconditioning blueprints](blueprints.md) select
one trip and run your chosen vehicle action before departure. The vehicle
determines whether preconditioning draws grid or battery power; completed
charging targets still apply. Once the target is reached, the charging plan
cannot resume another charge. The same trip is planned again when the target
no longer counts as reached and the car is below it: after you raise or set
the target again, clear a reached energy target, or plug in again after the
car reported less. Every target change recalculates the plan. **Target time**
remains visible until that time so the climate blueprint can still run, then
clears automatically.
**Target time passed** or **Target reached** then stays visible until the car is
unplugged.

## Limits and missing data

The planner assumes 230 V per phase and initially 90% transfer efficiency.
The wallbox reports the car's phases only while it draws current. The plan
therefore remembers each vehicle profile's phases from its
last charge. A car never seen charging is planned with three phases. A one-phase
car then starts later than it should and, without a reserve, reaches the
target late on that first trip; every later trip plans with one phase.
Car limits, missing or delayed SoC reports, unknown vehicle power, the 6 A
minimum, the wallbox's configured transition delay and HA outages can make
the exact target time impossible. Missing SoC or capacity data leaves the
current charging state unchanged.

With a direct USB or LAN entry the service runs inside HA, so the plan needs
HA running. Climate actions always need HA.

## How the service plans

The wallbox service plans the trip: inside Home Assistant for a direct entry,
in the [Modbus service app](../guide/README.md#3-connect-with-the-app-or-directly) for an app entry. Home Assistant
hands over the departure time, the selected car with its usable capacity and
remembered phases, every charge level together with the time the car reported
it, and the percentage target. The entities in Home Assistant show the
service's plan; you set, change and clear the trip there as described above.

- **With the app, the plan keeps running without Home Assistant.** A restart or
  outage of HA changes nothing. After a service restart the plan continues
  when the wallbox proves that the car stayed plugged in; otherwise it waits
  until Home Assistant confirms the car again.
- **The plan starts only for a confirmed car with a known charge level.** Home
  Assistant confirms the selected car for each plug-in. Without a charge level
  the status is **Waiting for vehicle charge level**.
- **Between two reports the service projects the charge level**: the last reported
  level plus the metered energy since then at the car's transfer efficiency,
  90% until the service has learned it. Energy charged before a report is not
  counted twice, because every report carries its own time.
- **The service learns each car.** From two reports of the car during one plug-in
  that lie at least ten percentage points apart, and the energy metered
  between them, it learns how much of the metered energy reaches the battery
  (60% to 100%; a slightly wrong capacity is absorbed as well). Every
  comparison moves the value by a part only, so one late report cannot shift
  the start by much. While the plan charges at full current, it also meters
  the power the car really draws, as a ceiling per number of phases,
  so it stays valid when the maximum current changes. With a **Charging
  current limit** below the wallbox maximum it meters nothing: what the car
  draws then says nothing about the most it can take. A car that draws less than the wallbox offers therefore
  gets an earlier start, and a reserve you set stays for the unexpected.
  Initially it uses the offered current and known phases. After at least two
  minutes of valid metered delivery at full offered current, a lower observed
  power updates the estimate immediately; increases are smoothed. The two
  minutes start once the meter shows the car drawing, so a car that is still
  waking up after the start does not count as a slow one. For example,
  offering 11 kW to a car that actually takes 5.5 kW no longer produces an 11 kW
  forecast after measurement. It replans from the observed rate and reports an
  unreachable target when necessary; it cannot recover time already lost.
  Both values are kept per vehicle profile for up to eight cars and survive a
  restart. This adds no separate charging history or extra Modbus polling.
- **The forecast runs to the percentage target.** **Charging wait reason**
  shows it as the attributes `estimated_finish` and
  `estimated_level_at_departure`. As long as the
  target is reachable, the plan lands on it at departure. Once it is not, the
  finish time lies after the departure and the level below the target.
- **At the projected target the service pauses** and shows **Charged to the
  estimated target**. This stop is provisional: a later report more than one
  percentage point below the target charges again, a report at or above it
  ends the trip as **Target reached**. Without another report the trip counts
  as reached at departure. A target at the car's own charge limit is not paused
  on an estimate, because the car ends that charge itself.
- **Manual and PV commands act at once.** The plan sets its current again five
  minutes after its last change at the earliest, and only when it differs by
  at least 1 A.
- **Guest charging has priority.** The vehicle planner does not control the guest
  connection, even after you manually pause it. Unplug the guest before returning
  to recognized-vehicle planning.

The plan's pause ends when the car is unplugged or another car is selected, so
the next car is not left paused. It also ends when the departure is cleared or
passes while the plan still paused, and when departure planning is switched
off. A pause you set by hand meanwhile stays until
you resume. Only a stop at the reached target is kept
until the car is unplugged.

The same goes for the plan's own current, such as 6 A at the finish: once the
plan no longer applies, the wallbox returns to the current you chose, so the
next charge without a trip does not run at the plan's current. A current or
pause you set meanwhile stays.

The bus owner also checks for a disconnected vehicle before
applying a planned command. Confirmed unplugging cancels that command, including
while HA is offline with the app. Manual controls remain available.

Current adjustments require at least 1 A difference and are spaced by at least
five minutes; the plan's status has stable states and adds no per-minute
history entries.

[Vehicle setup](vehicle-setup.md) · [Calendar and climate blueprints](blueprints.md) · [Troubleshooting](../guide/troubleshooting.md#targets-and-departure-planning)

The power measurement uses existing energy-counter polls without extra bus
requests or Recorder entities. Phase changes, vehicle changes, invalid meter
readings and pauses end a measurement window.
