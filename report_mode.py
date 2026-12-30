"""Read the current Humble library and generate a local Steam-key report."""

import argparse
import csv
import json
import re
import time
import webbrowser
import secrets
import threading
from collections import Counter
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from humble_library import (
    HumbleFormatError, StaleActionError, fetch_library, find_action_id,
    group_titles, keys_from_items,
)

LIBRARY_URL = "https://www.humblebundle.com/home/library"
STEAM_ACTIVATION_URL = "https://store.steampowered.com/account/registerkey"
OUTPUT_DIR = Path(__file__).resolve().parent / ".steam-key-report"
STEAM_CODE = re.compile(r"[A-Z0-9]{4,}(?:-[A-Z0-9]{4,}){2,}")

DISCOVER_SCRIPTS = """
return Array.from(document.scripts, script => script.src).filter(src => {
    if (!src) return false;
    const url = new URL(src);
    return url.origin === location.origin && url.pathname.startsWith('/_next/static/chunks/');
});
"""

BROWSER_FETCH = """
const [url, fields, action, finish] = arguments;
const options = {redirect: 'error'};
if (fields) {
    const body = new FormData();
    for (const [name, value] of fields) body.append(name, value);
    Object.assign(options, {
        method: 'POST',
        body,
        headers: {'Next-Action': action, Accept: 'text/x-component'},
    });
}
fetch(url, options)
    .then(async response => finish([response.status, await response.text()]))
    .catch(() => finish([0, '']));
"""


def read_library(driver):
    def discover():
        current = urlsplit(driver.current_url)
        if (current.scheme, current.netloc, current.path.rstrip("/")) != (
            "https", "www.humblebundle.com", "/home/library"
        ):
            raise HumbleFormatError("open the signed-in Humble library before continuing")
        for url in dict.fromkeys(driver.execute_script(DISCOVER_SCRIPTS)):
            status, script = driver.execute_async_script(BROWSER_FETCH, url, None, None)
            if status == 200:
                action = find_action_id(script, "filterUserLibrary")
                if action:
                    return action
        raise HumbleFormatError("could not find the library action")

    def post(fields, action):
        return driver.execute_async_script(BROWSER_FETCH, LIBRARY_URL, fields, action)

    try:
        return fetch_library(post, discover())
    except StaleActionError:
        driver.refresh()
        return fetch_library(post, discover())


def steam_code(key):
    value = key.get("redeemed_key_val")
    if isinstance(value, str) and STEAM_CODE.fullmatch(value.strip().upper()):
        return value.strip().upper()
    return ""


def key_status(key):
    if key["is_gift"]:
        return "Gifted"
    if steam_code(key):
        return "Code captured"
    if key["is_revealed"]:
        return "Revealed, code missing"
    if key["is_expired"]:
        return "Expired"
    if key["out_of_stock"]:
        return "Out of stock"
    if key.get("redeemable") is False or key.get("not_yet_available"):
        return "Unavailable"
    return "Unrevealed"


def reveal_for_action(driver, key_id):
    from selenium.common.exceptions import WebDriverException
    from selenium.webdriver.common.by import By

    def inventory():
        driver.get(LIBRARY_URL)
        return keys_from_items(read_library(driver))

    keys = inventory()
    key = next((key for key in keys if key["key_id"] == key_id), None)
    if (not key or key["key_type_human_name"] != "steam"
            or key_status(key) != "Unrevealed" or not key["content_id"]):
        raise HumbleFormatError("this key is no longer eligible")
    if sum(other["content_id"] == key["content_id"] for other in keys) != 1:
        raise HumbleFormatError("this item has multiple keys; reveal the intended key on Humble")
    detail = f'{LIBRARY_URL}/content/{quote(key["content_id"], safe="")}'
    driver.get(detail)
    if driver.current_url.rstrip("/") != detail:
        raise HumbleFormatError("Humble did not open the expected item page")
    labels = {"reveal", "reveal key", "reveal steam key", "reveal your steam key"}
    try:
        buttons = [button for button in driver.find_elements(By.CSS_SELECTOR, "button")
                   if button.is_displayed() and button.is_enabled()
                   and " ".join(button.text.casefold().split()) in labels]
        if len(buttons) != 1:
            raise HumbleFormatError("could not identify one Reveal button; inspect the Humble window")
        buttons[0].click()
    except WebDriverException:
        raise HumbleFormatError("the Reveal click could not be verified; inspect the Humble window") from None
    # Keep the detail page open for Humble's confirmation dialog if it appears.
    detail_handle = driver.current_window_handle
    driver.switch_to.new_window("tab")
    try:
        for attempt in range(3):
            if attempt:
                time.sleep(1)
            refreshed = next((key for key in inventory() if key["key_id"] == key_id), None)
            if refreshed and key_status(refreshed) == "Code captured":
                break
    finally:
        driver.close()
        driver.switch_to.window(detail_handle)
    if not refreshed or key_status(refreshed) != "Code captured":
        raise HumbleFormatError("Humble has not returned a code; check the item page for a confirmation or error")
    driver.get(LIBRARY_URL)
    return refreshed


