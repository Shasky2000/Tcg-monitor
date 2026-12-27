"""
TCG Japan NL - kaarten monitor
--------------------------------
Controleert periodiek of er nieuwe producten op de pagina('s) staan en
stuurt een bericht naar Discord (via webhook) als er iets nieuws is.
Meldt ook wanneer een kaart die eerder gezien is, uitverkocht/verdwenen is.

Installatie (eenmalig):
    pip install requests beautifulsoup4

Gebruik:
    python monitor.py            -> normale run (stuurt naar Discord)
    python monitor.py --debug    -> laat zien wat het script vindt, stuurt NIETS naar Discord
    python monitor.py --reset    -> vergeet alle eerder geziene producten (volgende run = alles "nieuw")
"""

import json
import re
import sys
import os
import time
import logging
import requests
from bs4 import BeautifulSoup

# ============================================================
# CONFIG - pas dit aan
# ============================================================

# Alle pagina's die we in de gaten houden. Voeg hier gerust meer categorieën toe.
# "color" is de kleur van de Discord-embed voor die bron (hex als 0xRRGGBB).
SOURCES = [
    {
        "name": "Losse Kaarten & PSA Slabs",
        "url": "https://tcgjapan.nl/nl/13-losse-kaarten-psa-slabs?order=product.date_add.desc",
        "color": 0xE91E63,  # roze
    },
    {
        "name": "Pallet Town Discord Exclusive Deals",
        "url": "https://tcgjapan.nl/nl/55-pallet-town-discord-exclusive-deals?order=product.date_add.desc",
        "color": 0xFFD700,  # goud
    },
]

DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")

# Jouw Discord User ID (een lang nummer, geen gebruikersnaam) - laat leeg ("") om niet te pingen.
# Hoe te vinden: Discord instellingen > Geavanceerd > Ontwikkelaarsmodus aan,
# dan rechtermuisklik op je naam > "ID kopiëren".
DISCORD_USER_ID = os.environ.get("DISCORD_USER_ID", "")

# Ook een melding sturen als een eerder geziene kaart weer verdwenen/uitverkocht is?
NOTIFY_SOLD_OUT = True
SOLD_OUT_COLOR = 0x808080  # grijs

# Hoeveel pagina's van de resultatenlijst we per run ophalen (elke pagina = ~12 producten).
# 5 pagina's = laatste ~60 producten per bron gecontroleerd.
MAX_PAGES = 5

# Meer "uitverkocht" dan dit in 1 run is vrijwel zeker een fout, geen verkoop.
MAX_SOLD_OUT = 25

# Pauze (in seconden) tussen Discord-berichten, om de rate limit van Discord
# (~5 berichten per 2 seconden per webhook) niet te raken.
DISCORD_SEND_DELAY = 1.2

# Bestanden - staan in dezelfde map als dit script.
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(SCRIPT_DIR, "seen_products.json")
LOG_FILE = os.path.join(SCRIPT_DIR, "monitor.log")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "nl-NL,nl;q=0.9,en;q=0.8",
}

# ============================================================
# Logging - schrijft naar monitor.log EN naar het scherm
# ============================================================

logger = logging.getLogger("tcg_monitor")
logger.setLevel(logging.INFO)

_file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
_file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
logger.addHandler(_file_handler)

_console_handler = None
if sys.stdout is not None:
    _console_handler = logging.StreamHandler()
    _console_handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_console_handler)


# ============================================================
# Scraping
# ============================================================

def fetch_html(url: str) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.text


def fetch_products_from_page(source_url: str, page_num: int):
    """Haalt 1 pagina van de resultatenlijst op en parsed de producten."""
    separator = "&" if "?" in source_url else "?"
    url = source_url if page_num == 1 else f"{source_url}{separator}page={page_num}"
    html = fetch_html(url)
    return parse_products(html)


def fetch_all_products_for_source(source: dict, max_pages: int = 5):
    """
    Haalt meerdere pagina's op voor 1 bron/categorie en voegt ze samen.
    Stopt zodra een pagina geen (nieuwe) producten meer oplevert, of bij max_pages.

    Retourneert (products, complete) waarbij `complete` aangeeft of we de HELE
    lijst hebben gezien (True, laatste pagina had < 12 producten) of dat we
    gestopt zijn omdat max_pages bereikt is (False, er kunnen dus nog meer/oudere
    producten bestaan die we niet gecontroleerd hebben). Dit is belangrijk voor
    de "uitverkocht"-detectie: we willen een kaart niet onterecht als verkocht
    markeren puur omdat hij buiten ons opgehaalde venster valt.
    """
    all_products = []
    seen_ids_this_run = set()
    complete = False

    for page_num in range(1, max_pages + 1):
        products = fetch_products_from_page(source["url"], page_num)
        if not products:
            # Lege pagina = winkel gaf niets terug (blokkade/onderhoud), NIET "alles verkocht".
            logger.warning(f"{source['name']}: pagina {page_num} gaf geen producten.")
            break

        new_on_this_page = [p for p in products if p["id"] not in seen_ids_this_run]
        if not new_on_this_page:
            complete = True
            break

        for p in new_on_this_page:
            p["source_name"] = source["name"]
            p["source_url"] = source["url"]
            p["source_color"] = source.get("color", 0xE91E63)
        all_products.extend(new_on_this_page)
        seen_ids_this_run.update(p["id"] for p in new_on_this_page)

        if len(products) < 12:
            complete = True
            break

    return all_products, complete


