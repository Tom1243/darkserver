# Studio projects and distributable updates

Run the Windows launcher in dark_studio. First launch asks for three separate folders outside the Studio checkout. Choose your vanilla server resource folder (contains data/ and initdb/DARKEDEN.sql), vanilla client folder (contains Data/), and Studio workspace. To change them later run the launcher with --configure.

Studio fingerprints both resource trees and makes workspace-owned snapshots. The first import needs space for a copy of the resources. Configurations share unchanged files using hard links when supported. Changed native packs and the SQL seed can require complete new files. Each configuration has its own preparation cache. Back up the workspace projects folder, including each project's foundation binding.

## Try Project Mang

1. Select **Vanilla only**, then **Project Mang**. The first launch copies bundled project sources, including local edits, into the workspace. Later Git pulls leave this copy alone.
2. Move MangKeeper and save his placement. For a client change, paint a terrain tile and save the map.
3. Choose **Project → Compile saved project**. After success Studio opens the compiled configuration for browsing. Verify the saved tile and NPC placement there.
4. Choose **Project → Export compiled update**. Sequence zero exports loose files. A positive publication sequence also creates a launcher ZIP. Use a new sequence for each publication.
5. To start a second project, choose **Project → Open foundation or project**, the Mang checkpoint, and **Create project from a map**. Choose a paired MAP, name the project, edit and save. Compilation reuses the predecessor. To revise Mang itself, reopen its vanilla foundation and edit the existing workspace project.

Startup offers intact checkpoint chains for the selected vanilla fingerprints. The longest chain is first, with the newest checkpoint breaking ties. Selecting an earlier entry loads only that prefix. Browsing a compiled configuration excludes workspace drafts. The exported update.json identifies the incremental package and required predecessors.

## Create a zone or revise a map

Choose **Project → Open foundation or project** and select the configuration to build on.

- **Create project from a map** edits the selected map and its paired collision file in place in the update. The existing registration stays fixed. If multiple zones use that file they will all see the edit.
- **Create new zone from template** creates an independent project with a new MAP, SMP, SSI, client Zone.inf registration and server ZoneInfo definition. Choose an ordinary registered map with a matching top-level SMP and identical collision bytes. Copying the layout also needs its server SSI. **Blank terrain** uses one clear template tile and a blocked perimeter. Set the width and height between 64 and 256. Both modes inherit template settings including music, zone group, resurrection destinations and minimap reference. The template minimap may be visually wrong. Check the inherited rules before release. Neither mode copies NPCs, scripted events, monster lists or exits.

In Maps, use **Zone … · Settings** above the map list for a registered single-zone project, including Mang Hollow. Choose a printable ASCII name and ID. **Find unused ID** skips known client and server registrations and workspace project claims. A red warning names the existing owner. Saving a foundation conflict authorizes replacing that zone's registration when compiling and exporting. A warning about a separate draft alone does not apply its content. Returning to an unused ID restores the shadowed foundation entry in the next build. This does not undo an already installed update.

Each zone has its own tile coordinates. Set local X and Y and copy the GM warp command to test after installation. This bookmark does not move player starts. Changing the project zone ID keeps bound NPC identities and updates their placement. Review external links, saved player positions and existing NPCs before replacing a zone. Studio does not migrate them.

Choose **Edit portal** on a paired project map and click a tile. Turquoise rings mark portal tiles. Pick a destination and its local arrival coordinates. These are ordinary one-way portals. Special portals are preserved. Verify the destination is walkable and in bounds on the target map. A new zone needs a separate incoming route from an existing map for ordinary player access. A subsequent project on the compiled foundation can add it. Save map edits, compile and export as above.

## Install outside Studio

Apply packages in publication order. For a manual client install copy the contents of **Client** into the recipient's client folder, preserving Data/ and accepting file replacements. For the launcher copy the exported ZIP to **Updates**. The launcher applies language after stock updates. Its manifest checks payload hashes and publication sequence. Distribute prerequisite information with the package.

Transfer **Server** to the recipient. The included installer uses Python 3 and the mysql CLI when SQL is present. A client-only update still has a server checkpoint marker so a later update can verify the installation order.

    python3 install.py --server-root /path/to/server

Stop the server and back up its data, DARKEDEN database and any existing checkpoint marker. Apply the package, then restart the server.

    python3 install.py --server-root /path/to/server --defaults-file /path/to/mysql.cnf --apply

The first command verifies payload hashes, predecessor and target files. Applying copies complete changed server resources, runs the packaged SQL, and records success. For containers, use the persistent resource volume or staged server tree the runtime will use. Service and container management remain external. On failure keep the service stopped and restore the matching backup before retrying. A filesystem and SQL update cannot roll back together in one database transaction. Restoring the world backup can discard later player progress.

## Compatibility and limits

The configured folders define vanilla. Mang verifies the specific client tables it was authored against. Keep existing language backups when selecting vanilla. Recompile older unbound checkpoints in the new workspace. Local project changes are imported only on the initial copy.

Compilation supports Mang's authored definitions, placement, treasure, zone registration and paired maps. Unsupported quest or dialogue drafts report a missing compiler binding. New project creation currently starts from a MAP and matching top-level SMP. Operators can install [server English](../localization/server/README.md) independently. Studio language selection and automatic persistent-world rollback remain pending. Historical audits under content/baselines document the recovered English client backups and remaining engine announcements.