def action_server(driver, browser_lock):
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/" + token:
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length < 4096:
                    raise ValueError
                fields = parse_qs(self.rfile.read(length).decode())
                key_id, action = fields["key_id"][0], fields["action"][0]
                recipient = fields.get("recipient", [""])[0]
                if action not in {"steam", "email"} or (
                    action == "email" and not re.fullmatch(r"[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+", recipient)
                ):
                    raise ValueError
            except (ValueError, KeyError):
                self.send_error(400, "Choose a valid action and email address")
                return
            try:
                with browser_lock:
                    key = reveal_for_action(driver, key_id)
                    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                    capture = OUTPUT_DIR / "revealed-keys.jsonl"
                    with capture.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps({
                            "key_id": key_id, "title": key["human_name"], "code": steam_code(key),
                            "action": action,
                        }, ensure_ascii=False) + "\n")
            except HumbleFormatError as error:
                self.send_error(409, str(error))
                return
            except Exception:
                self.send_error(502, "Could not confirm the reveal. Check Humble before retrying.")
                return
            code = steam_code(key)
            if action == "steam":
                destination = STEAM_ACTIVATION_URL + "?" + urlencode({"key": code})
                label = "Continue to Steam"
                script = (
                    "if (window.opener) {"
                    "window.opener.postMessage('humble-steam-handoff', '*');"
                    "window.opener = null;"
                    "}"
                    "location.replace(document.querySelector('a').href);"
                )
            else:
                destination = "mailto:" + quote(recipient, safe="@") + "?" + urlencode({
                    "subject": "Steam key for " + " ".join(key["human_name"].splitlines()),
                    "body": f'Here is a Steam key for {key["human_name"]}:\r\n\r\n{code}'
                            f"\r\n\r\nActivate it here: {STEAM_ACTIVATION_URL}",
                }, quote_via=quote)
                label = "Open email draft"
                script = ""
            body = (f'<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
                    f'<p>Key revealed and captured.</p><p><a href="{escape(destination)}">'
                    f'{label}</a></p><script>{script}</script>').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    return server, f"http://127.0.0.1:{server.server_port}/{token}"


def report_rows(items, lookup):
    rows = []
    for key in keys_from_items(items):
        if key["key_type_human_name"] != "steam":
            continue
        status = key_status(key)
        metadata = lookup(key["human_name"]) if key["human_name"] else {}
        match_status = metadata.get("status", "Not looked up")
        app_type = metadata.get("app_type")
        if match_status == "matched" and app_type and app_type != "game":
            match_status = f"matched ({app_type})"
        rows.append({
            "title": key["human_name"],
            "bundle": key["bundle"],
            "key_id": key["key_id"],
            "humble_item": (f'{LIBRARY_URL}/content/{quote(key["content_id"], safe="")}'
                            if key["content_id"] else ""),
            "status": status,
            "expires": key["expires"],
            "code": steam_code(key) if status == "Code captured" else "",
            "genres": ", ".join(metadata.get("genres", [])),
            "multiplayer": ", ".join(metadata.get("modes", [])),
            "summary": metadata.get("summary", ""),
            "rating": metadata.get("rating", ""),
            "price": metadata.get("price", ""),
            "metadata": match_status,
        })
    return rows


