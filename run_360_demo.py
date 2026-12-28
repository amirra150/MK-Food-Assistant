"""Interactive Codespaces launcher; key stays in memory, never in git."""
import getpass
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
import httpx

PORT = 8001

def busy():
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", PORT)) == 0

def launch():
    name = os.environ.get("CODESPACE_NAME")
    domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev")
    if not name or not re.fullmatch(r"[a-zA-Z0-9-]+", name) or domain != "app.github.dev":
        print("Run inside your GitHub Codespace.")
        return 1
    if busy():
        print("Port 8001 is already running. Stop only the old 8001 webhook server (Ctrl+C in its terminal), then run again. Keep 8000 running.")
        return 1
    key = getpass.getpass("360dialog API key (hidden): ").strip()
    if not key:
        print("No key entered.")
        return 1
    target = input("Your sandbox phone in international format, or exact BSUID from 360dialog: ").strip()
    phone = re.sub(r"[+ ()-]", "", target)
    if re.fullmatch(r"[1-9][0-9]{7,14}", phone):
        kind, target = "to", phone
    elif re.fullmatch(r"[A-Za-z0-9._:-]{4,128}", target):
        kind = "recipient"
    else:
        print("Invalid recipient format.")
        return 1
    print("Only this recipient can receive replies. Max 12 attempts; use fictional demo details.")
    if input("Type YES to enable automatic sandbox replies: ").strip() != "YES":
        return 1
    token = secrets.token_urlsafe(32)
    url = f"https://{name}-{PORT}.{domain}/sandbox360/{token}"
    os.umask(0o077)
    env = dict(os.environ, MK_360_ENABLE="1", MK_360_KEY=key, MK_360_PATH=token,
               MK_360_RECIPIENT=target, MK_360_KIND=kind,
               MK_SESSION_DB=str(Path.home() / ".mk_360_demo.sqlite3"),
               MK_WHATSAPP_SEND_TEST="0", MK_WHATSAPP_MEDIA_TEST="0")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "sandbox360:app",
                             "--host", "0.0.0.0", "--port", str(PORT), "--no-access-log"], env=env)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                return 1
            if busy():
                break
            time.sleep(.1)
        else:
            print("Server startup timed out.")
            return 1
        r = httpx.post("https://waba-sandbox.360dialog.io/v1/configs/webhook",
                       headers={"D360-API-KEY": key}, json={"url": url}, timeout=20, follow_redirects=False)
        if r.status_code != 200:
            print(f"Webhook registration failed: HTTP {r.status_code}.")
            return 1
        print("360dialog webhook registered. Port 8001 must be Public in Codespaces.")
        print("Send 'Привет' to the 360dialog sandbox WhatsApp chat. Keep this terminal running.")
        return proc.wait()
    except KeyboardInterrupt:
        return 0
    except httpx.HTTPError:
        print("Could not reach 360dialog. Check network and try again.")
        return 1
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

if __name__ == "__main__":
    sys.exit(launch())
