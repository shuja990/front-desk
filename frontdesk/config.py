"""Settings for the whole server. Everything here can be set in a .env file."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env_file() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


_load_env_file()

DATA_DIR = Path(os.environ.get("DATA_DIR") or ROOT / "data")

# The address people use to reach this server. Phone and payment services call it back.
# Railway and Render tell us the address they gave us, so it only has to be set for your own domain.
_railway = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "")
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or (_railway and f"https://{_railway}")
              or os.environ.get("RENDER_EXTERNAL_URL") or "http://localhost:8000").rstrip("/")

# Hosting companies pass visitors on, so every visitor seems to come from the host itself. This names the
# header that holds the visitor's real address. Only set one that your host always overwrites, because
# otherwise a visitor could write anything there and get around the limits.
VISITOR_HEADER = os.environ.get("VISITOR_HEADER") or ("x-real-ip" if _railway else "")

# Owners can type web addresses (MCP servers, calendars, databases). On a shared server
# they must not be able to reach private machines, so this stays off unless you self host.
ALLOW_PRIVATE_NETWORK = os.environ.get("ALLOW_PRIVATE_NETWORK") == "1"

# Texts are off by default. In the US every business has to register before it may text customers
# (this is called A2P 10DLC), and texts from numbers that did not are blocked or cost extra.
TEXTS = os.environ.get("TEXTS") == "1"

LANGFUSE_HOST = (os.environ.get("LANGFUSE_HOST") or "https://cloud.langfuse.com").rstrip("/")
LANGFUSE_PUBLIC_KEY = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY = os.environ.get("LANGFUSE_SECRET_KEY", "")
# Off by default: customer messages can hold names, numbers and health details.
LANGFUSE_SEND_TEXT = os.environ.get("LANGFUSE_SEND_TEXT") == "1"

# The server's own mailbox. It only sends account emails: "confirm your email" and "new password".
# Emails to customers go out through each owner's own mailbox instead.
MAIL = {
    "host": os.environ.get("SMTP_HOST", ""),
    "port": os.environ.get("SMTP_PORT") or "587",
    "user": os.environ.get("SMTP_USER", ""),
    "password": os.environ.get("SMTP_PASSWORD", ""),
    "from": os.environ.get("MAIL_FROM") or os.environ.get("SMTP_USER", ""),
}


def can_mail() -> bool:
    return bool(MAIL["host"] and MAIL["from"])


STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICES = {
    "starter": os.environ.get("STRIPE_PRICE_STARTER", ""),
    "pro": os.environ.get("STRIPE_PRICE_PRO", ""),
}
