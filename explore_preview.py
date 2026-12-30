"""Optional, temporary HTTPS preview on the bot server. Ctrl+C to stop."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.request


def main():
    origin = "http://127.0.0.1:8791"
    config = Path(__file__).with_name(".env.explore")
    if config.exists() or os.getenv("EXPLORE_URL"):
        raise SystemExit("An Explore URL already exists. Use your configured hostname.")
    if not shutil.which("cloudflared"):
        raise SystemExit("Install cloudflared first. See https://pkg.cloudflare.com/")
    try:
        with urllib.request.urlopen(origin, timeout=3) as response:
            if b"FindBuddy" not in response.read(2048):
                raise SystemExit("Another service is listening on port 8791.")
    except OSError:
        raise SystemExit(
            "Check /health and the bot service. Explore is not listening yet."
        ) from None
    tunnel = subprocess.Popen(
        ["cloudflared", "tunnel", "--url", origin],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    published = None
    try:
        print("Starting a temporary Explore preview…", flush=True)
        for line in tunnel.stdout:
            match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
            if match and not published:
                with config.open("x") as output:
                    output.write(match.group())
                published = match.group()
                print(
                    "Send /explore again in your owner chat. Leave this window open. Ctrl+C to stop.",
                    flush=True,
                )
        if not published:
            raise SystemExit(
                "Tunnel did not start. Check cloudflared and network access."
            )
    except KeyboardInterrupt:
        pass
    finally:
        if published and config.is_file() and config.read_text().strip() == published:
            config.unlink()
        if tunnel.poll() is None:
            tunnel.terminate()
            try:
                tunnel.wait(timeout=4)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait()


if __name__ == "__main__":
    main()
