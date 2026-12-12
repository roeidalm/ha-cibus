# Cibus Pluxee for Home Assistant

Generate a temporary Cibus payment code for yourself or for a linked friend authorized for mobile payments. The integration provides two code buttons, a friend selector, a refresh button, and sensors that show whether each code is still available.

This community integration uses the Cibus service. It requires your own Cibus account and an authenticated session. Routine use runs entirely in Home Assistant.

## Installation

Requires Home Assistant 2026.2 or later.

### Marketplace or HACS

1. Open the [integration in Home Assistant](https://my.home-assistant.io/redirect/hacs_repository/?owner=roeidalm&repository=ha-cibus&category=integration). To add it manually, use **Marketplace → Add from link**. In HACS, use **Custom repositories** and select **Integration**.
2. Install **Cibus Pluxee** and restart Home Assistant if prompted.
3. Under **Settings → Devices & services → Add integration**, search for **Cibus Pluxee**. Choose **Import a session file** and follow the session setup below.

### Manual installation

1. Copy the `custom_components/cibus_pluxee` directory into your Home Assistant `custom_components` directory. If you downloaded the ZIP from [GitHub Releases](https://github.com/roeidalm/ha-cibus/releases), extract it into the Home Assistant configuration directory. The resulting path should be `custom_components/cibus_pluxee`.
2. Restart Home Assistant.
3. Under **Settings → Devices & services → Add integration**, search for **Cibus Pluxee**. Choose **Import a session file** and follow the session setup below.

## Session setup with 1Password

On a computer with 1Password, its CLI (`op`), and Google Chrome installed, run these commands from the repository directory. Replace the example item name with the name of your own Cibus login item.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install playwright
.venv/bin/python scripts/login_1password.py --item 'Cibus login item name' --otp
```

The helper opens the official Cibus website and uses its regular login flow, including any reCAPTCHA or second verification step the site requests. With `--otp`, enter the one-time login code when prompted. For password login, omit `--otp`. If Cibus also requires a company name, set the `company` field in your 1Password item.

The helper reads credentials into memory and writes only the authenticated session to `.private/cibus-session.json` with file permissions `0600`. For a new export, pass a different path with `--output`.

Upload the file in the Home Assistant setup flow. The integration verifies the account before saving the session and removes the temporary upload. Keep the exported file and Home Assistant backups private. You can remove the local export once the import completes.

If Cibus rejects the session later, Home Assistant prompts you to import a new session for the same account.

## Usage

- **Generate my code** requests your personal payment code.
- **Payment code friend** lists friends that Cibus authorizes for mobile payments. The integration refreshes the list on startup, on selection, and every five minutes. **Refresh friends** refreshes it immediately.
- **Generate friend code** requests a payment code for the selected friend. The integration checks the friend's authorization with Cibus before making the request. Changing the selected friend removes the previous friend's code from view.

Each code sensor reports `valid`, `expired` or `not_generated`. The `code` attribute contains the active code, and `recipient_name` identifies the selected friend on the friend sensor.

A code is visible for up to five minutes, or until Cibus expires it, whichever comes first. `visible_until` is the display deadline, while `expires_at` is the expiry returned by Cibus. Pressing the same button again while a code is visible returns the current code and keeps its original display deadline.

Home Assistant clears the displayed codes on restart and excludes the `code` attribute from Recorder history. Automations or add-ons that read a code can retain it separately. The integration generates codes for use in the Cibus payment flow.

### Dashboard

The [example view](dashboard/cibus-view.yaml) uses a [compact card](dashboard/cibus-compact-card.js) with Hebrew labels and space for one or two active codes.

1. Copy the JavaScript file into the Home Assistant `www` directory and register it as a **JavaScript module** under dashboard resources.
2. Add the example view to your dashboard's `views` list. Set `back_path` and link to the view from a button using `navigate`.
3. If your entity IDs differ, override `personalButton`, `friendButton`, `personalCode`, `friendCode`, `friendSelect` and `refreshButton` under the card's `entities` setting.

You can also show the buttons and friend selector in a standard Entities card. To display a code in a Markdown card, replace the entity ID below with the actual ID from your installation.

```yaml
type: markdown
content: >-
  {% set code = state_attr('sensor.cibus_pluxee_my_payment_code', 'code') %}
  {{ '# ' ~ code if code else 'Press Generate my code' }}
```

### Automations

`cibus_pluxee.generate_code` returns `code` and `expires_at`. Set `recipient` to `self` for a personal code or `friend` to use the current friend selection.

```yaml
action: cibus_pluxee.generate_code
data:
  config_entry_id: REPLACE_WITH_YOUR_CONFIG_ENTRY_ID
  recipient: friend
response_variable: cibus_code
```

Set `force_new: true` to request a new code from Cibus while one is still visible. Use `cibus_pluxee.dismiss_code` with the same `config_entry_id` and `recipient` fields to hide a displayed code immediately.

## Development

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements_dev.txt
.venv/bin/python -m pytest -q
.venv/bin/ruff check custom_components scripts tests
.venv/bin/python scripts/build_release.py
```

The tests use synthetic account and payment-code data. They cover the API contract, permitted friend selection, code expiry, request failures, session validation, and exclusion of code values from Recorder history.

See the [security and privacy policy](SECURITY.md) and the [MIT license](LICENSE).
