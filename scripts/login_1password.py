"""Log in on the official Cibus website with credentials held by 1Password.

Requires `pip install playwright` and an installed Google Chrome. No password,
browser trace, page dump, or network capture is written to disk.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os

# The installed 1Password CLI runs with fixed arguments and no shell.
import subprocess  # nosec B404
from pathlib import Path
from shutil import which

from playwright.async_api import async_playwright

AUTH_URL = "https://api.capir.pluxee.co.il/auth/authToken"


def credentials(item: str) -> tuple[str, str, str]:
    """Read the selected item into memory; never print CLI output."""
    cli = which("op")
    if cli is None:
        raise RuntimeError("Install the 1Password CLI before exporting a session.")
    result = subprocess.run(  # nosec B603
        [str(Path(cli).resolve()), "item", "get", "--format", "json", "--", item],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise RuntimeError("1Password access failed. Unlock the app and approve CLI access.")
    data = json.loads(result.stdout)
    fields = data.get("fields", [])
    username = next((f.get("value", "") for f in fields if f.get("purpose") == "USERNAME"), "")
    password = next((f.get("value", "") for f in fields if f.get("purpose") == "PASSWORD"), "")
    company = next((f.get("value", "") for f in fields if f.get("label", "").lower() == "company"), "")
    if not username or not password:
        raise RuntimeError("The selected item needs username and password fields.")
    return username, password, company


def write_private(path: Path, data: dict) -> None:
    """Create a new private session export, without following an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(data, stream)


async def fill_otp(page) -> None:
    inputs = page.locator("input[maxlength='1']:visible")
    await inputs.first.wait_for(state="visible", timeout=30000)
    print("Cibus requires the normal one-time login code.", flush=True)
    otp = (await asyncio.to_thread(input, "OTP: ")).strip()
    if not otp.isdecimal() or len(otp) != await inputs.count():
        raise RuntimeError("The code length does not match the login form.")
    for field, digit in zip(await inputs.all(), otp, strict=True):
        await field.fill(digit)
    del otp
    buttons = page.locator("app-login-otp-form button:visible")
    if await buttons.count() and await buttons.last.is_enabled():
        await buttons.last.click()


async def login(item: str, output: Path, otp_mode: bool = False) -> None:
    username, password, company = await asyncio.to_thread(credentials, item)
    responses: asyncio.Queue = asyncio.Queue()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=False)
        try:
            context = await browser.new_context(locale="he-IL")
            page = await context.new_page()

            async def observe(response):
                if response.url == AUTH_URL:
                    try:
                        await responses.put(await response.json())
                    except (ValueError, RuntimeError):
                        pass

            page.on("response", observe)
            await page.goto("https://consumers.pluxee.co.il/login", wait_until="domcontentloaded")
            if otp_mode:
                await page.locator(".tab.code").click()
                await page.locator("#firstInput").fill(username)
                await page.locator("app-login-otp-form button:visible").click()
                await fill_otp(page)
            else:
                await page.locator("#user").fill(username)
                await page.locator("app-login-form button").click()
                await page.locator("#password").wait_for(state="visible", timeout=30000)
                await page.locator("#password").fill(password)
                if await page.locator("#company").is_visible():
                    if not company:
                        company = await asyncio.to_thread(input, "Company name required: ")
                    await page.locator("#company").fill(company)
                await page.locator("app-login-form button").click()
            del username, password, company

            for _ in range(3):
                body = await asyncio.wait_for(responses.get(), timeout=120)
                status = body.get("status")
                data = body.get("data") or {}
                print(f"Authentication response status: {status}", flush=True)
                if status == 210:
                    await fill_otp(page)
                    continue
                if status != 201:
                    raise RuntimeError("Cibus did not approve the login; no retry was attempted.")
                if data.get("passwordRenewalRequired"):
                    raise RuntimeError("Renew your password in the official app, then log in again.")
                token = data.get("token")
                if not token:
                    cookies = await context.cookies("https://api.capir.pluxee.co.il")
                    # The website can use an HttpOnly JWT cookie instead of data.token.
                    candidates = [c["value"] for c in cookies if c["value"].count(".") == 2]
                    if len(candidates) == 1:
                        token = candidates[0]
                if not token:
                    raise RuntimeError("Login succeeded but no supported session token was available.")
                write_private(output, {"version": 1, "token": token})
                print(f"Session exported to {output}. Password remains in 1Password.", flush=True)
                return
            raise RuntimeError("Login did not complete.")
        finally:
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--item", required=True, help="Name or ID of your Cibus Login item in 1Password")
    parser.add_argument("--output", type=Path, default=Path(".private/cibus-session.json"))
    parser.add_argument("--otp", action="store_true", help="Use the site's ordinary one-time-code login")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; select a new export path.")
    try:
        asyncio.run(login(args.item, args.output, args.otp))
    except Exception as error:
        # Playwright exceptions can include field values; do not print their text.
        message = str(error) if type(error) is RuntimeError else type(error).__name__
        print(f"Login stopped: {message}. No password was saved.", flush=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
