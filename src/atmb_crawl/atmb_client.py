import asyncio
import logging
from typing import Iterable
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup

from .models import Address, Mailbox


# All comments are in English per user's preference.

BASE_URL = "https://www.anytimemailbox.com"
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
US_HOME_PAGE_URL = "/l/usa"


class ATMBClient:
    """HTTP client for ATMB pages."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    async def fetch_page(self, url_path: str) -> str:
        """Fetch page content by absolute or relative path with retries."""
        url = url_path if url_path.startswith("http") else urljoin(BASE_URL, url_path)
        async with self._session.get(url) as resp:
            resp.raise_for_status()
            text_content: str = await resp.text()
            return text_content


async def parse_country_page(html: str) -> list[tuple[str, str]]:
    """Parse US page, returning list of (state_url, state_name) for US states only."""
    # Prefer robust HTML parsing via CSS selector instead of regex.
    soup = BeautifulSoup(html, "lxml")
    states: list[tuple[str, str]] = []
    all_links = []  # For debugging

    for a in soup.select("a.theme-simple-link"):
        href = a.get("href")
        name = a.text.strip()
        if href and name:
            all_links.append((href, name))

        # Only include URLs that are US states (must start with /l/usa/ and have exactly one more path segment)
        if href and name and href.startswith("/l/usa/") and href != "/l/usa":
            # Further filter: US states should have format /l/usa/state-name (only 3 path segments)
            path_parts = href.split("/")
            if len(path_parts) == 4 and path_parts[1] == "l" and path_parts[2] == "usa":
                states.append((href, name))

    if not states:
        raise RuntimeError("No US states found, page structure might be changed")

    # Log the found states for debugging
    import logging

    logger = logging.getLogger("atmb")
    logger.info(f"Total links found: {len(all_links)}")
    logger.info(f"Sample links: {all_links[:10]}")
    logger.info(f"Found {len(states)} US states: {[name for _, name in states[:5]]}")
    return states


async def parse_state_page(html: str) -> list[dict]:
    """Parse state page to a list of location dicts."""
    soup = BeautifulSoup(html, "lxml")
    items = []
    for loc in soup.select("div.theme-location-item"):
        title_tag = loc.select_one("h3.t-title")
        price_tag = loc.select_one("div.t-price")
        addr_tag = loc.select_one("div.t-addr")
        plan_tag = loc.select_one("a.gt-plan")
        if not all([title_tag, price_tag, addr_tag, plan_tag]):
            # Skip malformed item but keep logging for diagnosis.
            logging.getLogger("atmb").error("Malformed location block: %s", loc)
            continue
        title = title_tag.get_text("", strip=True)
        price_text = price_tag.get_text("", strip=True)
        addr_html = addr_tag.decode_contents()
        # Handle both <br> and <br/> tags
        parts = [
            p.strip()
            for p in addr_html.replace("<br/>", "<br>").split("<br>")
            if p.strip()
        ]
        if len(parts) < 2:
            logging.getLogger("atmb").error(f"Address malformed: {addr_html}")
            continue
        line1, line2 = parts[0], parts[1]
        link = plan_tag.get("href")
        if not link:
            logging.getLogger("atmb").error("Plan link missing")
            continue
        items.append(
            {
                "name": title,
                "line1": line1,
                "line2": line2,
                "price_raw": price_text,
                "plan_link": urljoin(BASE_URL, link),
            }
        )
    return items


def _parse_city(line2: str) -> str | None:
    """Extract city from 'City, ST ZIP'."""
    if "," not in line2:
        return None
    return line2.split(",", 1)[0].strip()


def _parse_state(line2: str) -> str | None:
    """Extract state from 'City, ST ZIP'."""
    if "," not in line2:
        return None
    tail = line2.split(",", 1)[1].strip()
    return tail.split(" ", 1)[0].strip() if tail else None


def _parse_zip(line2: str) -> tuple[str, str | None] | None:
    """Extract (zip, zip4?) from 'City, ST ZIP[-ZIP4]'."""
    if "," not in line2:
        return None
    tail = line2.split(",", 1)[1].strip()
    parts = tail.split()
    if len(parts) < 2:
        return None
    zip_part = parts[1]
    if "-" in zip_part:
        z, z4 = zip_part.split("-", 1)
        return z, z4
    return zip_part, None


def _normalize_price(price_text: str) -> str:
    """Normalize price string similar to Rust version."""
    return price_text.replace("Starting from", "").replace(" ", "")


async def to_mailboxes(items: Iterable[dict]) -> list[Mailbox]:
    """Convert parsed items to Mailbox list."""
    out: list[Mailbox] = []
    for it in items:
        city = _parse_city(it["line2"])
        state = _parse_state(it["line2"])
        zip_info = _parse_zip(it["line2"])
        if not (city and state and zip_info):
            logging.getLogger("atmb").error(f"Failed to parse city/state/zip for: {it}")
            continue
        zip_code, zip4 = zip_info
        addr = Address(
            line1=it["line1"],
            city=city,
            state=state,
            zip=zip_code,
            zip4=zip4,
        )
        out.append(
            Mailbox(
                name=it["name"],
                address=addr,
                link=it["plan_link"],
                price=_normalize_price(it["price_raw"]),
            )
        )
    return out


async def parse_detail_page(html: str) -> tuple[str, str | None]:
    """Parse location detail to get line1 and optional line2."""
    soup = BeautifulSoup(html, "lxml")
    container = soup.select_one("div.t-sec1 div.t-text")
    if not container:
        raise RuntimeError("Detail address container not found")
    lines = [d.get_text("", strip=True) for d in container.select("div")]
    lines = [s for s in lines if s]  # remove empties

    # Mirror the Rust branch behavior as best-effort.
    match len(lines):
        case 4 | 7:
            line2 = None
        case 5:
            line2 = lines[2]
        case 6:
            line2 = f"{lines[2]} {lines[3]}"
        case _:
            raise RuntimeError(
                f"Unexpected address line count: {len(lines)} -> {lines}"
            )
    line1 = lines[1]
    return line1, line2


async def enrich_mailboxes_with_detail(
    client: ATMBClient,
    mailboxes: list[Mailbox],
    concurrency: int = 10,
    delay_ms: int = 0,
) -> list[Mailbox]:
    """Visit each mailbox's detail page to fill address.line1 with street + unit."""
    sem = asyncio.Semaphore(concurrency)
    log = logging.getLogger("atmb")

    async def worker(mb: Mailbox) -> Mailbox | None:
        async with sem:
            try:
                if delay_ms > 0:
                    await asyncio.sleep(delay_ms / 1000.0)
                log.info(f"Fetching detail: {mb.name}")
                html = await client.fetch_page(mb.link)
                line1, line2 = await parse_detail_page(html)
                # Concatenate line1 + line2 if present
                street = f"{line1} {line2}".strip() if line2 else line1
                return Mailbox(
                    name=mb.name,
                    link=mb.link,
                    price=mb.price,
                    address=type(mb.address)(
                        line1=street,
                        city=mb.address.city,
                        state=mb.address.state,
                        zip=mb.address.zip,
                        zip4=mb.address.zip4,
                    ),
                )
            except Exception as e:
                log.error(f"Detail fetch failed for {mb.name}: {e}")
                return None

    results = await asyncio.gather(*(worker(m) for m in mailboxes))
    ok = [r for r in results if r is not None]
    errs = len(results) - len(ok)
    if errs:
        raise RuntimeError(f"{errs} mailbox detail pages failed")
    return ok


