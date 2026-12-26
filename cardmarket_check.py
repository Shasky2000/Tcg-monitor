"""
Vergelijkt de losse kaarten op tcgjapan.nl met de Cardmarket-prijslijst.

    python cardmarket_check.py            -> nieuwste 25 pagina's (~300 producten)
    python cardmarket_check.py --alles    -> de hele categorie (duurt ~5-10 minuten)

Resultaat: steals.csv (openen in Excel).
Steal = winkelprijs <= 85% van de LAAGSTE Cardmarket-prijs (alle landen, alle
staten; de trend telt niet). Controleer altijd de foto's en de prijs in NL/BE/DE.

Kaartkoppeling: TCGdex (github.com/tcgdex/cards-database, MIT-licentie).
"""
import csv
import json
import os
import re
import sys
import time

import requests

from monitor import HEADERS, parse_products  # hergebruikt je eigen scraper

SHOP_URL = "https://tcgjapan.nl/nl/13-losse-kaarten-psa-slabs?order=product.date_add.desc"
CM = "https://downloads.s3.cardmarket.com/productCatalog/"
HERE = os.path.dirname(os.path.abspath(__file__))

MAX_VAN_LAAGSTE = 0.85   # steal: winkelprijs <= 85% van de laagste Cardmarket-prijs


def cardmarket_file(path, max_age_hours=20):
    local = os.path.join(HERE, os.path.basename(path))
    if not os.path.exists(local) or time.time() - os.path.getmtime(local) > max_age_hours * 3600:
        r = requests.get(CM + path, timeout=120)
        r.raise_for_status()
        with open(local, "wb") as f:
            f.write(r.content)
    with open(local, encoding="utf-8") as f:
        return json.load(f)


def load_data():
    products = {p["idProduct"]: p["name"]
                for p in cardmarket_file("productList/products_singles_6.json")["products"]}
    prices = {p["idProduct"]: p for p in cardmarket_file("priceGuide/price_guide_6.json")["priceGuides"]}
    with open(os.path.join(HERE, "tcgdex_cardmarket_jp.json"), encoding="utf-8") as f:
        mapping = json.load(f)
    return products, prices, mapping


def shop_products(max_pages):
    seen = set()
    for page in range(1, max_pages + 1):
        url = SHOP_URL if page == 1 else f"{SHOP_URL}&page={page}"
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        new = [p for p in parse_products(r.text) if p["id"] not in seen]
        if not new:
            return
        for p in new:
            seen.add(p["id"])
            yield p
        if page % 10 == 0:
            print(f"  pagina {page}...")
        time.sleep(1)  # rustig aan voor de winkel


def euro(text):
    m = re.search(r"\d[\d.]*(,\d{1,2})?", text or "")
    return float(m.group(0).replace(".", "").replace(",", ".")) if m else None


def simple(s):
    return re.sub(r"[^a-z0-9]", "", s.lower().replace("é", "e"))


def match(name, mapping, products, prices):
    """Geeft (status, info). status: 'ok', 'slab' of 'onbekend'."""
    if re.match(r"\s*(PSA|CGC|BGS)\b", name, re.I):
        return "slab", None
    m = re.match(r"(.+?)\s*\(([A-Za-z0-9\-+]+) (\d{1,3})\)(.*)$", name)
    if not m:
        return "onbekend", None
    card, code, number, rest = m.groups()
    ids = mapping.get(f"{code.upper()}/{number.lstrip('0')}", [])
    who = simple(card.split(" - ")[0].replace("Reverse", ""))
    # controle: de naam op Cardmarket moet kloppen met de naam in de winkel
    ids = [i for i in ids if i in products and i in prices
           and (who.startswith(simple(products[i].split("[")[0]))
                or simple(products[i].split("[")[0]).startswith(who))]
    if not ids:
        return "onbekend", None
    reverse = "reverse" in name.lower()
    options = []
    for i in ids:
        p = prices[i]
        suffix = "-holo" if reverse else ""
        low, trend = p.get("low" + suffix), p.get("trend" + suffix)
        if low and trend:
            options.append((low, trend, i))
    if not options:
        return "onbekend", None
    low, trend, pid = min(options)  # bij meerdere varianten: voorzichtig, de goedkoopste
    unsure = len(options) > 1 or bool(re.search(r"reverse|ball|stamp", name, re.I))
    return "ok", {"low": low, "trend": trend, "cm": products[pid], "id": pid, "unsure": unsure}


def verdict(price, info):
    # Alleen de laagste prijs telt, niet de trend. De prijslijst geeft de laagste
    # van alle landen; die in NL/BE/DE is nooit lager, dus dit is de strenge kant.
    return "STERK" if price <= info["low"] * MAX_VAN_LAAGSTE else None


def let_op(info):
    return "variant controleren" if info["unsure"] else ""


def main():
    max_pages = 1000 if "--alles" in sys.argv else 25
    print("Cardmarket-prijslijst ophalen...")
    products, prices, mapping = load_data()

    print("Winkel ophalen...")
    hits, unknown, total, matched, slabs = [], [], 0, 0, 0
    alles = []
    for p in shop_products(max_pages):
        total += 1
        price = euro(p["price"])
        status, info = match(p["name"], mapping, products, prices)
        if status == "slab":
            slabs += 1
        elif status == "onbekend" or price is None:
            unknown.append((p["name"], price, p["url"]))
        else:
            matched += 1
            alles.append([p["name"], price, info["low"], info["trend"], info["id"], info["unsure"], p["url"]])
            v = verdict(price, info)
            if v:
                hits.append([v, p["name"], price, info["low"], info["trend"],
                             round(info["low"] - price, 2),
                             let_op(info), info["cm"], p["url"]])

    with open(os.path.join(HERE, "vergeleken.json"), "w", encoding="utf-8") as f:
        json.dump(alles, f)
    hits.sort(key=lambda h: -h[5])
    nl = lambda v: str(v).replace(".", ",") if isinstance(v, float) else v
    with open(os.path.join(HERE, "steals.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["oordeel", "kaart", "winkel", "cm_laagste", "cm_trend", "onder_laagste",
                    "let_op", "cardmarket_naam", "link"])
        w.writerows([[nl(c) for c in h] for h in hits])
    with open(os.path.join(HERE, "niet_gekoppeld.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["kaart", "winkel", "link"])
        w.writerows([[nl(c) for c in u] for u in unknown])

    print(f"\n{total} producten: {matched} vergeleken, {len(unknown)} niet gekoppeld, {slabs} slabs overgeslagen")
    print(f"{len(hits)} mogelijke steals (zie steals.csv)")
    for h in hits[:15]:
        print(f"  {h[0]:8} {h[1]} | winkel {h[2]:.2f} | laagste {h[3]:.2f} | trend {h[4]:.2f}")


if __name__ == "__main__":
    main()
