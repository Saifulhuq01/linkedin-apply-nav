"""
linkedin_login.py — One-time LinkedIn sign-in for Apply-Nav.

Opens a normal (visible) browser window on the LinkedIn login page. You sign in
yourself (2FA / captcha included). The session is saved in a local browser
profile so the dashboard can reuse it. Your password is never seen or stored
by Apply-Nav.

Run from the command line:
    uv run python linkedin_login.py
or click "Connect LinkedIn" in the dashboard.
"""

import asyncio
import sys
from pathlib import Path
from typing import Awaitable, Callable, Optional

NEW_PROFILE_DIR = Path.home() / ".apply-nav" / "browser-profile"
LEGACY_PROFILE_DIR = Path.home() / ".linkedin-mcp" / "profile"

LOGIN_TIMEOUT_SECONDS = 300
_LOGGED_OUT_MARKERS = ("/login", "/authwall", "/checkpoint", "/uas/", "/signup")

BROWSER_ARGS = ["--disable-blink-features=AutomationControlled"]


def get_profile_dir(configured: str = "") -> Path:
    """Where the LinkedIn browser profile lives.

    Order: value from config -> existing legacy profile (older versions) -> new default.
    """
    if configured:
        return Path(configured).expanduser()
    if LEGACY_PROFILE_DIR.exists() and not NEW_PROFILE_DIR.exists():
        return LEGACY_PROFILE_DIR
    return NEW_PROFILE_DIR


def has_profile(profile_dir: Path) -> bool:
    return profile_dir.exists() and any(profile_dir.iterdir())


def is_logged_in_url(url: str) -> bool:
    return "linkedin.com" in url and not any(m in url for m in _LOGGED_OUT_MARKERS)


async def interactive_login(
    profile_dir: Path,
    log: Optional[Callable[[str, str], Awaitable[None]]] = None,
    timeout: int = LOGIN_TIMEOUT_SECONDS,
) -> bool:
    """Open a visible browser and wait until the user is signed in to LinkedIn."""
    from patchright.async_api import async_playwright

    async def say(msg: str, level: str = "info") -> None:
        if log:
            await log(msg, level)
        else:
            print(msg)

    profile_dir.mkdir(parents=True, exist_ok=True)
    await say("Opening a browser window — sign in to LinkedIn there.")
    await say(f"You have {timeout // 60} minutes. 2FA and captcha are fine; take your time.")

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            no_viewport=True,
            locale="en-US",
            args=BROWSER_ARGS,
        )
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://www.linkedin.com/login", wait_until="domcontentloaded")

            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            while loop.time() < deadline:
                await asyncio.sleep(2)
                if page.is_closed():
                    await say("Browser window was closed before sign-in finished.", "error")
                    return False
                cookies = await context.cookies("https://www.linkedin.com")
                has_cookie = any(c["name"] == "li_at" for c in cookies)
                if has_cookie and is_logged_in_url(page.url):
                    await asyncio.sleep(3)  # let the profile flush cookies to disk
                    await say("✓ Signed in to LinkedIn. Session saved.", "success")
                    return True

            await say("Timed out waiting for LinkedIn sign-in.", "error")
            return False
        finally:
            try:
                await context.close()
            except Exception:
                pass


if __name__ == "__main__":
    target = get_profile_dir(sys.argv[1] if len(sys.argv) > 1 else "")
    print(f"Browser profile: {target}")
    ok = asyncio.run(interactive_login(target))
    sys.exit(0 if ok else 1)