def fetch_all_products(max_pages: int = 5):
    """
    Haalt producten op voor alle bronnen in SOURCES.
    Retourneert (products, complete_sources) waarbij complete_sources een set
    is van bronnamen waarvoor we de volledige lijst gezien hebben (zie hierboven).
    """
    all_products = []
    complete_sources = set()
    for source in SOURCES:
        products, complete = fetch_all_products_for_source(source, max_pages=max_pages)
        all_products.extend(products)
        if complete:
            complete_sources.add(source["name"])
    return all_products, complete_sources


def parse_products(html: str):
    """
    Probeert producten uit de paginacode te halen. PrestaShop-winkels
    (waar deze site op lijkt te draaien) gebruiken meestal iets als:

        <article class="product-miniature" data-id-product="123">
            <a class="product-thumbnail" href="..." title="Volledige naam">
                <img ... alt="Naam (kan afgekapt zijn)" data-src="..." src="data:...">
            </a>
            <h2 class="product-title"><a href="..." title="Volledige naam">Naam</a></h2>
            <span class="price">€ 12,34</span>
        </article>
    """
    soup = BeautifulSoup(html, "html.parser")

    candidates = soup.select(
        "article.product-miniature, "
        "div.product-miniature, "
        "li.product, "
        "div.js-product-miniature"
    )

    products = []
    for card in candidates:
        pid = card.get("data-id-product")

        link_tag = card.select_one("a.product-thumbnail, a.thumbnail, h2 a, h3 a, a[href]")
        url = link_tag.get("href") if link_tag else None

        # Verzamel kandidaat-namen uit verschillende plekken, kies de langste
        # (title-attributen zijn meestal de volledige, niet-afgekapte naam).
        name_candidates = []

        title_link = card.select_one("h2.product-title a, h3.product-title a, .product-title a")
        if title_link:
            if title_link.get("title"):
                name_candidates.append(title_link["title"].strip())
            text = title_link.get_text(strip=True)
            if text:
                name_candidates.append(text)

        for a in card.select("a[title]"):
            if a.get("title"):
                name_candidates.append(a["title"].strip())

        img_tag = card.select_one("img")
        if img_tag and img_tag.get("alt"):
            name_candidates.append(img_tag["alt"].strip())

        name_candidates = [n for n in name_candidates if n]
        name = max(name_candidates, key=len) if name_candidates else None

        # Prijs: breed zoeken, dan een €-bedrag eruit halen
        price = None
        price_tag = card.select_one(
            ".price, span.price, .product-price, .price-container, [class*='price']"
        )
        if price_tag:
            price_text = price_tag.get_text(strip=True)
            match = re.search(r"€\s?[\d.,]+", price_text)
            price = match.group(0) if match else (price_text or None)

        # Afbeelding: site gebruikt lazy-loading, dus "data-src" heeft de
        # echte afbeelding; "src" is vaak een data:-placeholder.
        image = None
        if img_tag:
            candidate_image = img_tag.get("data-src") or img_tag.get("src")
            if candidate_image and candidate_image.startswith("http"):
                image = candidate_image

        if not pid:
            pid = url

        if pid and (name or url):
            products.append({
                "id": str(pid),
                "name": name or "(naam onbekend)",
                "url": url,
                "price": price,
                "image": image,
            })

    return products


# ============================================================
# Opslag van al geziene producten
# ============================================================

def load_seen() -> dict:
    """
    Retourneert een dict: {product_id: {"name":..., "url":..., "source_name":..., "source_color":...}}
    Ondersteunt ook het oude formaat (simpele lijst van ID's) voor compatibiliteit.
    """
    if not os.path.exists(DATA_FILE):
        return {}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return {}

    if isinstance(data, list):
        # oud formaat: alleen ID's, geen extra info beschikbaar
        return {pid: {} for pid in data}
    return data


def save_seen(seen: dict):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=2)


# ============================================================
# Discord
# ============================================================

