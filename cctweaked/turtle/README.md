# Turtle quarry and wireless dashboard

`chunk_dig.lua` digs a square, measured in chunks, from the layer below the turtle down to bedrock. By default one stationary inventory behind the starting position receives mined cargo and supplies fuel. When cargo needs unloading or fuel runs low, the turtle goes home along a route through blocks it has already cleared. After servicing, it returns to the exact cell and heading it left and carries on.

`turtle_wireless_dash.lua` shows every quarry turtle broadcasting on `turtle_quarry_v1`. You don't configure a turtle ID.

For multiple turtles working from one dynamic patch queue, see [Opt-in swarm setup](#opt-in-swarm-setup). Swarm is a separate program and does not replace a saved standalone job.

The turtle saves an active job to its own filesystem. It stops when its chunk unloads and can continue the same job when the chunk loads and the computer boots. A chunk loader is not required. An interrupted action whose outcome cannot be established safely pauses for verification instead of risking a wrong move.

## Base placement and configuration

Home is the turtle's original cell and facing when you start the program. The quarry extends forward and to the right of home. Digging starts one block below home, so the home level (and anything beside the turtle) is never dug.

Two settings at the top of `chunk_dig.lua` say where the base inventories are, relative to the turtle's starting facing:

```lua
local OUTPUT_SIDE = "back"
local FUEL_SIDE   = "back"
```

### Shared storage, direct service

Put one storage block immediately behind the turtle at home, for example a Sophisticated Storage barrel with a Compacting Upgrade, and stock it with fuel. Coal blocks are best (800 each), but any item the turtle can burn works. Cargo goes in with `turtle.drop()` and fuel comes out with `turtle.suck()` (`dropUp`/`suckUp` if the storage is above home). No wired modem, keepalive computer, `getNameLocal`, `getNamesRemote`, or `pushItems` is needed, and nothing has to be above home. A wireless or Ender modem upgrade is still used for dashboard telemetry, and GPS stays optional ([turtle API](https://tweaked.cc/module/turtle.html)).

CC:Tweaked must report the generic `inventory` type on the turtle-facing side, and that side must accept cargo and allow extraction. Before every drop or suck the turtle checks that side, so missing storage never drops items into the world or picks up loose items.

With the turtle at home in its original facing, this optional Lua REPL line checks the storage and lists what it exposes ([peripheral API](https://tweaked.cc/mc-1.21.x/module/peripheral.html)):

```lua
print(peripheral.hasType("back","inventory")); for s,d in pairs(peripheral.call("back","list") or {}) do print(s,d.name,d.count) end
```

For a saved job, prefer `chunk_dig status` at home. It maps the configured side using the saved heading and reports the peripheral types and generic `inventory` capability without turning. At heading `3`, home `back` is current `left`; an empty reading from current front or back does not say anything about that storage. The turtle API can inspect blocks straight ahead or vertically, not to the left or right, so `status` reports when the block itself was not inspected. If a turn is pending, the command shows the journal instead of probing the base sides.

On `resume`, shared base service turns in place with the journaled turn logic to face horizontal storage before checking it or dropping cargo. For `back/back` that means heading `2`. If it still reports `waiting_output`, the message includes the checked physical side, block ID or inspection result, and reported peripheral capabilities. Seeing the expected block with `inventory=false` means the orientation check worked, but the inventory capability is not exposed on that face. Storage on top needs no turn.

#### How fuel intake works

`turtle.suck` cannot choose a source slot or ask for fuel. The storage decides which stack comes out. So each fuel intake is one bounded attempt:

1. The turtle records its inventory, then makes up to `INTAKE_PULLS` (4) pulls of up to 64 items, each into an empty slot. It counts what actually arrived.
2. Every received item is inspected. Anything `turtle.refuel(0)` accepts is burned: coal blocks, coal, charcoal, lava buckets (the empty bucket goes back), blaze rods, wood, and modded fuels. Items listed in `FUEL_EXCLUDE` at the top of the script are never burned, for example `local FUEL_EXCLUDE = {["minecraft:oak_log"]=true}`. The list is empty by default, so with a mixed barrel any burnable cargo in it, including mined coal or wood, can be used as fuel.
   Fuel is burned one item at a time, only while the item's fuel value fits in the tank or the turtle still needs it for the trip. Values for coal, charcoal, coal blocks, lava buckets and blaze rods are known. Other fuels are learned from their first burn, and a fuel with an unknown value is only burned while the tank has at least 800 room or the trip needs it.
3. Rejected items and any unburned surplus fuel stay in the turtle until the pulls end, so the same stack is not drawn again. Then they are dropped back. Anything the storage refuses stays in the turtle as cargo and is named in the status detail. Nothing is discarded.
4. If no fuel arrived, the turtle reports `waiting_fuel` with what it pulled, and waits `INTAKE_RETRY_SECONDS` (60) before trying again, sooner if the storage listing changes. It stays responsive and keeps sending telemetry. It never runs a tight suck-and-return loop.

The pull count is checkpointed before each pull. After a reboot mid-intake, the turtle inspects its live inventory against the recorded snapshot. It burns received fuel, returns the rest, and never unloads unprocessed fuel as cargo or pulls past the bound. Slot 1 is reselected after every temporary selection.

#### Limitation: extraction order

In a mixed inventory, fuel the GUI shows can be unreachable. If more than `INTAKE_PULLS` stacks of non-fuel come out first, the turtle never reaches the fuel. Listing the inventory does not help, because `suck` cannot select a listed item. A compacting or sorting barrel may also expose stacks in an order that differs from the GUI. When this happens, `waiting_fuel` says that no burnable fuel was reached by direct suck and lists what was pulled. Reliable options:

- keep fuel in the first extracted slot and mined cargo after them
- use a fuel-only inventory on a different side (separate mode, below)
- hand fuel to the stopped turtle and resume

If the turtle is full of cargo and the storage refuses it, the turtle tries one intake to burn fuel and free space. Then it waits with `waiting_output` and keeps the cargo. With no empty turtle slot for the intake, it reports that too. Disable any voiding behavior on the storage, and do not let other automation rearrange it while the turtle is servicing.

### Other placements and separate inventories

Allowed sides are `front`, `back`, `left`, `right` and `top`; `bottom` is reserved for the quarry shaft. Shared storage can sit on any of these sides, including `top` (served with `dropUp`/`suckUp`). Different sides still use the legacy separate-inventory mode; its fuel inventory should contain only coal blocks. Changing the constants affects new jobs only.

The quarry does not dig at the home level except to clear a gravity block that falls into the home cell itself. Storage blocks are never dug or replaced.

Other settings:

| Setting | Default | Meaning |
| --- | --- | --- |
| `SAFETY_MARGIN` | 32 | Fuel kept beyond the exact cost of the route home |
| `MIN_PROGRESS` | 64 | Minimum mining moves a fuel trip must allow before it leaves home |
| `RETRY_SECONDS` | 5 | Delay between retries while waiting for output space, fuel, or a blocked route |

## Download and run

On a mining turtle with a pickaxe and, optionally, a wireless or Ender modem upgrade, download to the root of its filesystem. If `chunk_dig` is already installed, stop it first and follow the matching steps under [Upgrading an existing quarry](#upgrading-an-existing-quarry).

```text
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/chunk_dig.lua /chunk_dig
chunk_dig 1 "Mining Quarry 01"
```

Use the default sides for shared storage behind home. Start only while the turtle is at its base, facing the intended quarry. The first argument is the side length in chunks: `1` = 16×16, `2` = 32×32, `3` = 48×48 blocks. The optional second argument sets the job name; without it the turtle label is used. The plain numeric command refuses to replace existing state, even if the job is complete. See [Archive or start a different job](#archive-or-start-a-different-job) for the explicit replacement command. Align the turtle to chunk boundaries yourself if needed, and note the home block's world coordinates and compass facing so you can verify a pending turn later even without GPS.

Optional GPS-anchored start, if the turtle is actually facing east:

```text
chunk_dig 1 "Mining Quarry 01" east
```

Use `north`, `east`, `south` or `west` to match the turtle's starting facing. Verify this yourself in Minecraft; the argument does not turn the turtle. This requires an initial GPS fix and saves the original world XYZ and cardinal direction. It makes interrupted moves recoverable even with unlimited fuel and provides world coordinates in manual recovery instructions. The [CC:Tweaked GPS setup guide](https://tweaked.cc/guide/gps_setup.html) explains the modem and host setup. GPS hosts need to be reachable and loaded when used; they are optional and are not chunk loaders for the quarry.

On the dashboard computer, with a wireless or Ender modem and optionally a monitor:

```text
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/turtle_wireless_dash.lua turtle_wireless_dash
turtle_wireless_dash "turtle_wireless_dash"
```

The optional argument sets the dashboard hostname. Left/right arrows, the mouse wheel, or a monitor touch change pages. Only rows that changed are redrawn.

A `/startup.lua` for the dashboard computer only:

```lua
shell.execute("/turtle_wireless_dash", "turtle_wireless_dash")
```

## Start lower with --find-floor (optional)

Use `--find-floor` when the turtle starts above an open pit, a cave, or a platform, and you want it to skip the air below home instead of starting the quarry one block below. It only works with new jobs and is off unless you add it:

```text
chunk_dig 3 --find-floor
chunk_dig 3 "Mining Quarry 03" --find-floor
chunk_dig 3 "Mining Quarry 03" east --find-floor
chunk_dig new 3 "Mining Quarry 03" east --find-floor
```

The flag can go anywhere after the program name. The positional arguments are the same as without it. The other modes reject it (`resume`, `auto`, `status`, `archive`, `resolve`, `migrate-shared`), as do a repeated flag and any other `--` option. All argument, GPS, saved-job, and (for `new`) fuel-limit checks run before any state is read, archived, or created.

**Warning: only the starting column is checked.** The turtle drops down the column directly below home and starts the full quarry at the first diggable block it finds. It cannot prove the rest of the footprint is empty. Any blocks elsewhere in the footprint above that level are skipped and never mined. Before anything is archived or saved, the turtle prints this warning and asks you to type `yes`. Any other answer stops with `--find-floor not confirmed; no job was created or archived`.

What happens after you confirm:

1. Home position, facing, size, name, GPS anchor (if given), and storage sides are saved as usual, plus `findFloor` with the search limit. Home stays the original home for the whole job.
2. The usual initial base checks, unload, and refuel run at home.
3. The turtle reports `finding_start_depth` and moves down one block at a time. It moves only when the block below inspects as confirmed air (`No block to inspect`). Each step is a normal journaled move with a checkpoint, and the 60-second turtle guard and fuel reserve apply.
4. At the first diggable block below, it digs that block and starts the normal full-footprint layer at that level. It does not descend an extra layer. `chunk_dig status` shows `mining started at layer N`, and telemetry reports `firstLayer`.
5. The recorded descent column becomes the first layer's route home. Every return, unload, refuel, resume, and recovery during the search or later uses it. A trip during the search climbs the column, services at the original home, and returns to the exact saved search cell.

It reports `find_floor_paused` and holds in place, retrying every `RETRY_SECONDS`, when the block below is:

- a liquid or liquid-like block (water, lava, fluids, or blocks with a `level` or `waterlogged` state)
- protected (bedrock, Allthemodium-family ores, chests, barrels, shulkers, drawers)
- an inspection error or an unexpected inspection result

None of these is treated as the floor. Remove the cause, or stop and archive the job. Another turtle below gets the usual `waiting_turtle` pause. A failed downward move reports `blocked` and is retried; it is never treated as terrain or completion. Before each step the turtle needs enough fuel for that step, the climb home, and `SAFETY_MARGIN`. Otherwise it makes a normal `returning_to_refuel` trip.

**Depth limit.** `MAX_FIND_DEPTH = 384` blocks below home (the full overworld height from y=320 to y=-64). The value is saved with the job when it starts, so editing the constant later does not change saved jobs. If the turtle is still in air at the limit, it climbs the recorded column home, faces its original heading, and stops with `error: find-floor reached its 384-block search limit ...`. Nothing is mined. Resuming repeats the same message without moving. Run `chunk_dig archive` to discard the job.

**Recovery.** Search progress is part of the normal checkpoint. After a reboot, `chunk_dig resume` (or `auto` from startup) continues the same search from the saved cell. It resolves any journaled move first, as usual, without changing home or repeating an uncommitted move. Do not add `--find-floor` again; the saved option is used, and resume rejects the flag. If recovery reports `recovery_required`, follow [Recover manually](#recover-manually). The pending move is in the starting column (relative x=0, z=0).

## Enable automatic resume on the turtle

If there is no existing `/startup.lua` or conflicting startup setup, download the provided turtle startup script:

```text
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/startup.lua /startup.lua
```

If you already have startup logic, **keep it**. Back it up, then add this one line after the other setup. The quarry runs in the foreground while active, so put the line last if the rest of startup needs to finish. Do not replace unrelated logic or put the new-job command in startup.

```lua
shell.execute("/chunk_dig", "auto")
```

`auto` runs only a compatible active job. With no job or a completed job it returns immediately. With corrupt state or unresolved motion it reports `recovery_required` and returns without mining or starting another job. The boot hook can run only when the computer boots; if your server reloads the turtle without booting its computer, turn it on or use `chunk_dig resume`. Don't run another turtle-control program concurrently.

## Slot behaviour

- Slot 1 stays selected while mining and idle. Inventory work temporarily selects other slots for unloading, compacting partial stacks, and burning carried fuel. Slot 1 is selected again afterwards, including after errors.
- All 16 slots hold cargo. No slot is reserved, and no portable chest is used.
- Before every dig the turtle makes sure it has an empty slot. If none is free, it first merges partial stacks of the same item. If every slot is still occupied, it goes home with the status detail `no empty cargo slot`.
- Shared-inventory fuel intake uses empty slots as a temporary buffer (a full turtle can free one by burning a carried coal-block stack). The slots are not reserved. Received fuel is burned with `turtle.refuel(1)` one item at a time, and everything else goes back before unloading resumes. See [How fuel intake works](#how-fuel-intake-works).
- Fuel already in the inventory (for example mined coal) can be burned, except items in `FUEL_EXCLUDE`, before making a trip just for fuel. The turtle selects that slot, burns one item at a time only until the fuel need is met, and reselects slot 1. Any remaining coal is not hoarded and is unloaded with the rest of the cargo.
- Anything you put in the turtle before starting is unloaded into the output barrel at startup. The exception is fuel burned to reach the starting fuel requirement.

## Fuel budgeting

There is no fixed low-fuel threshold. The turtle records a route home through cleared cells and keeps a fuel budget against it.

- **Home reserve.** Before every mining move the turtle requires fuel ≥ route-home cost + 2 + `SAFETY_MARGIN`. The route-home cost is an upper bound on the real route, so it includes vertical moves and detours around undiggable blocks. If fuel would fall below that, the turtle burns carried fuel first. If that isn't enough, it goes home to refuel. The dashboard shows this value as `reserve`.
- **Leaving home.** A refuel trip leaves only with fuel ≥ 2 × (route to the work position) + 2 × `MIN_PROGRESS` + `SAFETY_MARGIN`. That covers reaching the work position, doing useful work, and returning home. The first departure uses the same rule with a route length of 0.
- **Refuelling.** Coal blocks are burned one at a time until the requirement is met. The tank is then topped up as far as it will go without wasting fuel above the limit. Coal blocks are not stored in the inventory as spare fuel.
- **Fuel limit.** If the required round trip is larger than the turtle's fuel limit, the turtle stays home and stops with an error such as `round trip needs X fuel but the fuel limit is Y`.
- **Unlimited fuel.** On servers with fuel disabled, `unlimited` is handled: no fuel trips are made and the reserve shows 0.
- **No nested trips.** Travel home and back never triggers another unload or refuel trip, because the budget already covers it.

## Return, unload, refuel, resume

1. The turtle saves its exact cell, heading, and progress through the sweep.
2. It travels home along recorded cleared cells: inside the current layer to where it entered, then back up through each layer's recorded route. These routes include any up or down steps from detours, so the turtle never assumes a straight path is open. If gravel or sand has fallen into a cleared quarry cell, it is dug again. Another turtle gets a dedicated `waiting_turtle` pause; other route obstructions report `blocked`.
3. At home it burns carried coal blocks first as needed for the next departure, then other carried fuel if needed. It unloads all 16 slots, including surplus fuel, into the barrel. If the barrel cannot accept cargo, the turtle makes one bounded intake to burn coal blocks and free space, then retries unloading. It finishes refuelling after unloading. On the final trip, it burns shared fuel only if needed to make unloading space and it can do so without overflowing.
4. It returns along the same route in reverse and turns back to the saved heading. It checks that its position matches the saved one, then continues the same sweep. No cell is skipped or repeated, and it doesn't descend an extra layer.

## Waiting and error states

The turtle keeps broadcasting telemetry while waiting.

| Status | Meaning | What happens |
| --- | --- | --- |
| `waiting_output` | Adjacent storage is unverified, full, or rejecting cargo. The detail also says why fuel could not free space. | Stays home with remaining cargo. Make room or fix insertion access; the turtle retries every `RETRY_SECONDS`. |
| `waiting_fuel` | Not enough fuel for departure, and the bounded direct intake did not reach any burnable fuel. The detail lists what was pulled and why, including the extraction-order limitation. | Stays home and retries after `INTAKE_RETRY_SECONDS` or when the storage contents change. Put fuel first in extraction order, use a fuel-only inventory, or supply fuel directly to the turtle. |
| `blocked` | A cleared route cell is occupied by something it may not dig, or a mob or entity won't move. | Retries every `RETRY_SECONDS`. |
| `waiting_turtle` | Another turtle occupies the pending action's front, up, or down target. The dashboard shows the blocked direction and target. | Waits 60 seconds without moving, turning, digging, attacking, or advancing the checkpoint. It rechecks the same target and repeats if occupied. After reboot it rechecks before retrying the saved action. |
| `error` | Separate-mode base inventories missing at start, round trip too large for the fuel limit, or another execution error. | Does not continue mining. Fix the reported issue before resuming. |
| `stopped` | Terminated with Ctrl+T outside an uncertain motion. | Stops in place and retains the job. |
| `recovering` / `resumed` | Loading and checking the saved job / verification passed. | Re-enters the exact saved work or service step. |
| `recovery_required` | The saved state or physical pose cannot be trusted automatically. | No further quarry actions; read the turtle terminal before doing anything. |

Every move, dig, drop, suck, and refuel result is checked. Coordinates change only after a successful move. Items are never thrown into the world. A failed action is never reported as success.

With `--find-floor`: `finding_start_depth` (searching down the starting column) and `find_floor_paused` (liquid, protected block, or uncertain inspection below; holds in place and retries). See [Start lower with --find-floor](#start-lower-with---find-floor-optional).

Other statuses: `starting`, `mining`, `returning_to_unload`, `returning_to_refuel`, `unloading`, `refueling`, `resuming`, `returning_home`, `complete`.

## Mining and obstacles

- Each layer is swept in a serpentine pattern. When the turtle meets a block it may not dig, it routes around it within the layer.
- If undiggable blocks wall off part of a layer, it reaches that part by crossing the cleared layer above and digging down into it. This includes the uneven bedrock pockets near the bottom.
- Cells walled off on every side and from above are dug upward from the cleared cell below.
- Cells it cannot reach any way are skipped and counted in the log. The descent to the next layer is chosen from the cleared cell nearest home that has a diggable block below it.
- The job is complete when no cell in the current layer has anything diggable below it.
- `minecraft:bedrock` and all Allthemodium-family ores (`allthemodium:*ore*`) are never dug. Turtles cannot harvest those ores, so the quarry leaves them for you to mine by hand.
- The quarry recognizes `computercraft:turtle_normal`, `computercraft:turtle_advanced`, and blocks with the `computercraft:turtle` tag ([CC:Tweaked Minecraft 1.21 block-tag data](https://raw.githubusercontent.com/cc-tweaked/CC-Tweaked/mc-1.21.x/projects/common/src/generated/resources/data/computercraft/tags/block/turtle.json)). It inspects immediately before every dig, but inspection and digging are separate [turtle API calls](https://tweaked.cc/mc-1.21.x/module/turtle.html), not an atomic compare-and-break. Avoid routing multiple working turtles through the same cell.
- On completion the turtle returns home and unloads the final cargo. It waits as `waiting_output` if the barrel is full. It then turns to its original heading, selects slot 1, and reports `complete`. It keeps broadcasting until you press Ctrl+T.
- The program does not remove liquids or block off lava.

## Dashboard

One block per turtle shows:

- name and computer ID, with the state in colour (shown as `OFFLINE` after 15 s without a packet)
- current fuel / fuel limit, the required home reserve, and the last fuel item burned
- job size, current layer and cells cleared in that layer, blocked cells, total cells and service trips
- cargo use across all 16 slots
- position relative to home (forward / up / right) and heading
- a status detail

GPS fixes are taken about every 15 seconds when a GPS network exists. If the turtle has moved since the last fix, or the fix is older than 30 s, it is shown as `STALE` rather than as the current position.

The protocol is still `turtle_quarry_v1`, version 1. The dash recognizes the three recovery states and shows **Position / heading not verified** until recovery establishes the pose. An older dash can still receive packets. Update both scripts for the new status display.

## Chunk loading

No force-loading is needed. Unloading pauses work, and startup tries to resume it when the turtle's chunk loads and the computer boots. The job does not run while its chunk is unloaded. If the turtle reaches an unloaded neighboring chunk, the movement is rejected by [CC:Tweaked's movement command](https://raw.githubusercontent.com/cc-tweaked/CC-Tweaked/mc-1.21.x/projects/common/src/main/java/dan200/computercraft/shared/turtle/core/TurtleMoveCommand.java). It waits and retries the same move, so a return to base can also wait until the chunks along the route load naturally.

## Recover manually

```text
chunk_dig status
chunk_dig resume
```

`status` prints the saved pose, phase, generation, and both candidate poses for any pending move or turn. `resume` never falls back to starting a new job. If anchored GPS is temporarily unavailable, restore it and retry `resume`.

If instructed to resolve a pending action, wait until the turtle is stationary. Check its **actual** position and facing in Minecraft without moving or turning it. With a GPS-anchored job the terminal prints both candidate world coordinates and compass directions; otherwise use the original home and forward/right directions to interpret the relative offsets. Heading `0` is original forward, `1` right, `2` back and `3` left.

```text
chunk_dig resolve 123 after
```

Use the displayed generation in place of `123`. Use `before` only if the turtle is in the before pose; use `after` only if it is in the after pose. This resumes immediately on acceptance; it does not move the turtle to the named pose. Do not guess or use this command if it matches neither candidate. If the state itself is corrupt or incompatible, preserve `/.chunk_dig` for diagnosis instead of deleting individual files or copying the older checkpoint over the newer one.

## What recovery does and does not prove

- **Checkpoints:** Two versioned, checksummed checkpoint files alternate under `/.chunk_dig`, with the previous committed copy retained. Writes are staged and read back before publication. An unfinished `.tmp` is not a checkpoint. A corrupt committed file stops recovery rather than rolling back blindly to a pose that might be stale.
- **Action journal:** Before every move or turn the script publishes the original pose, candidate next pose, fuel observation and checkpoint generation. It keeps that intent until the result is committed. The motion and the execution step that receives its result are recovered together, including a move into the next layer.
- **Moves:** An anchored job compares a fresh GPS fix with the two candidate positions. Without an anchor, an ordinary interruption with fuel enabled uses exactly one unit of fuel consumed versus no change. The [CC:Tweaked maintainer explains why ordinary chunk unload cannot split teleport and fuel deduction](https://github.com/cc-tweaked/CC-Tweaked/issues/1364); the [movement implementation](https://raw.githubusercontent.com/cc-tweaked/CC-Tweaked/mc-1.21.x/projects/common/src/main/java/dan200/computercraft/shared/turtle/core/TurtleMoveCommand.java) deducts one unit only after teleport succeeds. This inference assumes stock movement, no external fuel changes, and no independent world rollback. Unlimited fuel without GPS or an unexpected delta requires verification.
- **Turns:** GPS locates the turtle but does not report its facing. Stock turtle turns cost no fuel ([turtle API](https://tweaked.cc/module/turtle.html)). If power is lost after a turn is journaled but before its result is committed, the turtle stops for manual verification, even with GPS. It does not make a test move or assume a turn happened. An already-committed turn does not need this step.
- **Inventory:** On reboot the live inventory and the saved intake snapshot determine what is left to unload, burn, or return. Fuel received just before shutdown is burned on reboot before another pull or unload; a partial unload continues from the slots that still contain cargo. Slot 1 is selected first on startup and restored after temporary selections.
- **Limits:** The turtle filesystem and Minecraft world are not one transaction (see the [CC:Tweaked persistence discussion](https://github.com/cc-tweaked/CC-Tweaked/issues/535)). Don't manually relocate or turn the turtle, change its fuel buffer while a motion is unresolved, or restore its files separately from the world. An arbitrary server crash, world rollback, copied files, or changed terrain can invalidate a checkpoint. Leave room on the turtle filesystem for two checkpoints plus a staged write; larger footprints and long detours use more space.

## Archive or start a different job

Before running `archive` or `new`, stop the quarry with Ctrl+T and wait for movement to settle. To archive without restarting, run:

```text
chunk_dig archive
chunk_dig status
```

`archive` moves the entire `/.chunk_dig` directory, including both checkpoints, the motion journal, and any other contents. It works with incomplete, corrupt, and completed jobs without opening the checkpoints. The first destination is `/.chunk_dig-archive-01`; later archives use one more than the highest existing numbered suffix, so `-01` and `-03` yield `-04`. It does not change the installed program or startup, and `auto` does not resume archived jobs. `status` should report no saved job after a successful archive.

To archive and immediately start a **32×32** quarry, put the stopped turtle at the intended home and face it toward the new quarry before running this command. Confirm the output and fuel setup relative to that facing; do not run it from a mid-quarry position unless you deliberately intend that cell to become home.

```text
chunk_dig new 2 "Mining Quarry 02"
```

`new` accepts the same size, optional name, optional GPS-facing argument, and optional `--find-floor` as a numeric start. With `--find-floor`, the confirmation prompt comes after these checks but before archiving, so declining leaves the old job untouched. It checks the arguments, required GPS fix if requested, and initial fuel capacity before archiving. It then starts from the current position and facing using the installed script's configuration, not the archived settings. If there is no saved job, it starts without making an archive. If archiving fails, it does not start; if startup fails after the archive succeeds, the printed archive path remains available and the old job is not restored or resumed automatically.

Keep the archive intact; do not restore individual checkpoint files. An archive preserves files, not the turtle's position, facing, fuel, or world state. Starting another job can invalidate the old job's recovery assumptions.

## Upgrading an existing quarry

### Persistent job using output behind home and fuel above

Installing the new script does not change an active job's saved `output=back, fuel=top`. Leave the old inventories in place until the turtle returns itself to original home. Do not pick it up or drive it home manually. To hold it at base, you can let it reach `waiting_output` with the output barrel full or `waiting_fuel` with the legacy fuel inventory depleted, then stop it with Ctrl+T. If it is waiting on the legacy setup, stop it before removing the top fuel inventory.

Back up the old program, download the replacement, and inspect its saved pose. Do not edit or remove `/.chunk_dig`. Preserve existing startup logic.

```text
move /chunk_dig /chunk_dig_legacy
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/chunk_dig.lua /chunk_dig
chunk_dig status
```

With the stopped turtle at original home, no pending motion, and coal blocks in the storage behind home (no modem needed), run:

```text
chunk_dig migrate-shared
chunk_dig status
chunk_dig resume
```

The migration checks the adjacent output capability and writes a new checkpoint without moving the turtle, changing its heading, or starting over. It accepts only an active saved `back/top` job at home and requires GPS verification if the job has a GPS anchor. If interrupted, check `status`: `fuel=top` means the change was not committed; `fuel=back` means it was and you can resume. If a pending action prevents migration, use the manual recovery procedure and let the job stop safely at base again. An already shared `back/back` job from the wired-dock version only needs the updated script and `chunk_dig resume`. Its home and progress are unchanged, and its saved dock name is kept as metadata but no longer used. A coal block it was holding in a fuel buffer slot is burned first. You can remove the wired modems and keepalive computer while it is stopped at home.

### Pre-persistence job (no checkpoint)

A pre-persistence quarry has no checkpoint, and this version cannot infer its original home or exact next action. Let it finish on the old script if you can. Otherwise stop it, recover the turtle and cargo manually, and put the turtle back at the original base cell and facing before upgrading. Check the storage-side settings in the new version.

If a legacy `/chunk_dig` already exists, after stopping the old job you can save it as `move /chunk_dig /chunk_dig_legacy` before using the download command. Then either start an explicitly new job from the original base (it will rescan the footprint, including existing air), or use a different known base. Enable auto-resume for the new version only. Don't use `resume` or `resolve` as a migration step.

## Opt-in swarm setup

Run as many mining turtles as you like in one quarry. There are no config or JSON files: you build the bay, start the coordinator, and tell the first turtle how many chunks to dig. The programs work out the rest. These programs have been exercised against simulated CC APIs, not a live server, so try a disposable one-chunk quarry first. The protocol is for a trusted Rednet network only; Rednet does not authenticate senders ([CC:Tweaked Rednet documentation](https://tweaked.cc/module/rednet.html)).

### What you build

The swarm bay still uses a wired dock, unlike standalone `chunk_dig`, which now serves shared storage directly. Pick the cell where the first turtle will sit (the bay), facing the direction the quarry should extend:

1. Put **one shared barrel** directly behind the bay and stock it with coal blocks. All mined cargo goes into it too.
2. Put a **Wired Modem (Full Block)** directly above the bay and another directly above the barrel. Put a stationary CC peripheral (a plain computer works) above the bay modem as a keepalive. Activate peripheral mode on both modems. The barrel must be the only inventory on that wired network, and the only inventory beside the bay.
3. Give the **dashboard computer** and **every turtle** a wireless or Ender modem. A working GPS constellation is required.

Nothing else is placed or pre-dug. The quarry covers the same footprint as `chunk_dig.lua`: forward and to the right of the bay, starting one block below it. The first row under the bay becomes the swarm's service lane, and the next row becomes parking spots. The turtles dig both rows first.

### Load the scripts

On the dashboard computer, run each line:

```text
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/swarm_coordinator.lua /swarm_coordinator.lua
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/swarm_patch_queue.lua /swarm_patch_queue.lua
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/swarm_common.lua /swarm_common.lua
```

On every turtle:

```text
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/chunk_dig_swarm.lua /chunk_dig_swarm.lua
wget https://raw.githubusercontent.com/tucker19/minecraft_scripts/main/cctweaked/turtle/swarm_common.lua /swarm_common.lua
```

### Kick it off

1. Dashboard computer: `swarm_coordinator` (or `swarm_coordinator --find-floor`, see below). It waits for the first turtle. To keep the dashboard on the same computer, run `bg swarm_coordinator` and then start `turtle_wireless_dash` as usual.
2. First turtle, in the bay facing the quarry: `chunk_dig_swarm new 1`. The number is the chunk width (1 to 9; the quarry is that many chunks on each side, so 9 is a 9x9-chunk quarry). It also sets the turtle limit: one turtle per chunk. The coordinator refuses sizes its disk cannot hold, see Size limits below. An optional second number sets the bottom Y (default `-64`), for example `chunk_dig_swarm new 2 10`.
3. Every later turtle: place it in the bay, in any facing and with no fuel, and run `chunk_dig_swarm`. It finds the barrel by turning in place, unloads and refuels from the barrel, drives the lane to the next free parking spot, and starts mining. Add one turtle at a time. If the bay is busy, or no parking spot has been dug yet, it says so and does nothing: lift it out and try again shortly. Once every chunk has a turtle, it says the quarry is full.

What the first turtle does: it checks GPS, the barrel behind it, and the wired dock. If its fuel is under 100, it takes coal blocks from the barrel. It then digs and moves one block down and one block forward, without turning, so GPS reveals its facing. It reports the bay, facing, and chunk count to the coordinator, which builds the quarry ledger. That second cell becomes its parking spot. The turtle never treats a later position as a new home.

### Start each chunk lower with --find-floor (optional)

This is the swarm version of `chunk_dig --find-floor`. The coordinator owns the setting. You never set it on a turtle. It applies to one quarry and is off unless you add it when you create that quarry:

```text
swarm_coordinator --find-floor
```

Then start the first turtle as usual, for example `chunk_dig_swarm new 2` or `chunk_dig_swarm new 2 10`. `swarm_coordinator run --find-floor` also works. The flag is accepted only with `run` and only before a quarry exists. It is refused with `status`, `init`, `enable-station`, a config path, a repeated flag, or any other `--` option. Plain `swarm_coordinator` with no flag creates a normal quarry, exactly as before.

**Warning: only each chunk's starting column is checked.** Before saving anything, the coordinator prints this warning and asks you to type `yes`. Any other answer stops with `--find-floor not confirmed; nothing was saved`. Confirming saves the setting in `/.chunk_dig_swarm_coordinator_find_floor` until the first turtle defines the quarry. Then it moves into the quarry ledger (`/.chunk_dig_swarm_coordinator`) and that file is deleted. A reboot before then, including the plain `swarm_coordinator` startup tab, keeps the setting without asking again. Running `swarm_coordinator --find-floor` again prints `already confirmed`. Turtles never prompt.

How it works:

- The top layer (the row one below the bay, with the lane and parking spots) is always mined normally.
- Below that, each chunk gets one search. A turtle drops down one column of that chunk: the first top-layer cell of that chunk the coordinator's route reaches. For a one-chunk quarry that is the first parking spot. The turtle moves only through confirmed air (`No block to inspect`) and stops at the first diggable block, without digging it. That block's level becomes the chunk's first normal layer, and the chunk is mined full-width from there down to the bottom Y.
- Everything else in that chunk between the top layer and the floor is recorded as skipped and is never mined, even if it holds blocks. The search does not survey the chunk. Use this only above open pits or caves where that is acceptable.
- The bay, the barrel, parking spots, chunk boundaries, coordinates, and each turtle's home do not change. Service trips during a search climb the recorded column and use the normal lane and bay.
- Search depth: at most 384 blocks below the bay, and never past the bottom Y. The limit is saved with the quarry. If a chunk is still air at the limit, the turtle returns and reports `find_floor_limit`. Nothing below the top layer of that chunk is mined, and status shows `STOPPED: search limit reached`. Other chunks continue.
- Liquids, protected blocks (bedrock, Allthemodium-family ores, storage), inspection errors, and unexpected results pause the search with `find_floor_paused`. The turtle retries in place, and none of these is taken as the floor. Another turtle below gets the usual wait-and-recheck, and the turtle never digs it. A failed move is retried and never counts as progress.
- Each assignment carries the setting, so later turtles inherit it when they join. Workers ignore any local or earlier value. A long column is searched in segments of up to 256 blocks. Each descent is a journaled move, so after a reboot or chunk unload the turtle resumes at the saved cell. A finished segment, or a found floor, is saved by the coordinator and never searched again. A search that is blocked, interrupted, or stopped at the limit is never reported as mined.
- `swarm_coordinator status` prints `Find-floor: on, up to 384 blocks below the bay; only each chunk's starting column is checked` (or `off`) and one line per chunk, for example `chunk 1: mining started at y=-6 (column x=0 z=-1; y=-5..-2 skipped outside it)`. `chunk_dig_swarm status` on a turtle shows its current search.
- Resume with plain `swarm_coordinator` (the startup tab does this) and `chunk_dig_swarm` on turtles. Do not add `--find-floor` to an existing quarry; the coordinator refuses with `only applies when creating a new quarry`. To change the setting, start a new quarry.

**Update every computer first.** A find-floor quarry needs the updated `chunk_dig_swarm.lua` and `swarm_common.lua` on every turtle, and the updated `swarm_coordinator.lua`, `swarm_patch_queue.lua`, and `swarm_common.lua` on the coordinator. A turtle running an older `chunk_dig_swarm` is refused with `This quarry uses find-floor; update chunk_dig_swarm (and swarm_common) on this turtle first` and gets no work. Quarries without find-floor still accept older turtles.

### Reboots and chunk unloads

No chunk loaders are needed. When a turtle's chunk unloads, it simply stops. On first setup, each turtle appends `shell.execute("/chunk_dig_swarm","auto")` to the end of its existing `/startup.lua`, after any lines already there (for example `shell.execute("/chunk_dig", "auto")`), and saves the original as `/startup.lua.before_swarm`. If the turtle uses a `/startup/` folder instead, it adds `/startup/99_chunk_dig_swarm.lua`. `auto` resumes saved swarm work or unfinished setup, and does nothing on a turtle with neither. On an advanced computer, the coordinator puts `if multishell then shell.openTab("/swarm_coordinator") end` at the top of `/startup.lua`, with the same backup, so the dashboard program below it still runs. On a basic computer it prints a reminder to add `swarm_coordinator` to startup yourself.

Recovery is GPS-based. An interrupted setup repeats from GPS: the probe only ever moves down and then forward, and a newcomer re-finds the barrel by turning. A pending move resolves by comparing GPS with both saved positions. An interrupted turn during mining cannot be resolved by GPS, so the turtle stops; follow the checklist below. `chunk_dig_swarm status` shows saved state. Missing heartbeats, reboots, and coordinator restarts never release a reservation. A worker that cannot reach the coordinator after a reboot holds still until it can. Independent world or filesystem rollback is not automatically recoverable.

### If you pick up a turtle

- Picked up from the bay before it left (a newcomer still checking the barrel, or any turtle being serviced): put the same turtle back in the bay, facing the way `chunk_dig_swarm status` shows, and run `chunk_dig_swarm`. It continues where it stopped. If any items dropped when you picked it up, put them in the barrel.
- A newcomer you do not want back: place any other turtle in the bay and run `chunk_dig_swarm`. Two turtles cannot be in the bay at once, so the coordinator cancels the old newcomer's join and frees its parking spot. If the old turtle is placed again later, it prints that its join was cancelled, deletes its own `/.chunk_dig_swarm`, and does not move. Run `chunk_dig_swarm` in the bay to join it again.
- While a newcomer still holds the bay, other turtles wait at parking with `join_pending`. A missed heartbeat alone never frees the bay.
- Picked up after it left the bay (in the lane, the parking row, or the quarry): put it back at the position and heading `chunk_dig_swarm status` shows, and run `chunk_dig_swarm`. Its reserved area is not released; there is still no command to release a turtle that has started moving.

### Checklist: status and resolve

Use this when a turtle stopped with a message about a pending turn or move, or you are not sure what it was doing.

1. Stop the program if it is still running (hold Ctrl+T). Do not move the turtle by hand, and do not delete `/.chunk_dig_swarm`.
2. Run `chunk_dig_swarm status`.
   - `Swarm setup in progress` means setup was interrupted. Leave the turtle where it is and run `chunk_dig_swarm`; setup repeats from GPS.
   - `No swarm job on this turtle` means there is nothing to recover.
   - Otherwise it prints `Swarm <quarry> | assignment <id or none> | saved <x,y,z> heading <n> (<direction>)`. Headings are 0 north, 1 east, 2 south, 3 west.
3. Read the `Pending` lines, if any.
   - `Pending forward|up|down: A -> B` is a move. Nothing to do: on resume GPS decides whether the turtle is at A or B. Go to step 6.
   - `Pending turnLeft|turnRight: P -> P, heading a -> b` is a turn that GPS cannot check. Continue with step 4.
   - `Pending <kind> #<n>` is a coordinator request waiting for a reply. Make sure the coordinator computer is running, then go to step 6.
4. Check which way the turtle actually faces. Press F3 and look at the block in front of the turtle (`Targeted Block` coordinates compared with the turtle's coordinates), or note the direction its front face points. North is -Z, east is +X, south is +Z, west is -X.
5. If it still faces heading `a`, run `chunk_dig_swarm resolve before`. If it faces heading `b`, run `chunk_dig_swarm resolve after`. If it faces neither, do not guess. Turn it back to `a` with the Lua prompt (`turtle.turnLeft()` or `turtle.turnRight()`), check again, then run `resolve before`.
6. Run `chunk_dig_swarm` (or `chunk_dig_swarm resume`). It checks GPS against the saved position before moving, and stops again if they disagree.

`resolve` refuses to run when nothing is pending or when the pending step is a move.

### Running notes

- Each turtle keeps its own parking spot as home and uses the bay one at a time. At the bay it burns carried coal blocks, unloads cargo, and pulls single coal blocks through the wired dock. It visits the bay when it has cargo, when fuel is below 800, or when a reachable patch needs more fuel.
- Work is handed out one chunk at a time. Each assignment is one layer of one chunk (up to 256 blocks), taken from that chunk's highest unfinished layer, so each chunk is mined layer by layer like `chunk_dig`. Two turtles never work in the same chunk at once. A block is only assigned once the block above it is mined or blocked, so gravel and sand never fall into cleared space.
- Parking: one spot per chunk, in the row under the bay, spread so each 16-wide band of chunks has its own spots.

### Size limits

These are limits of this script, not of CC:Tweaked.

- Disk: the coordinator saves the quarry map compactly: an untouched or finished chunk layer is one character, and a partly mined one is stored as runs (for example `c40u216`) or 4 blocks per character, whichever is shorter. It keeps two saved copies plus one being written. Before accepting `new`, it checks a realistic estimate against its free disk space and refuses if it does not fit; a full 9x9 quarry from y=70 down to -64 needs about 715 KB by that estimate, under the default 1 MB. While running, it stops handing out new work (`coordinator_disk`) if free space drops below twice the last save plus 64 KB, and turtles wait at parking. Returning and finishing still work.
- Speed: assignments search only the top layer and the target chunk, so they stay small as the quarry grows. In an offline simulation of a full 9x9 quarry from y=70 to -64 (81 turtles, 2.78 million blocks, about 12,500 assignments), the largest saved ledger was 152 KB (about 460 KB on disk with the extra copies), assignments averaged 65 ms with a worst case of 0.6 s, and finishes averaged 51 ms. That was plain Lua on a PC; CC:Tweaked's Lua is slower, so expect several times longer in game.
- Turtles: one per chunk, so 81 at 9 chunks. All turtles share one bay, so with many turtles most of the waiting is for the bay.
- Chunks: 9 at most.
- When nothing reachable remains, turtles wait at parking with `no_safe_patch`. Bedrock and protected Allthemodium ores stay blocked, and cells that cannot be entered are reported as blocked or unverified, never as cleared.
- The dashboard shows the swarm job, assigned area (including `moving to parking`), and waiting reason alongside normal telemetry.
- Do not change the bay layout or start another coordinator during a quarry. To start a new quarry, let all turtles park, stop everything, delete `/.chunk_dig_swarm_coordinator` on the dashboard computer and `/.chunk_dig_swarm` on each turtle, then repeat the kick-off steps. The swarm never opens a standalone `/.chunk_dig` job.

### Advanced: manual manifests

Existing hand-written ledgers still run. `swarm_coordinator init|run|enable-station [config.json]` and `chunk_dig_swarm start` with `/chunk_dig_swarm.json` behave as before. A turtle with `/chunk_dig_swarm.json` refuses automatic setup, so remove that file on turtles joining an automatic quarry. New quarries do not need either file.

## Testing

`test_quarry.py` runs `chunk_dig.lua` against mock turtle, peripheral, rednet, and GPS APIs (Python and `lupa`):

```text
pip install lupa
python3 cctweaked/turtle/test_quarry.py
```

The harness checks the existing quarry behavior and abandons the Lua coroutine around moves, turns, digs, transfers, checkpoint publication and phase changes. Collision tests simulate spare turtles in front, above, and below, including a second wait cycle, a turtle that arrives just before a dig or during a failed move, and reboot during home travel. Shared-inventory tests use direct drop/suck with no peripheral above home. They cover entry and reboot from all four headings, masked peripherals, top storage, coal mixed with cargo, coal beyond the pull bound, repeated nonfuel extraction and the retry rate, empty, full and rejecting storage, partial returns, no temporary slot, reboots at each intake step, a legacy wired-dock checkpoint, and interrupted migration. Any wired-network call in shared mode fails the test. Find-floor tests cover terrain directly below home, several empty layers, a column-only shaft (showing the skipped upper layers), the first mining level and full-footprint coverage below it, and fuel trips during the search that return to the saved cell through the original home. They also cover pauses for water, lava, protected blocks, and inspection errors; turtles and failed moves in the column; the depth limit; power cuts at every journal and checkpoint boundary during the descent; interrupted turns before and after the search; and argument parsing, the confirmation prompt, and preflight with or without a saved job. Archive and new-job tests cover whole-directory preservation, numbering, invalid arguments and preflight failures, failed moves and fresh startup failures, and boot after archiving. These are simulated, not actual modded storage, block placement, or chunk unload/reload tests.

`python3 -m unittest discover -s cctweaked/turtle -p "test_swarm*.py"` runs the swarm suites. The runtime suite runs the real coordinator and worker programs against simulated turtles, GPS, Rednet, wired dock, and filesystem. It covers a zero-config quarry where three turtles define, join, and clear a one-layer chunk, plus a reboot during the first turtle's probe with a lost define reply and a coordinator restart. It also covers a newcomer losing power mid-lane, startup-hook preservation, bay contention, and the earlier collision and station cases. A simulated "cut" stops the program at a chosen move and restarts it from saved files, which models an unload but is not an in-game unload/reload test.

To check your installed build, put a spare turtle in front of a stopped turtle and run `lua`, then `local ok,b=turtle.inspect(); print(ok,textutils.serialize(b))`. Repeat with both turtle types; the result reports the block ID and any inspectable tags. For an in-game collision smoke test, use a disposable quarry and place a spare turtle in the next front/up/down cell before resuming. Leave one through two checks and remove another during a pause. Check that the display stays on `WAITING TURTLE` until the next recheck, then the quarry continues without relocating the mining turtle.

For an in-game smoke test, use a sacrificial one-chunk job. Start with low fuel, non-fuel items before the coal in the shared inventory, and some cargo in the turtle. Check that the cargo is deposited, only burnable fuel (minus anything in `FUEL_EXCLUDE`) is burned, and the other pulled items go back. Empty mined output as needed. Travel far enough to unload the turtle naturally, return, and check `chunk_dig status` or the dashboard.
