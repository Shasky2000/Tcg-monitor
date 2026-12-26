"""
Extra Discord-ping voor steals. Staat los van monitor.py (die blijft alles melden).

    python steal_ping.py           -> nieuwste 5 pagina's, pingt nieuwe steals
    python steal_ping.py --debug   -> laat alleen zien wat het zou sturen

Steal = winkelprijs <= 85% van de laagste Cardmarket-prijs (zie cardmarket_check.py).
Gebruikt de webhook en je Discord-ID uit monitor.py. Onthoudt wat al gemeld is
in gemelde_steals.json.
"""
import json
import os
import sys

import requests

import cardmarket_check as cm
from monitor import DISCORD_USER_ID, DISCORD_WEBHOOK_URL

SEEN = os.path.join(cm.HERE, "gemelde_steals.json")


def main():
    debug = "--debug" in sys.argv
    products, prices, mapping = cm.load_data()
    try:
        with open(SEEN, encoding="utf-8") as f:
            seen = json.load(f)
    except (OSError, ValueError):
        seen = {}

    for p in cm.shop_products(5):
        price = cm.euro(p["price"])
        status, info = cm.match(p["name"], mapping, products, prices)
        if status != "ok" or price is None or not cm.verdict(price, info):
            continue
        if seen.get(p["id"]) == price:  # al gemeld voor deze prijs
            continue
        text = (f"💰 STEAL: **{p['name']}**\n€{price:.2f} in de winkel, laagste op "
                f"Cardmarket €{info['low']:.2f}"
                + (" (variant controleren)" if info["unsure"] else "")
                + f"\n{p['url']}")
        if debug:
            print(text, "\n")
            continue
        mention = f"<@{DISCORD_USER_ID}> " if DISCORD_USER_ID else ""
        r = requests.post(DISCORD_WEBHOOK_URL, timeout=15,
                          json={"content": mention + text, "allowed_mentions": {"parse": ["users"]}})
        if r.status_code >= 300:
            print(f"Discord gaf status {r.status_code}")
            continue
        seen[p["id"]] = price
        with open(SEEN, "w", encoding="utf-8") as f:
            json.dump(seen, f)
        cm.time.sleep(1.2)


if __name__ == "__main__":
    main()
