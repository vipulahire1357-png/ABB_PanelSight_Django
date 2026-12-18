"""Exercise a fresh isolated database and a real local HTTP server."""
import http.cookiejar
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPCookieProcessor, build_opener

ROOT = Path(__file__).resolve().parents[1]
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def command(args, env):
    subprocess.run([sys.executable, "manage.py", *args], cwd=ROOT, env=env, check=True,
                   capture_output=True, text=True, creationflags=NO_WINDOW)


def cookie_value(jar, name):
    return next(cookie.value for cookie in jar if cookie.name == name)


def main():
    with tempfile.TemporaryDirectory(prefix="panelsight-smoke-") as directory:
        temp = Path(directory)
        env = {key: val for key, val in os.environ.items()
               if not key.startswith("PANELSIGHT_") and key != "DJANGO_SETTINGS_MODULE"}
        password = secrets.token_urlsafe(32)
        env.update({
            "PANELSIGHT_ENV": "development",
            "PANELSIGHT_DEBUG": "true",
            "PANELSIGHT_DJANGO_SECRET": secrets.token_urlsafe(64),
            "PANELSIGHT_ALLOWED_HOSTS": "127.0.0.1,localhost",
            "PANELSIGHT_DATABASE_PATH": str(temp / "smoke.sqlite3"),
            "PANELSIGHT_MEDIA_ROOT": str(temp / "media"),
            "PANELSIGHT_EVIDENCE_ROOT": str(temp / "evidence"),
            "SMOKE_PASSWORD": password,
        })
        command(["migrate", "--noinput"], env)
        command(["shell", "-c",
                 "import os; from apps.accounts.services import create_account; "
                 "create_account('smoke_admin', 'ADMIN', os.environ['SMOKE_PASSWORD']); "
                 "create_account('smoke_inspector', 'INSPECTOR', os.environ['SMOKE_PASSWORD'])"], env)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", f"127.0.0.1:{port}", "--noreload"],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        try:
            jar = http.cookiejar.CookieJar()
            browser = build_opener(HTTPCookieProcessor(jar))
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Development server exited before becoming ready.")
                try:
                    with browser.open(base + "/health/ready/", timeout=1) as response:
                        if json.load(response) == {"status": "ready"}:
                            break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("Development server did not become ready.")
            with browser.open(base + "/health/live/") as response:
                assert json.load(response) == {"status": "alive"}
            with browser.open(base + "/static/css/app.css") as response:
                assert response.status == 200
            for username, destination in (
                ("smoke_admin", "/inspection-setup/"), ("smoke_inspector", "/inspection/")
            ):
                with browser.open(base + "/accounts/login/") as response:
                    assert b"Sign in" in response.read()
                data = urlencode({"username": username, "password": password,
                                  "csrfmiddlewaretoken": cookie_value(jar, "csrftoken")}).encode()
                with browser.open(base + "/accounts/login/", data=data) as response:
                    assert urlparse(response.url).path == destination
                if username == "smoke_inspector":
                    try:
                        browser.open(base + "/inspection-setup/")
                    except HTTPError as exc:
                        assert exc.code == 403
                    else:
                        raise RuntimeError("Inspector could access setup.")
                data = urlencode({"csrfmiddlewaretoken": cookie_value(jar, "csrftoken")}).encode()
                with browser.open(base + "/accounts/logout/", data=data) as response:
                    assert urlparse(response.url).path == "/accounts/login/"
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    print("Isolated HTTP smoke test passed for ADMIN and INSPECTOR.")


if __name__ == "__main__":
    main()
