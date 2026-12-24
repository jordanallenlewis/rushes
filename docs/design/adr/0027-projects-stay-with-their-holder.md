# 0027: Projects of a device mesh stay on the device that holds them

## Status
Proposed.

## Date
2026-12-24

## Context
Paired devices share heavy work, but each sees only its own projects. People expect a mesh to work like a server: every
device sees and works on the same projects. Projects are large, were made for one writer, and hold private footage.
[The plan](../plans/mesh-projects.md) has the threats, the screens and the order of work.

## Decision
- **The holder is the only copy and the only writer.** Another device's studio passes requests on to it over the paired,
  pinned channel. Runs happen on the holder.
- **A fixed list of routes passes.** Every route of the studio has a decision in `serve/mesh_table.py`; a test fails for a
  route without one. The router that answers members holds only the routes that pass.
- **Opening projects is a permission of its own,** asked once on the holder, per device, with a switch per project. A pair
  made before does not get it.
- **A project is named by its device's certificate and its folder,** so equal names never mix.
- **The page of a device talks only to its own studio.** No other device's address ever reaches the browser.

## Alternatives
- Syncing projects: a merge of every project file, and footage on every device.
- Opening the holder's studio in the browser: all of its settings and logins, without encryption.
- A second program on the holder just for members: a second set of handlers to keep the same.

## Consequences
- A project cannot be worked on while its holder is off. It stays in the list, marked offline.
- A new route needs a decision before the tests pass.
- Devices with different release lines can look, not change.
- A member with the permission can use the holder's processor and AI plan.
