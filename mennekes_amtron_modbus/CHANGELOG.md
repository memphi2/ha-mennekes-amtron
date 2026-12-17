# Changes

## 1.0.4

- Use with integration 1.0.4: update the app first and the integration right after it.
- A departure plan keeps the reserve set in the integration's vehicle settings, 0 minutes by default; until now it started 30 minutes early.
- After a pause with a car plugged in, a resume within the state-change interval (about five minutes) now waits for it, as the wallbox requires.
- A departure plan that ends without a pause returns to the chosen current instead of keeping its own, such as 6 A.
- A pause by hand stays when the departure plan ends, and a new target time right after clearing the old one keeps the plan's pause.
- A charge target reached during the plan's or a phase switch's pause now ends that pause itself; a trip that ended as reached is planned again once the car reports a lower level.
- A charge ahead of its plan is no longer paused when the battery capacity is missing for a moment, and the learned charging power is measured only once the car draws.
- After a restart, a plan's lower current no longer becomes the chosen current, also without a limit or with a missing first reading.
- One failed meter reading no longer pauses an energy or cost target for five minutes.
- With Virtual Plug & Charge, a charging release switched off by hand stays off across Home Assistant restarts, and a cancelled release no longer leaves its permission behind.
- When the car leaves during a pause, ending the pause opens the charging release again, so the next car charges.
- A current changed twice within five seconds and then paused resumes at the latest choice; a phase switch resumes its charge after a second switch or a short read gap.
- Runtime settings saved before the wallbox was reached apply at once, and a shorter scan interval polls at once.
- A command refused because of a write interval no longer makes the app show as unavailable in Home Assistant.
- The charging page says what to do when it refuses a change, and the overview names an unplug as the reason a waiting release was dropped.
- A late reply from a LAN adapter no longer appears as a warning in the log.

## 1.0.3

- **Target time passed** and **Target reached** no longer stay after the trip: the message goes when the car is unplugged, and a time that passes without a car plugged in leaves none. The same old departure time is not taken again.

## 1.0.2

- A departure plan plans and charges with the charging current you set instead of always using the wallbox maximum; without a limit the maximum applies.

## 1.0.0

- First stable version of 1.0. Use with integration 1.0.0.
- Runtime settings save with one **Save** button: checked, stored and applied in one step.
- The charging status shows **Switching phases** while the wallbox withholds its charging signal after a phase change.
- Home Assistant can save the phase-switch pause and its wait through the app; the current cap, the intervals and the connection stay on the app's pages.

## 1.0.0b6

- Adds the optional preparatory pause for phase switching, enabled by default.
- Restores the previous charging current after a prepared switch when the same vehicle is still connected and charging remains authorized.
- Use with integration 1.0.0b7. Update the app first.

## 1.0.0b5

- Use with integration 1.0.0b6. Update the app first.
- Preserve the cost target’s currency and the committed kWh limit when tariff updates fail.
- Bound status waits during long commands and return structured service errors.
- Clarify guest energy, cost and time limits on the charging page.

## 1.0.0b4

- Fourth beta of 1.0.0. Works with integration 1.0.0b3 and 1.0.0b4.
- Every start from a pause, a resume or a new charging current such as a
  departure plan's start, opens the charging release again that the wallbox
  closed with the pause, unless it was switched off by hand, a charge target
  stopped the charge or Plug & Charge keeps it closed. A start that has to
  wait opens nothing until it runs.
- A phase switch while charging accepts the wallbox's own release closing as
  a confirmed pause and opens the release again afterwards.
- The meter log keeps the readings around a quick unplug and plug-in.

## 1.0.0b3

- Third beta of 1.0.0. Integration and app must both be 1.0.0b3.
- **API:** `plug_charge_authorize` with `end_pause` ends only a pause set by
  hand, from Home Assistant or the app, that the wallbox reads back; a pause
  of a plan, a target or guest charging stays, and so does one restored
  after a restart or one an armed departure plan keeps until its start.
- Thinning the meter log keeps the ends of a rest, so no energy moves into it.
- A guest stop that holds reads the bus and saves only when something changed.

## 1.0.0b2

- Second beta of 1.0.0. Integration and app must both be 1.0.0b2.
- **API:** `plug_charge_authorize` takes `end_pause`: the grant comes first,
  and a manual pause ends only after it succeeded. The new command
  `soc_stop_pause_end` ends only the stop pause the charge target wrote.