def write_reports(rows, groups, output_dir, action_url="", steam_handoffs=()):
    output_dir.mkdir(parents=True, exist_ok=True)
    columns = ["title", "bundle", "key_id", "humble_item", "status", "expires", "code", "genres",
               "multiplayer", "summary", "rating", "price", "metadata"]
    with (output_dir / "library.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                field: "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
                for field, value in row.items()
            })

    counts = Counter(row["status"] for row in rows)
    stats = " · ".join(f"{count} {escape(status.lower())}" for status, count in counts.items())
    table_rows = []
    for row in rows:
        fields = {name: escape(value) for name, value in row.items()}
        actions = ""
        if row["code"]:
            actions = f'<button type="button" data-code="{fields["code"]}">Copy key</button>'
            if row["key_id"] in steam_handoffs:
                actions = '<strong>Redeemed!</strong><small>Finish activation in Steam.</small>' + actions
        elif action_url and row["status"] == "Unrevealed" and row["humble_item"]:
            form = (f'<form class="reveal" action="{escape(action_url)}" method="post" target="_blank">'
                    f'<input type="hidden" name="key_id" value="{fields["key_id"]}">')
            actions = (
                form + '<button name="action" value="steam">Redeem now</button></form>'
                '<details><summary>Send to friend</summary>' + form
                + '<label>Friend’s email <input type="email" name="recipient" required></label>'
                '<button name="action" value="email">Reveal and prepare email</button></form></details>'
                f'<small><a href="{fields["humble_item"]}" target="_blank" rel="noopener noreferrer">'
                'View on Humble</a></small>'
            )
        elif row["humble_item"] and row["status"] in {"Unrevealed", "Revealed, code missing"}:
            actions = (
                f'<a href="{fields["humble_item"]}" target="_blank" '
                'rel="noopener noreferrer">View on Humble</a>'
                '<small>Reveal on Humble, then refresh this report to share the code.</small>'
            )
        modes = row["multiplayer"].casefold()
        single = "single-player" in modes or "single player" in modes
        multi = bool(modes.replace("single-player", "").replace("single player", "").strip(", "))
        players = " ".join(mode for mode, present in (("single", single), ("multi", multi)) if present)
        table_rows.append(
            f'<tr data-status="{fields["status"]}" data-genres="{fields["genres"]}" data-players="{players}">'
            f'<th scope="row">{fields["title"]}<small>{fields["bundle"]}</small></th>'
            f'<td>{fields["status"]}</td><td>{fields["expires"] or "—"}</td>'
            f'<td>{fields["genres"]}</td><td>{fields["multiplayer"]}</td>'
            f'<td>{fields["summary"]}<small>{fields["metadata"]}</small></td>'
            f'<td>{fields["rating"] or "—"}</td><td>{fields["price"] or "—"}</td><td>{actions}</td></tr>'
        )
    options = "".join(f"<option>{escape(status)}</option>" for status in sorted(counts))
    genres = {genre for row in rows for genre in row["genres"].split(", ") if genre}
    genre_options = "".join(f"<option>{escape(genre)}</option>" for genre in sorted(genres, key=str.casefold))
    group_list = "".join(f"<li>{escape(group)}</li>" for group in groups)
    group_section = (
        f"<details><summary>Humble Choice groups ({len(groups)})</summary><ul>{group_list}</ul></details>"
        if groups else ""
    )
    path = output_dir / "library.html"
    path.write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Humble Steam keys</title>
