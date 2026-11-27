import os

# Tests must not depend on a developer's real keys: never load the local .env.
os.environ["CALL_COMPANION_ENV_FILE"] = os.devnull