async def crawl_all(
    session: aiohttp.ClientSession,
    state_concurrency: int = 5,
    detail_concurrency: int = 10,
    states: list[str] | None = None,
    max_mailboxes: int | None = None,
    delay_ms: int = 0,
) -> list[Mailbox]:
    """High-level crawl orchestrator similar to Rust ATMBCrawl."""
    client = ATMBClient(session)
    logging.getLogger("atmb").info(f"Fetching US page: {US_HOME_PAGE_URL}")
    country_html = await client.fetch_page(US_HOME_PAGE_URL)
    all_states = await parse_country_page(country_html)

    # Filter states if specified
    if states is not None:
        # Convert states list to set for faster lookup
        target_states = {state.upper().strip() for state in states}
        filtered_states = [
            (url, name)
            for url, name in all_states
            if any(target_state in name.upper() for target_state in target_states)
        ]
        if not filtered_states:
            logging.getLogger("atmb").warning(f"No states found matching: {states}")
        all_states = filtered_states

    sem = asyncio.Semaphore(state_concurrency)
    log = logging.getLogger("atmb")

    async def fetch_state(url: str) -> list[Mailbox]:
        async with sem:
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)
            log.info(f"Fetching state page: {url}")
            html = await client.fetch_page(url)
            items = await parse_state_page(html)
            mailboxes = await to_mailboxes(items)

            # Limit mailboxes per state if specified
            if max_mailboxes is not None and len(mailboxes) > max_mailboxes:
                log.info(
                    f"Limiting state mailboxes to {max_mailboxes} (was {len(mailboxes)})"
                )
                mailboxes = mailboxes[:max_mailboxes]

            return mailboxes

    state_mailboxes_lists = await asyncio.gather(
        *(fetch_state(u) for u, _ in all_states)
    )
    mailboxes = [m for lst in state_mailboxes_lists for m in lst]

    # Enrich each mailbox by visiting its detail page
    mailboxes = await enrich_mailboxes_with_detail(
        client, mailboxes, concurrency=detail_concurrency, delay_ms=delay_ms
    )
    return mailboxes
