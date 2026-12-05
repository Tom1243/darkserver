# Optional server English

Hotfix 03 replaced three strings in EffectGDRLairClose.cpp. The new engine reads the countdown, closure log entry and closure broadcast from data/language/gdr-lair.txt on each GDR announcement. The three Default lines reproduce the string literals at revision 0c7236cefa1248dbcf86b6955ea063f42bf5424a. The countdown substitutes the minute count for %d. The file retains the historical encoding, including the unusual broadcast text. English/gdr-lair.txt uses the exact Hotfix 03 wording.

Distribute this directory independently. On a Linux server running the updated engine, pass the active resource directory to the included script. The examples assume SERVER_HOME points to the deployed server tree containing data.

    bash language.sh install-english "$SERVER_HOME/data/language"
    bash language.sh restore-default "$SERVER_HOME/data/language"

Installation saves the affected file under Default/gdr-lair.txt before the first replacement. Reinstalling leaves that backup intact. Restore copies it back byte-for-byte. A switch works on the next announcement. If the resource is missing or malformed, the engine uses its original built-in strings. This package affects only the GDR messages and can be installed before or after a Studio content update.

## Optional persistent Docker mount

For a new development installation, from the checkout choose an operator-owned directory outside Git. Initialize it once from the shipped Default file:

    export DARKEDEN_SERVER_LANGUAGE_DIR=/path/outside/checkout/server-language
    mkdir -p "$DARKEDEN_SERVER_LANGUAGE_DIR"
    cp -n data/language/gdr-lair.txt "$DARKEDEN_SERVER_LANGUAGE_DIR/"
    bash localization/server/language.sh install-english "$DARKEDEN_SERVER_LANGUAGE_DIR"

Include both Compose files when creating the development stack, keeping the same project name, environment file and other options you normally use:

    docker compose --env-file standalone/.env.selfbuilt -f standalone/compose.selfbuilt.yaml -f standalone/compose.server-language.yaml config --quiet

Use those same files for your normal startup. The optional override mounts the directory read-only inside the game container. Later switches run on the host against that directory. Mounting the directory allows the running engine to see atomic replacements. Older binaries with embedded English require the updated engine once. Existing deployments are never migrated automatically.