- A resume or unlock is admitted again on the bus right before its write.
- The meter log keeps the plug-in reading of a long plug-in and holds at most
  2048 readings.

## 1.0.0b1

- Beta of 1.0.0. Integration and app must both be 1.0.0b1; the API starts again at version 1,
  and each side refuses the other's older version.
- **Breaking (API):** the endpoints are under `/v1/`; a charge level carries
  its age (`soc_age`), and the app counts it as known for 15 minutes after the
  car reported it, no longer after a report of the car's limit or a poll.
- **Breaking:** control state saved by 0.10 is not taken over; confirm the
  reset in Home Assistant's Repairs and set the targets again.
- The Charging page keeps a draft that was changed elsewhere marked as
  changed when another target is saved, instead of saving it over the newer
  value.

## 0.10.0

- Publish the 0.10 service in both stable and beta app catalogs. Integration
  and app must both be 0.10.0; the API is version 3, and each side refuses the
  other's older version.
- **Breaking:** control state saved by an earlier version is not taken over;
  confirm the reset in Home Assistant's Repairs and set the targets again.
  The image runs as UID 10001 and the service gives up every capability; the
  app stays root for Supervisor's data, without any capability.
- **Breaking (API):** a command takes only its own fields, a value that is not
  permitted is refused with the error's name, and the commands `timed_current`
  and `cancel_timed_current`, the session summary and the fields
  `choice_revision`, `supports_plug_charge`, `supports_cancel_pending`,
  `supports_departure_plan` and `soc_transactions_supported` are gone.
- A direct connection in Home Assistant runs this same service.
- New commands: `cost_goal` and `cost_price` for a target as an amount of
  money, `unplug_release_config` to switch the release off after a confirmed
  unplug also while Home Assistant is not running, and `charge_note`.
- The service keeps the meter readings of the running and the last plug cycle
  (`charge_meter`, `POST /v2/energy`) in `charge-meter.json`.
- One account of the plug-in decides for Plug & Charge, guest charging and the
  unplug rule whether a car is connected. A reached energy or cost target ends
  with the unplug.
- The Charging page (`/charging`) sorts the targets by whom they apply to,
  sets the cost target in Home Assistant's currency and shows the price, the
  departure plan's status and planned start; the overview shows all targets in
  one card. The app keeps the one target time.
- After an unanswered request the line falls silent before the next one, so a
  late answer is never taken for the next (serial and Modbus RTU over TCP),
  and every guarded write is judged after that wait.
- A waiting pause, lock or withdrawn release is kept until something undoes
  it, and is repeated after five seconds when its reply did not come.
- A returned serial adapter is reopened within seconds; error 200 is recovered
  while the state cannot be saved; a page read behind a long command ends
  after five seconds; log lines start with their area.

## 0.9.1

- Report the trigger, timestamp and requested value of command results. Keep
  the trigger when a command waits, and show it in the app overview.
- Include automatic Plug & Charge release and denial in command activity.
- Explain brief status checks, missing readings and persistent ambiguity in
  the overview, with confirmed wallbox faults shown immediately.

## 0.9.0

- Publish the 0.9 service in both stable and beta app catalogs.
- Use one charging page for shared kWh/time limits and an explicit guest-start
  button. Resume proven same-plug guest permission and accepted departure plans
  across HA Core restarts.
- Completed charges for loss and cost estimates survive a failed poll or
  meter read and the plug-in and unplug transitions.
- A refused guest start or limit change names what to do, e.g. plug in the
  car or raise the reached limit, instead of an unconfirmed save.
- Old beta control state is not migrated; acknowledge a safe reset if requested.

## 0.8.2

- **Virtual Plug & Charge:** **Charging release** switched off by hand stops
  only the current connection and ends at the unplug. A stop saved earlier no
  longer refuses every later plug-in of the recognized car.

## 0.8.0

Stable release through **#apps**; it also updates existing **#apps-beta**
installations. Changes since **0.6.1**. Keep your app settings and data, and
update the app before the integration.

- **Virtual Plug & Charge:** the app keeps a car's grant through HA restarts,
  releases charging by hand for any car until unplugged when **Charging
  release** is switched on, and withdraws a grant only after 60 seconds of
  unknown wallbox state. Manual pauses, locks and reached targets stay in force.
- **Targets:** a target at the car's own limit follows that limit and lets the
  car end the charge; a target below it pauses the wallbox only with a car
  plugged in. A current change without a car or release waits for no
  state-change interval.