def send_discord_message(product: dict, sold_out: bool = False):
    color = SOLD_OUT_COLOR if sold_out else product.get("source_color", 0xE91E63)

    embed = {
        "title": product["name"],
        "url": product.get("url"),
        "color": color,
        "fields": [],
    }
    if product.get("price"):
        embed["fields"].append({"name": "Prijs", "value": product["price"], "inline": True})
    if product.get("source_name"):
        source_link = f"[{product['source_name']}]({product.get('source_url', '')})"
        embed["fields"].append({"name": "Categorie", "value": source_link, "inline": True})
    if product.get("image") and product["image"].startswith("http"):
        embed["image"] = {"url": product["image"]}

    if sold_out:
        content = f"❌ Uitverkocht/verdwenen: **{product['name']}**"
        allowed_mentions = {"parse": []}
    else:
        mention = f"<@{DISCORD_USER_ID}>" if DISCORD_USER_ID else ""
        content = f"{mention} 🆕 Nieuwe kaart: **{product['name']}**".strip()
        allowed_mentions = {"parse": ["users"]}

    payload = {
        "content": content,
        "embeds": [embed],
        "allowed_mentions": allowed_mentions,
    }

    resp = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=15)
    if resp.status_code >= 300:
        logger.warning(f"Discord gaf status {resp.status_code}: {resp.text}")
    time.sleep(DISCORD_SEND_DELAY)


# ============================================================
# Main
# ============================================================

def main():
    debug = "--debug" in sys.argv
    reset = "--reset" in sys.argv

    if reset:
        save_seen({})
        logger.info("Onthouden producten gewist. Volgende run wordt alles als 'nieuw' gezien.")
        return

    logger.info("=== Start check ===")

    try:
        products, complete_sources = fetch_all_products(max_pages=MAX_PAGES)
    except requests.RequestException as e:
        logger.error(f"Kon de pagina('s) niet ophalen: {e}")
        return

    if debug:
        logger.info(f"Gevonden producten: {len(products)}")
        for p in products:
            src = p.get("source_name", "?")
            logger.info(f"  - [{p['id']}] ({src}) {p['name']} | {p['price']} | {p['url']}")
        if not products:
            logger.info("Geen producten gevonden. De site-structuur wijkt af van verwacht -")
            logger.info("stuur de HTML rond een productkaart door zodat de selectors aangepast kunnen worden.")
        logger.info(f"Volledig doorzocht (voor uitverkocht-detectie): {sorted(complete_sources) or 'geen'}")
        return

    seen = load_seen()
    current_ids = {p["id"] for p in products}

    first_run = len(seen) == 0
    new_products = [p for p in products if p["id"] not in seen]

    if new_products and not first_run:
        logger.info(f"{len(new_products)} nieuwe product(en) gevonden, versturen naar Discord...")
        for p in new_products:
            send_discord_message(p)
    elif first_run:
        logger.info(f"Eerste run: {len(products)} producten opgeslagen als bekend. "
                     f"Vanaf de volgende run krijg je meldingen bij nieuwe/verdwenen kaarten.")
    else:
        logger.info("Geen nieuwe producten.")

    # Uitverkocht/verdwenen-detectie: alleen voor bronnen waarvan we de HELE
    # lijst gezien hebben deze run (anders lopen we het risico kaarten die
    # gewoon verder terug in de lijst staan onterecht als verkocht te melden).
    if NOTIFY_SOLD_OUT and not first_run:
        sold_products = []
        for pid, info in seen.items():
            if pid in current_ids:
                continue
            source_name = info.get("source_name")
            if source_name in complete_sources:
                sold_products.append({"id": pid, **info})

        if len(sold_products) > MAX_SOLD_OUT:
            logger.warning(f"{len(sold_products)} tegelijk 'verdwenen': waarschijnlijk een ophaalfout, niets gemeld.")
            complete_sources = set()  # en niets uit het geheugen halen
        elif sold_products:
            logger.info(f"{len(sold_products)} product(en) niet meer gevonden (uitverkocht/verdwenen), melden...")
            for p in sold_products:
                send_discord_message(p, sold_out=True)

    # Nieuwe staat opslaan (met naam/url/bron/kleur erbij voor toekomstige uitverkocht-meldingen)
    new_seen = dict(seen)
    for pid in list(new_seen.keys()):
        if pid not in current_ids and seen[pid].get("source_name") in complete_sources:
            del new_seen[pid]  # verkocht/verdwenen -> uit de "bekend"-lijst

    for p in products:
        new_seen[p["id"]] = {
            "name": p["name"],
            "url": p.get("url"),
            "source_name": p.get("source_name"),
            "source_color": p.get("source_color"),
        }

    save_seen(new_seen)
    logger.info("=== Klaar ===")


if __name__ == "__main__":
    main()