<style>
body {{font: 16px system-ui, sans-serif; background:#f4f5f8; color:#172234; margin:2rem auto; padding:0 1rem; max-width:90rem}}
h1 {{margin-bottom:.2rem}} label {{display:inline-block; margin:.7rem 1rem .7rem 0}}
input, select, button {{font:inherit; padding:.25rem .45rem}} a {{color:#124d86}}
.table {{overflow:auto}} table {{border-collapse:collapse; width:100%; background:white}}
td, th {{text-align:left; padding:.75rem; border-bottom:1px solid #dce2eb; vertical-align:top}}
thead {{background:#e2e9f3}} small {{display:block; color:#435269; margin-top:.3rem}}
td:last-child {{min-width:10rem}} button {{margin-top:.4rem}}
</style>
<main>
<h1>Humble Steam keys</h1>
<p>{len(rows)} Steam keys{" · " + stats if stats else ""}</p>
<p>This file contains Steam keys. Keep it private. Confirm activation in Steam after opening a key.</p>
{group_section}
<label>Search title, genre or multiplayer <input id="query" type="search"></label>
<label>Key status <select id="status"><option value="">All</option>{options}</select></label>
<label>Genre <select id="genre"><option value="">All</option>{genre_options}</select></label>
<label>Player mode <select id="players"><option value="">All</option>
<option value="single">Single-player</option><option value="multi">Multiplayer</option>
<option value="unknown">Unknown</option></select></label>
<p id="feedback" role="status"></p>
<div class="table"><table>
<thead><tr><th>Game</th><th>Status</th><th>Expires</th><th>Genre</th><th>Player modes</th><th>Summary</th><th>Steam rating</th><th>Steam price (US)</th><th>Actions</th></tr></thead>
<tbody>{"".join(table_rows)}</tbody></table></div>
</main>
<script>
const query = document.querySelector('#query');
const status = document.querySelector('#status');
const genre = document.querySelector('#genre');
const players = document.querySelector('#players');
const feedback = document.querySelector('#feedback');
const rows = Array.from(document.querySelectorAll('tbody tr'));
function filter() {{
    const term = query.value.trim().toLowerCase();
    for (const row of rows) {{
        row.hidden = (status.value && row.dataset.status !== status.value)
            || (genre.value && !row.dataset.genres.split(', ').includes(genre.value))
            || (players.value && !(row.dataset.players || 'unknown').split(' ').includes(players.value))
            || !row.textContent.toLowerCase().includes(term);
    }}
    feedback.textContent = rows.filter(row => !row.hidden).length + ' results';
}}
query.addEventListener('input', filter);
status.addEventListener('change', filter);
genre.addEventListener('change', filter);
players.addEventListener('change', filter);
for (const button of document.querySelectorAll('button[data-code]')) {{
    button.addEventListener('click', async () => {{
        try {{
            await navigator.clipboard.writeText(button.dataset.code);
            feedback.textContent = 'Key copied';
        }} catch {{
            window.prompt('Copy Steam key', button.dataset.code);
        }}
    }});
}}
const steamWindows = new Map();
window.addEventListener('message', event => {{
    const actionOrigin = {json.dumps(urlsplit(action_url).scheme + "://" + urlsplit(action_url).netloc)};
    if (event.origin !== actionOrigin || event.data !== 'humble-steam-handoff') return;
    const row = steamWindows.get(event.source);
    if (!row) return;
    steamWindows.delete(event.source);
    row.lastElementChild.innerHTML = '<strong>Redeemed!</strong><small>Finish activation in Steam.</small>';
}});
let nextWindow = 0;
for (const form of document.querySelectorAll('form.reveal')) {{
    form.addEventListener('submit', event => {{
        if (!confirm('Reveal this key on Humble? This removes the option to create a Humble gift link.')) {{
            event.preventDefault();
            return;
        }}
        if (event.submitter?.value === 'steam') {{
            const target = 'humbleSteam' + ++nextWindow;
            const popup = window.open('', target);
            if (popup) {{
                form.target = target;
                steamWindows.set(popup, form.closest('tr'));
            }}
        }}
    }});
}}
filter();
</script>
</html>
""", encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("firefox", "chrome"), default="firefox")
    parser.add_argument("--steam-metadata", action="store_true",
                        help="look up game titles on the public Steam Store")
    args = parser.parse_args()

    from selenium import webdriver
    from selenium.common.exceptions import WebDriverException

    try:
        with (webdriver.Firefox() if args.browser == "firefox" else webdriver.Chrome()) as driver:
            driver.get(LIBRARY_URL)
            browser_lock = threading.Lock()
            server, action_url = action_server(driver, browser_lock)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                report_loop(driver, args.steam_metadata, browser_lock, action_url)
            finally:
                server.shutdown()
                worker.join()
                server.server_close()
    except WebDriverException:
        parser.exit(1, f"The {args.browser} browser session ended or stopped responding.\n")


def report_loop(driver, with_metadata, browser_lock, action_url):
    prompt = "Sign in to Humble and open your library. Press Enter to read it, or Q to quit. "
    while input(prompt).strip().lower() != "q":
        print("Reading the Humble library…", flush=True)
        try:
            with browser_lock:
                items = read_library(driver)
        except (HumbleFormatError, StaleActionError) as error:
            print(f"Humble library could not be read: {error}", flush=True)
            prompt = "Open or reload your signed-in library, then press Enter to retry, or Q to quit. "
            continue
        path = generate_report(items, with_metadata, action_url)
        webbrowser.open(path.as_uri())
        prompt = "Press Enter to refresh the report from Humble, or Q to quit. "


def generate_report(items, with_metadata, action_url=""):
    def lookup(title):
        return {}

    if with_metadata:
        from steam_metadata import SteamMetadata

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        cache_path = OUTPUT_DIR / "steam-metadata.json"
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        metadata = SteamMetadata()
        run_results = {}

        def lookup(title):
            saved = cache.get(title, {})
            if time.time() - saved.get("checked_at", 0) < 3600:
                return saved
            if title not in run_results:
                run_results[title] = metadata.lookup(title, app_id=saved.get("app_id"))
            result = run_results[title]
            if result.get("status") == "matched":
                result["checked_at"] = time.time()
                cache[title] = result
            elif saved and result.get("status") == "unavailable":
                return dict(saved, price="", rating="")
            return result

    if with_metadata:
        print("Looking up game details on Steam…", flush=True)
    rows = report_rows(items, lookup)
    if with_metadata:
        temporary = cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        temporary.replace(cache_path)
    capture = OUTPUT_DIR / "revealed-keys.jsonl"
    steam_handoffs = set()
    if capture.exists():
        with capture.open(encoding="utf-8") as handle:
            for line in handle:
                record = json.loads(line)
                if record.get("action") == "steam":
                    steam_handoffs.add(record["key_id"])
    path = write_reports(rows, group_titles(items), OUTPUT_DIR, action_url, steam_handoffs)
    for status, count in Counter(row["status"] for row in rows).items():
        print(f"{status}: {count}")
    print(f"Steam keys: {len(rows)}")
    print(f"Report: {path}")
    return path


if __name__ == "__main__":
    main()
