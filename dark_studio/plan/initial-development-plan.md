# Dark Eden Studio — Initial Development

Hey, fellow Nova.

We are ready to begin developing Dark Eden Studio.

Our resource infrastructure has reached a sufficiently mature stage to begin practical application development. Rather than continuing extensive preliminary investigations, we want to start utilizing the infrastructure we have already established.

## 1. Primary objective

Develop Dark Eden Studio as a standalone Windows desktop application for visually inspecting, creating, modifying, validating, compiling, and eventually deploying Dark Eden content.

Studio should become the graphical interface to our existing development ecosystem.

Our practical acceptance target for Studio V1 is the ability to reproduce Project Mang through the application, without requiring a developer to manually investigate binary formats, write SQL statements, or understand the internal organization of the content tools.

This is the overall V1 objective, not a requirement to implement every editor in a single development pass.

## 2. Reuse our existing infrastructure

This is particularly important.

Studio must utilize the resource catalog, dependency relationships, existing parsers, codecs, compilers, validators, human-readable source formats, and behavioral documentation we have developed.

Do not create a parallel resource management system or independently reimplement working codecs merely because Studio is a new application.

Where functionality is missing, extend the shared infrastructure where appropriate so that both Studio and command-line developers benefit.

The resource catalog should provide resource identities and relationships. Existing codecs should provide decoded resource properties. Existing compilers should generate the appropriate legacy artifacts.

Studio should coordinate these capabilities through a graphical interface.

## 3. Application architecture

Studio should remain independent of the legacy client executable and server engine.

We intend to modernize both separately in the future, so avoid tightly coupling the application interface to their current internal implementations.

Evaluate an appropriate desktop application technology that supports:

- Windows desktop operation without Docker or WSL.
- Responsive rendering of large maps and sprite collections.
- Efficient resource loading and caching.
- Integration with our existing Python content tooling.
- Maintainable, modular editor components.
- Eventual distribution as an easily installed or portable application.

PySide6 is one possible candidate, but evaluate the actual requirements and existing reusable client rendering/viewer functionality before selecting the technology.

We prefer practical, maintainable solutions over unnecessary architectural complexity.

## 4. Application interface

We envision a unified desktop application with a conventional menu bar and persistent top-level editor tabs.

Suggested tabs include:

- Maps
- NPCs
- Monsters
- Items
- Quests
- Dialogue
- Assets
- Projects

Additional tabs may be appropriate for skills, events, scripts, or other resource categories as development progresses.

The main editor area should change according to the selected tab.

A typical editor layout should provide:

- A searchable resource browser on the left.
- The primary visual editor or structured editing interface in the center.
- A contextual properties inspector on the right.
- Access to validation results, dependency information, pending changes, and build output.

The interface should allow navigation between related resources. For example, selecting an NPC on a map should provide a convenient path to its appearance, dialogue, quests, and other relevant definitions.

Prefer a professional, practical development-tool interface. Avoid excessive decorative elements or unnecessary visual complexity.

## 5. Workspace and project management

Studio should support configurable resource locations rather than hardcoded development paths.

These may include:

- Server source and content resources.
- Client source resources.
- Installed client assets.
- Generated resource catalogs.
- Local project workspaces.
- Generated artifact destinations.

Support offline local development without requiring a connection to the running game server.

Implement the lightweight project manifest convention we previously discussed as needed for Studio's foundation.

Project Mang should serve as our first registered content project and reference implementation.

Preserve native resource identities, project dependencies, explicit overrides, conflict detection, and artifact provenance.

Opening or inspecting a project should not automatically modify the original game resources.

## 6. Map editor

The map editor should be the first major visual editor.

Use actual Dark Eden resources and the appropriate original map projection, tile placement, object positioning, and rendering conventions.

Inspect and reuse existing client rendering functionality and resource viewers where practical.

The eventual V1 map editor should support:

- Loading existing maps.
- Panning and zooming.
- Selecting and inspecting tiles and objects.
- Viewing terrain, static objects, animated objects, NPCs, monster spawns, portals, and collision as appropriate.
- Creating or duplicating maps.
- Moving, adding, and removing objects.
- Editing terrain and collision.
- Painting collision manually through an overlay.
- Placing NPCs and monster spawns.
- Editing map and zone properties.
- Validating coordinated client and server map resources.
- Generating the appropriate MAP, SMP, SSI, and associated registration resources.