- **Waveshare LAN adapters:** guided detection and setup with optional TCP
  login, verified settings, rollback on failure and a private adapter password.
- **Debug log tab:** live decoded Modbus reads, writes and heartbeats, in
  memory only, at most 200 entries and ten minutes. The connection page works
  on Supervisor 2026.10.4 and newer.
- **Steadier connection:** recent values survive a single failed block read
  for up to 30 seconds; retried and failed transactions are counted separately
  and lost replies are no longer logged as errors.
- More robust target storage, reconnects, phase changes and failed
  measurements; planned charging commands are cancelled when the car
  disconnects, even while HA is offline. API 2 is unchanged.

## 0.6.1

- Expire queued timed charging commands at their deadline even while Home
  Assistant is offline. Preserve the last applied charging state and heartbeat;
  an expired request cannot start charging later.
- Add the API 2 commands needed for timed-plan current changes and cancellation.
  Integration 0.6.1 requires this service version or newer; update the app first.
- Validate quarter-hour boundaries in the shared Module 3 tariff model.
- Keep existing app settings and data. Stable 0.6.1 is available through **#apps**
  and also updates existing **#apps-beta** installations.

## 0.6.0b1

Beta release; stable remains **0.5.1**.

- Add a guided USB/LAN connection page with a real adapter dropdown. An absent
  old USB adapter no longer blocks LAN setup. Save, then restart to apply changes.
- Keep energy targets running independently of HA, with recovery after temporary
  meter outages. Support optional vehicle percentage targets supplied by HA;
  setting either target never starts charging.
- Let HA cancel pending commands and show connection quality and command results.
  Supply the measurements needed for optional charging-loss and cost estimates.
- Make charging-state waits configurable and confirm the vehicle has paused
  before switching phases. Improve heartbeat recovery and reconnect handling
  while retaining deliberate pauses and the latest current setting.
- Include AppArmor protection and start unconfigured installations in setup mode,
  ready for connection settings without wallbox traffic.

Keep the app's existing data and update it before the integration. An app restart
briefly interrupts the heartbeat. The connection page requires an administrator
and stable **Supervisor 2026.11.0+**; the native Configuration tab remains available.
This beta app is offered only in **#apps-beta**, where existing beta installations
can update in place. **#apps** remains on stable **0.5.1**.

## 0.5.2b2

- Persist executed queued stop intent before refreshing wallbox status, so a
  failed or cancelled read cannot leave stale intent for the next service start.
- Add `state_change_interval_seconds`, default 300 and configurable from 0 to
  3600 seconds. Queue early pause/resume, phase, release and lock changes;
  newer requests replace old pending work, including a stop replacing a start.
- Report the pending action and fixed due time to HA. A running service keeps
  the queue through HA restarts; restarting the service cancels pending work.
  Heartbeat and recovery that preserves the existing charging intent continue
  without waiting for this interval.
- Wait for live pause confirmation before sending a phase change; a failed
  confirmation or timeout keeps the phase command unsent and retains the pause.
  Add `phase_switch_grace_seconds` (default 5, range 0–30) after confirmation,
  followed by another live state check before switching.

- Skip the long transition wait and vehicle grace time only when fresh EVSE
  and CP status confirm no vehicle is connected. Detect unplugging during
  pending waits; retain five-second write floors and heartbeat.

## 0.5.2b1

- Check the physical serial after reconnects and before control writes, including
  recovery. A replaced or unidentifiable wallbox makes the service unavailable;
  saved intent stays intact until the original wallbox can be verified again.
- Tolerate malformed optional firmware, article and serial text so other valid
  readings remain usable; existing serial-number identity checks still apply.
- Keep the latest requested current after a lost write reply or cancellation;
  an older queued slider value must not return later or after a service restart.
- Remove duplicate connection choices: only **USB / RS-485**, **LAN: Modbus RTU
  (TCP)** and **LAN: Modbus TCP** are shown. If an old technical name is saved,
  select its matching readable choice once; 0.5.1 supports doing this before
  the update. Existing readable selections and other settings stay unchanged.
- Add a custom AppArmor profile that Supervisor loads with protection mode on.
  App options stay read-only; the service can maintain its own token and charging
  state and communicate over USB/LAN. Native AMD64/ARM64 tests exercise all three
  transports under enforcement, including restart and rejected unrelated access.
- Document permission-denial troubleshooting and why an installed app's rating
  can differ from the app-store rating before installation.

## 0.5.1

