"""Set the private support recipient on the Oracle server without printing secrets."""

import os
import re
import tempfile
from pathlib import Path


def update(path, uid):
    if not re.fullmatch(r"[1-9][0-9]{0,15}", uid) or int(uid) >= 2**52:
        raise ValueError("Enter the numeric user ID shown by /id.")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected the server's existing .env file.")
    content = path.read_bytes()
    if re.search(
        rb"(?m)^\s*TELEGRAM_BOT_TOKEN\s*=\s*['\"]?" + uid.encode() + rb":", content
    ):
        raise ValueError("That is the bot ID. Use your own ID from /id.")
    updated = re.sub(
        rb"(?m)^[ \t]*(?:export[ \t]+)?SUPPORT_USER_ID[ \t]*=[^\n]*\n?", b"", content
    )
    if updated and not updated.endswith(b"\n"):
        updated += b"\n"
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, delete=False, prefix=".env.support-"
        ) as f:
            tmp = Path(f.name)
            f.write(updated + b"SUPPORT_USER_ID=" + uid.encode() + b"\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        number = input(
            "Send /id to FindBuddy in private. Enter your own numeric ID here: "
        ).strip()
        update(Path(__file__).resolve().with_name(".env"), number)
    except (OSError, ValueError) as e:
        raise SystemExit(str(e)) from None
    print("Support owner saved. After restart, send /bindsupport@FindBuddyOm_bot in the private support group.")
