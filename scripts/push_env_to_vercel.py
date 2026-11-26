#!/usr/bin/env python3
"""Copy TalentOps settings from your local .env into the linked Vercel project.

Run it yourself from the project folder (it never prints secret values):

    python3 scripts/push_env_to_vercel.py            # browser voice for the interviewer
    python3 scripts/push_env_to_vercel.py --groq-voice   # if you accepted Groq's Orpheus TTS terms

What it sets (for Production and Preview):
  Secrets (stored as Vercel "Secret" variables, not readable after saving)
    SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, GROQ_API_KEY…GROQ_API_KEY4,
    SMTP_SERVER, SMTP_PORT, SMTP_USE_TLS, SMTP_USERNAME, SMTP_PASSWORD, SMTP_FROM_EMAIL,
    DEEPGRAM_API_KEY (if present)
    AUTH_SECRET        a new random value (signs staff sign-in tokens)
    DEV_SEED_PASSWORD  you type it: the password of the three demo staff accounts on the live site
  Config
    IS_PRODUCTION=true, TTS_PROVIDER=browser (or groq), STT_PROVIDER=whisper, LOG_LEVEL=INFO
"""
from __future__ import annotations

import base64
import getpass
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENTS = "production,preview"
SECRET_NAMES = [
    "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY",
    "GROQ_API_KEY", "GROQ_API_KEY2", "GROQ_API_KEY3", "GROQ_API_KEY4",
    "SMTP_SERVER", "SMTP_PORT", "SMTP_USE_TLS", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM_EMAIL",
    "DEEPGRAM_API_KEY",
]
DEFAULT_DEV_PASSWORD = "TalentOps-dev-2026"


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if not m or line.lstrip().startswith("#"):
            continue
        value = m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[m.group(1)] = value
    return values


def jwt_role(key: str) -> str | None:
    try:
        payload = key.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload)).get("role")
    except Exception:
        return None


def find_vercel() -> tuple[str, dict[str, str]] | None:
    """Locate the Vercel CLI even when the shell hasn't loaded nvm/Homebrew paths.

    The CLI is a Node script, so its folder (which also holds `node` for nvm installs)
    is put first on PATH for the child process.
    """
    import glob
    import os
    import shutil
    candidates = [shutil.which("vercel")]
    candidates += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/vercel")), reverse=True)
    candidates += ["/opt/homebrew/bin/vercel", "/usr/local/bin/vercel", os.path.expanduser("~/.npm-global/bin/vercel"),
                   os.path.expanduser("~/.volta/bin/vercel"), os.path.expanduser("~/Library/pnpm/vercel")]
    best: tuple[tuple[int, ...], str, dict[str, str]] | None = None
    for path in dict.fromkeys(c for c in candidates if c and os.path.exists(c)):
        env = dict(os.environ)
        env["PATH"] = os.path.dirname(path) + os.pathsep + env.get("PATH", "")
        try:  # several installs can exist (one per Node version): use the newest CLI
            out = subprocess.run([path, "--version"], capture_output=True, text=True, env=env, timeout=30)
            m = re.search(r"(\d+)\.(\d+)\.(\d+)", out.stdout + out.stderr)
            version = tuple(int(x) for x in m.groups()) if m else (0,)
        except Exception:
            continue
        if best is None or version > best[0]:
            best = (version, path, env)
    if best is None:
        return None
    if best[0] < (50,):
        print(f"Note: Vercel CLI {'.'.join(map(str, best[0]))} is old; if a step fails, run `npm i -g vercel@latest`.")
    return best[1], best[2]


VERCEL: tuple[str, dict[str, str]] | None = None


def add(name: str, value: str, sensitive: bool) -> bool:
    exe, child_env = VERCEL
    cmd = [exe, "env", "add", name, "--environment", ENVIRONMENTS, "--force", "--yes",
           "--sensitive" if sensitive else "--no-sensitive"]
    result = subprocess.run(cmd, input=value, text=True, capture_output=True, cwd=ROOT, env=child_env)
    ok = result.returncode == 0
    print(f"  {'✓' if ok else '✗'} {name}{'' if ok else '  — ' + (result.stderr or result.stdout).strip().splitlines()[-1][:160]}")
    return ok


def main() -> int:
    global VERCEL
    VERCEL = find_vercel()
    if VERCEL is None:
        print("Couldn't find the Vercel CLI. Install it with `npm i -g vercel`, then run this again.")
        return 1
    if not (ROOT / ".vercel" / "project.json").exists():
        print("This folder isn't linked to a Vercel project yet. Run `vercel link` first.")
        return 1
    env_file = ROOT / ".env"
    if not env_file.exists():
        print(f"No .env file at {env_file}")
        return 1
    env = parse_env(env_file)

    service_key = env.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not service_key:
        print("SUPABASE_SERVICE_ROLE_KEY is missing from .env. Add the legacy service_role key from\n"
              "Supabase → Project Settings → API Keys → Legacy API keys, then run this again.")
        return 1
    if jwt_role(service_key) != "service_role":
        print("SUPABASE_SERVICE_ROLE_KEY doesn't look like the legacy service_role key (a long JWT).\n"
              "Copy the service_role key from the 'Legacy API keys' tab, not the anon key or an sb_secret_ key.")
        return 1

    print("Choose the password for the three demo staff accounts on the live site")
    print("(admin@ / recruiter@ / manager@talentops.local). At least 12 characters.")
    while True:
        pw = getpass.getpass("  Password: ")
        if len(pw) < 12 or pw == DEFAULT_DEV_PASSWORD:
            print("  Use at least 12 characters, and not the development default.")
            continue
        if getpass.getpass("  Repeat:   ") != pw:
            print("  The passwords didn't match.")
            continue
        break

    groq_voice = "--groq-voice" in sys.argv
    print("\nSaving to Vercel (Production + Preview):")
    ok = True
    for name in SECRET_NAMES:
        if env.get(name):
            ok &= add(name, env[name], sensitive=True)
    ok &= add("AUTH_SECRET", secrets.token_hex(32), sensitive=True)
    ok &= add("DEV_SEED_PASSWORD", pw, sensitive=True)
    for name, value in {
        "IS_PRODUCTION": "true",
        "TTS_PROVIDER": "groq" if groq_voice else "browser",
        "STT_PROVIDER": "whisper",
        "LOG_LEVEL": "INFO",
        "OFFLINE_MODE": "false",
    }.items():
        ok &= add(name, value, sensitive=False)

    print("\nDone." if ok else "\nSome variables failed (see ✗ above). Fix the cause and run the script again.")
    print("Remember the demo password you chose — it's the sign-in password on the live site.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
