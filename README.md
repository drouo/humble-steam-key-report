# Humble Steam Key Report

Browse and export Steam keys from your Humble Bundle library. The report includes duplicate copies, expired keys, and entitlements whose codes are still unavailable. You can reveal eligible keys and then activate them in Steam or share them through an email draft.

## Setup

Use Python 3.10 or newer and install Firefox or Chrome.

```sh
python -m pip install -r requirements.txt
python report_mode.py --browser firefox
```

Sign in to Humble in the browser window that opens, go to your library, and press Enter in the terminal. The tool opens the searchable report in your default browser. Press Enter again to refresh, or Q to quit. Use `--browser chrome` to select Chrome.

## Working with keys

- **Copy key** copies a code already available from Humble.
- **Redeem now** reveals an eligible key after confirmation and opens Steam's activation page. Finish activation in Steam. Humble's reveal status does not tell you whether a code has been activated.
- **Send to friend** reveals a key and prepares an email draft in your mail app. Review the recipient and send it yourself. Create Humble gift links on Humble before revealing keys.

Keep the command running while using the report's reveal actions. If Humble asks for confirmation, an item contains multiple keys, or the reveal cannot be verified, inspect the Humble browser before retrying.

Add `--steam-metadata` to filter by genre or player mode and include Steam descriptions, review ratings, and US store prices where available. This option sends game titles and app IDs to Steam for lookups and caches results locally.

## Local files

The tool writes `library.html`, `library.csv`, and any codes revealed through the report to `.steam-key-report/` next to the script. Keep that directory private. The HTML and CSV can contain activation codes, and the report contains a link to the local reveal service for the current session.

## Tests

```sh
python -m unittest discover
```

MIT licensed. See [LICENSE](LICENSE).