- Always show **Adapter host / IP** in the app configuration. Enter it for LAN;
  leave it empty for USB. Choosing a protocol does not hide or reveal fields.
- Offer readable connection choices: **USB / RS-485**, **LAN: Modbus RTU (TCP)**
  and **LAN: Modbus TCP**. Existing `serial`, `rtu_over_tcp` and `modbus_tcp`
  settings remain valid; updating does not change the selected connection.
- Version the app independently from the integration and report the service
  version in API snapshots. Future integration-only updates can reuse a
  compatible app without interrupting its heartbeat. The integration still
  accepts the published 0.5.0 API 2 service.
- Keep existing app data and the HA entry when updating. If both components need
  an update, update the app first; its restart briefly interrupts the heartbeat.

## 0.5.0

- **Update this app or standalone service first**, then update the integration to
  **0.5.0** and restart Home Assistant Core. Keep the existing app data and HA
  entry. The old beta integration may temporarily show unavailable controls;
  after the app update, the running service retains its heartbeat and charging
  intent with writes enabled. The app update itself briefly interrupts heartbeat.
- Use API 2 with `/v2/` endpoints; beta API 1 clients are no longer accepted.
  Charging commands must match the service's wallbox identity and are refused
  when its data is unavailable or stale, including after waiting in the command
  queue. The integration reports incompatible versions separately from data errors.
- Connect to a LAN-to-RS485 adapter using transparent RTU-over-TCP or a
  translating Modbus TCP gateway. Choose the connection type, adapter host,
  TCP port and wallbox address in the app settings; USB is still supported.
- Make the serial-device setting optional for LAN installations. The gateway's
  TCP port is separate from the app's HTTP API port; HA app discovery is unchanged.
- Keep heartbeat and charging control in the independent service for either
  connection type, including through Home Assistant Core restarts.
- Stable release with automatic HA OS discovery and five UI languages. Existing
  beta installations receive 0.5.0 through their usual app update.
- Improve connection recovery, configuration validation and pause-state handling.

## 0.5.0b5

- Add French, Dutch and Italian app settings alongside English and German.
- Simplify installation and everyday guidance, with the optional service as
  the preferred connection and separate technical reference pages.
- Pair with integration 0.5.0b5: the app's **Read-only** setting is now the sole
  write-permission switch for service connections. HA controls stay registered
  and become available after fresh writable status; changing permission sends
  no HA charging commands. Both current caps still constrain limited-current
  commands; deliberately selected 0 A remains unlimited.
- Update the integration first and restart Home Assistant Core. The running
  beta-4 app already provides the required status; keep the existing entry.
  The app update is offered separately and briefly interrupts the heartbeat.
- Minimum/latest HA validation passed with coverage above 99%, including permission
  changes through real HA and HTTP. Hardware verification of this fix is pending.

## 0.5.0b4

- Treat unusable optional maximum-EVSE-current readings as an unknown capability
  while retaining the raw measurement and enforcing configured command limits.
- Pair with integration 0.5.0b4 to fix setup rejected with
  `invalid service snapshot (identity.max_evse_current)`. The updated integration
  also accepts these readings from an already-running beta-3 app.

## 0.5.0b3

- Supervise the heartbeat worker; unexpected exits stop the service and release
  the adapter so the enabled Supervisor watchdog can restart it.
- Include bounded service events and failed-write timing in downloaded diagnostics,
  without packet contents, credentials or additional Recorder writes.
- Release unloaded serial clients without waiting for cyclic garbage collection.
- Pair with integration 0.5.0b3 for automatic app lookup, current credentials on
  setup retry and clearer connection errors. Update both components.

## 0.5.0b2

- Fix startup with the baudrate strings saved by Supervisor selection fields.
- Discover the app in Home Assistant automatically, including URL and token.
- Remove the manual app-token option; the app exclusively manages its private token.
- Log service, API, serial and heartbeat lifecycle and name invalid options.
- Close serial ownership when a background worker exits unexpectedly.

## 0.5.0b1

- First beta of the independent Modbus service for amd64 and aarch64.
- Keeps the heartbeat and last charging state through Home Assistant Core restarts.
- Preserves intentional pause, charging release and remembered resume current.
- Authenticated API, bounded requests and change-only persistent control intent.
- Resume applies each HA client's current cap to the latest service setpoint
  under the current-write lock.
- Published container images are tested before the app catalog is updated.
- App installations use the verified image digest, so later tag changes cannot
  substitute a different container.

Physical wallbox and Supervisor acceptance testing is pending.