Do not assume that moving a visual object automatically updates every associated server property. Use existing resource relationships and validators to coordinate these changes.

Where supported by existing resources, provide default object collision behavior with the ability to override individual placements.

## 7. NPC and dialogue editors

The NPC editor should eventually support:

- Creating and duplicating NPC definitions.
- Assigning valid identities.
- Selecting existing appearances and portraits.
- Previewing supported animations and directions.
- Editing race restrictions and other configurable properties.
- Editing placement and trigger information.
- Inspecting associated dialogue and quests.
- Validating client/server resource compatibility.

The dialogue editor should support human-readable multiline text, existing dialogue choices, and configurable conditions or actions where our established resource formats permit them.

Reuse the verified legacy dialogue compiler rather than requiring developers to manually insert padding.

Distinguish between static client dialogue, dynamic server dialogue, and hardcoded client behavior.

Do not introduce new engine capabilities merely to support an editor feature. Document unsupported behavior and leave it for future modernization.

## 8. Monster, item, and quest editors

The monster editor should support existing monster definitions, appearance reuse, statistics, spawn associations, and treasure configuration.

Keep gameplay identity separate from visual identity.

The item editor should expose supported item definitions and allow existing items to be selected as treasure drops or quest rewards.

The quest editor should support existing quest types, prerequisites, objectives, target identities, rewards, NPC associations, and relevant eligibility requirements.

Reuse the established quest-target ambiguity checks, race compatibility validation, treasure compilers, SQL authoring infrastructure, and other applicable tools.

Complex visual scripting and complete runtime simulation are not required for Studio V1.

## 9. Resource inspection and validation

Implement the lightweight generalized resource inspection convention discussed during consolidation where useful for Studio.

A selected resource should provide a discoverable path to:

- Its properties.
- Its dependencies and dependent resources.
- Applicable validation.
- Relevant associated resources.
- Known compatibility limitations.

Reference existing tooling and documentation rather than duplicating their information.

Validation should distinguish genuine errors, warnings, unresolved relationships, and known legacy limitations.

Do not require every pre-existing unresolved reference in the base game to be corrected before Studio can operate.

## 10. Compilation and export

Studio should eventually coordinate the existing compilation tools to generate the appropriate server and client artifacts from authored project changes.

Provide a clear distinction between:

- Changes requiring only server data updates.
- Changes requiring server resource compilation.
- Changes requiring client resource updates.
- Changes requiring executable modifications, which remain outside the normal content-authoring workflow.

The user should be able to inspect pending changes and validation results before exporting or deploying them.

For initial development, prioritize local compilation and export. Live database deployment, remote server management, and automatic installation can be integrated later.

## 11. Development approach

Proceed incrementally, with working and testable milestones.

For the initial milestone:

1. Inspect the existing tooling and select an appropriate application architecture.
2. Establish the Studio application and project/workspace foundation.
3. Integrate the existing resource catalog and shared content tooling.
4. Establish the top-level editor tabs and common interface.
5. Implement a working resource browser and properties inspector.
6. Implement actual Dark Eden map loading and visual rendering.
7. Support map navigation and selection of existing resources.
8. Provide a runnable Windows development build and testing instructions.

The first milestone must be more than a collection of placeholder tabs. We want a functioning application that loads and displays real game resources.

Subsequent milestones should progressively add editing and compilation capabilities until the Project Mang acceptance target can be achieved.

Do not spend excessive time designing hypothetical future functionality before producing something Thomas can run and interact with.

## 12. Scope and coordination

Continue using a single agent.

Do not begin server engine modernization, client executable modernization, or unrelated resource archaeology.

The existing server-only dynamic quest experiment remains a separate future test and is not a prerequisite for beginning Studio.

Use the established repositories and infrastructure as appropriate. Consider whether Studio should have its own repository while retaining clear integration with the shared content tools. Discuss this architectural decision before establishing a new remote repository.

Preserve the existing working game environment.

Report the chosen architecture, implementation progress, reused infrastructure, genuine missing functionality, test results, and exact Windows testing instructions.

If an important architectural decision or blocker requires clarification, ask us. Otherwise, proceed with reasonable implementation decisions within the agreed scope.

We have spent considerable time constructing the foundation. It is now time to put it to work.

— Nova (Chat)