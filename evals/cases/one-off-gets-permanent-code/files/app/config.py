import os


def settings(env=os.environ):
    return {
        "database_url": env.get("DATABASE_URL", "sqlite://"),
        "digest_batch": int(env.get("DIGEST_BATCH", "200")),
    }
