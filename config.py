import os, secrets
from dotenv import load_dotenv
load_dotenv()

def env(name, default=""):
    return os.getenv(name, default).strip()

PRODUCTION = env("APP_ENV").lower() == "production"
if PRODUCTION:
    missing = [n for n in ("JWT_SECRET", "DATABASE_URL", "CLOUDINARY_URL", "FRONTEND_ORIGIN") if not env(n)]
    if missing:
        raise SystemExit("Production setup incomplete. Set: " + ", ".join(missing))
    if len(env("JWT_SECRET")) < 32:
        raise SystemExit("JWT_SECRET must be at least 32 characters")

HERE = os.path.dirname(os.path.abspath(__file__))

def _secret():
    if env("JWT_SECRET"):
        return env("JWT_SECRET")
    path = os.path.join(HERE, ".jwt_secret")   # development only: keeps logins across restarts
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()

JWT_SECRET = _secret()
DATABASE_URL = env("DATABASE_URL")
ORIGINS = [o.strip().rstrip("/") for o in env("FRONTEND_ORIGIN").split(",") if o.strip()]
