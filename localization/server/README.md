# Optional server English

Hotfix 03 replaced three strings in EffectGDRLairClose.cpp. The new engine reads the countdown, closure log entry and closure broadcast from data/language/gdr-lair.txt on each GDR announcement. The three Default lines reproduce the string literals at revision 0c7236cefa1248dbcf86b6955ea063f42bf5424a. The countdown substitutes the minute count for %d. The file retains the historical encoding, including the unusual broadcast text. English/gdr-lair.txt uses the exact Hotfix 03 wording.

Distribute this directory independently. On a Linux server running the updated engine, pass the active resource directory to the included script. The examples assume SERVER_HOME points to the deployed server tree containing data.

    bash language.sh install-english "$SERVER_HOME/data/language"
    bash language.sh restore-default "$SERVER_HOME/data/language"

Installation saves the affected file under Default/gdr-lair.txt before the first replacement. Reinstalling leaves that backup intact. Restore copies it back byte-for-byte. A switch works on the next announcement. If the resource is missing or malformed, the engine uses its original built-in strings. Normal selfbuilt builds include Hotfix 04 language support. The historical patch in downloads is unnecessary. The English folder also includes Hotfix 04. Its notices.tsv supplies the translated notices from the other 34 source files and the translations for 338 GSStringPool and 10 SSStringPool identities. Restart gameserver and sharedserver after switching for these messages. The GDR lair-close messages continue to switch on the next announcement.

In English/notices.tsv the first two tab-separated columns are the stable key and its translation. Fixed admin announcements also carry their original literal in a third column for lookup by the system-message packet. Dynamic message strings retain their supplied text.

Both processes apply the string translations while loading the existing database rows. The installer never writes to MySQL. Default restores the original active files (including the absence of notices.tsv on a fresh installation) and uses the database text again. A database previously translated by the historical SQL installer will still supply that text under Default. The old World Admin installer and image rebuild are unnecessary on an engine containing this change. Existing Studio exports are independent.

The English wording of several formatted notices was adjusted to match the order of arguments supplied by the engine. IDs 234, 236 and 237 retain the historical English placeholder for unavailable event details.

## Optional persistent Docker mount

For a new development installation, from the checkout choose an operator-owned directory outside Git. Initialize it once from the shipped Default file:

    export DARKEDEN_SERVER_LANGUAGE_DIR=/path/outside/checkout/server-language
    mkdir -p "$DARKEDEN_SERVER_LANGUAGE_DIR"
    cp -n data/language/gdr-lair.txt "$DARKEDEN_SERVER_LANGUAGE_DIR/"
    bash localization/server/language.sh install-english "$DARKEDEN_SERVER_LANGUAGE_DIR"

Include both Compose files when creating the development stack, keeping the same project name, environment file and other options you normally use:

    docker compose --env-file standalone/.env.selfbuilt -f standalone/compose.selfbuilt.yaml -f standalone/compose.server-language.yaml config --quiet

Use those same files for your normal startup. The optional override mounts the directory read-only inside the game container. Later switches run on the host against that directory. Mounting the directory allows the running engine to see atomic replacements. Older binaries with embedded English require the updated engine once. Existing deployments are never migrated automatically.
