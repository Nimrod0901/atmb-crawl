import asyncio
import logging

import aiohttp
import typer

from .atmb_client import (
    ATMBClient,
    parse_country_page,
    parse_state_page,
    to_mailboxes,
    enrich_mailboxes_with_detail,
)
from .config import load_config, CrawlConfig, SmartyConfig
from .io_csv import save_records, load_existing_records
from .models import Record, Mailbox
from .smarty import SmartyClientProxy


# All comments are in English per user's preference.


def _init_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(asctime)s %(message)s",
    )


def main(
    config: str = typer.Option(None, help="Path to config file (TOML format)"),
    out: str = typer.Option(None, help="Output CSV path"),
    state_concurrency: int = typer.Option(
        None, help="Concurrent fetches for state pages"
    ),
    detail_concurrency: int = typer.Option(
        None, help="Concurrent fetches for detail pages"
    ),
    smarty_concurrency: int = typer.Option(None, help="Concurrent Smarty lookups"),
    states: list[str] = typer.Option(
        None, help="Specific states to crawl (e.g., CA,NY,TX)"
    ),
    max_mailboxes: int = typer.Option(
        None, help="Maximum number of mailboxes per state"
    ),
    delay_ms: int = typer.Option(
        None, help="Delay in milliseconds between network requests"
    ),
) -> None:
    """Run the full pipeline: crawl ATMB pages, query Smarty, save CSV."""
    _init_logging()

    # Load configuration with priority: CLI args > config file > env vars > defaults
    app_config = load_config(config)

    # Override config with CLI arguments (if provided)
    final_config = app_config.crawl
    if out is not None:
        final_config.out = out
    if state_concurrency is not None:
        final_config.state_concurrency = state_concurrency
    if detail_concurrency is not None:
        final_config.detail_concurrency = detail_concurrency
    if smarty_concurrency is not None:
        final_config.smarty_concurrency = smarty_concurrency
    if states is not None:
        final_config.states = states
    if max_mailboxes is not None:
        final_config.max_mailboxes = max_mailboxes
    if delay_ms is not None:
        final_config.delay_ms = delay_ms

    asyncio.run(_run(final_config, app_config.smarty))


# Create a simple typer app for the script entry point
def app() -> None:
    """Entry point for atmb-crawl command."""
    typer.run(main)


async def crawl_and_process_pipeline(
    session: aiohttp.ClientSession,
    crawl_config: CrawlConfig,
    existing_records: list[Record],
    existing_addresses: set[str],
    proxy: SmartyClientProxy,
) -> None:
    """Pipeline processing: crawl states one by one and immediately process with Smarty API."""
    client = ATMBClient(session)

    # State name to abbreviation mapping
    STATE_NAME_TO_ABBR = {
        "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
        "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA",
        "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA",
        "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
        "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO",
        "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
        "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH",
        "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
        "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT",
        "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
        "District of Columbia": "DC"
    }

    # Get list of US states
    logging.info("Fetching US states list...")
    country_html = await client.fetch_page("/l/usa")
    all_states = await parse_country_page(country_html)

    # Filter states if specified
    if crawl_config.states is not None:
        target_states = {state.upper().strip() for state in crawl_config.states}
        filtered_states = [
            (url, name)
            for url, name in all_states
            if any(target_state in name.upper() for target_state in target_states)
        ]
        if not filtered_states:
            logging.warning(f"No states found matching: {crawl_config.states}")
        all_states = filtered_states

    logging.info(f"Processing {len(all_states)} states with pipeline approach")

    # Determine which states have been processed by checking existing records
    processed_states: dict[str, int] = {}
    for record in existing_records:
        state_abbr = record.state.upper()
        processed_states[state_abbr] = processed_states.get(state_abbr, 0) + 1

    # Categorize states by priority
    unprocessed_states = []  # States with no records (highest priority)
    low_count_states = []  # States with few records (medium priority)
    high_count_states = []  # States with many records (lowest priority)

    for state_url, state_name in all_states:
        # Convert state name to abbreviation for comparison with existing records
        state_abbr = STATE_NAME_TO_ABBR.get(state_name, state_name.upper())
        record_count = processed_states.get(state_abbr, 0)

        if record_count == 0:
            unprocessed_states.append((state_url, state_name, 0))
        elif record_count < 50:  # Threshold for "low count"
            low_count_states.append((state_url, state_name, record_count))
        else:
            high_count_states.append((state_url, state_name, record_count))

    # Sort by priority: unprocessed first, then by record count (ascending)
    unprocessed_states.sort(key=lambda x: x[1])  # Sort by state name for consistency
    low_count_states.sort(key=lambda x: x[2])  # Sort by record count
    high_count_states.sort(key=lambda x: x[2])  # Sort by record count

    # Combine in priority order
    remaining_states = unprocessed_states + low_count_states + high_count_states

    # Log the prioritization
    logging.info("State prioritization:")
    logging.info(
        f"  Unprocessed states ({len(unprocessed_states)}): {[name for _, name, _ in unprocessed_states[:5]]}"
    )
    logging.info(
        f"  Low count states ({len(low_count_states)}): {[f'{name}({count})' for _, name, count in low_count_states[:5]]}"
    )
    logging.info(
        f"  High count states ({len(high_count_states)}): {[f'{name}({count})' for _, name, count in high_count_states[:5]]}"
    )

    if not remaining_states:
        logging.info(
            "All states have been processed. Use specific state filter to reprocess."
        )
        final_records = existing_records
        save_records(final_records, crawl_config.out)
        logging.info("done")
        return

    logging.info(
        f"Found {len(remaining_states)} remaining states to process: {[name for _, name, _ in remaining_states[:5]]}"
    )

    # Process remaining states
    all_new_records: list[Record] = []
    quota_exhausted = False

    for state_idx, (state_url, state_name, record_count) in enumerate(remaining_states):
        if quota_exhausted:
            logging.warning("API quota exhausted, stopping state processing")
            break

        priority_type = (
            "unprocessed"
            if record_count == 0
            else ("low-count" if record_count < 50 else "high-count")
        )
        logging.info(
            f"Processing state {state_idx + 1}/{len(remaining_states)}: {state_name} ({priority_type}, {record_count} existing records)"
        )

        try:
            # Crawl this state's mailboxes
            if crawl_config.delay_ms > 0:
                await asyncio.sleep(crawl_config.delay_ms / 1000.0)

            state_html = await client.fetch_page(state_url)
            items = await parse_state_page(state_html)
            state_mailboxes = await to_mailboxes(items)

            # Limit mailboxes per state if specified
            if (
                crawl_config.max_mailboxes is not None
                and len(state_mailboxes) > crawl_config.max_mailboxes
            ):
                logging.info(
                    f"Limiting state mailboxes to {crawl_config.max_mailboxes} (was {len(state_mailboxes)})"
                )
                state_mailboxes = state_mailboxes[: crawl_config.max_mailboxes]

            # Enrich with detail pages
            state_mailboxes = await enrich_mailboxes_with_detail(
                client,
                state_mailboxes,
                concurrency=crawl_config.detail_concurrency,
                delay_ms=crawl_config.delay_ms,
            )

            logging.info(f"State {state_name}: got {len(state_mailboxes)} mailboxes")

            # Filter out already processed addresses
            def get_address_key(mailbox: Mailbox) -> str:
                addr = mailbox.address
                return f"{addr.line1}|{addr.city}|{addr.state}|{addr.full_zip()}"

            new_mailboxes = []
            for mb in state_mailboxes:
                if get_address_key(mb) not in existing_addresses:
                    new_mailboxes.append(mb)

            logging.info(
                f"State {state_name}: {len(new_mailboxes)} new mailboxes to query (skipping {len(state_mailboxes) - len(new_mailboxes)} existing)"
            )

            if not new_mailboxes:
                logging.info(
                    f"State {state_name}: no new mailboxes, skipping API queries"
                )
                continue

            # Process this state's mailboxes with Smarty API in batches
            state_records, state_quota_exhausted = await process_state_mailboxes(
                new_mailboxes, proxy, crawl_config, state_name
            )

            # Add state records and save immediately
            all_new_records.extend(state_records)
            current_total = existing_records + all_new_records

            logging.info(
                f"Intermediate save after state {state_name}: {len(current_total)} total records ({len(existing_records)} existing + {len(all_new_records)} new)"
            )
            save_records(current_total, crawl_config.out)

            # Update existing addresses set to avoid reprocessing
            for record in state_records:
                addr_key = f"{record.street}|{record.city}|{record.state}|{record.zip}"
                existing_addresses.add(addr_key)

            if state_quota_exhausted:
                quota_exhausted = True

        except Exception as e:
            logging.error(f"Failed to process state {state_name}: {e}")
            continue

    # Final save with all records
    final_records = existing_records + all_new_records
    logging.info(
        f"Pipeline complete: {len(final_records)} total records ({len(existing_records)} existing + {len(all_new_records)} new)"
    )
    save_records(final_records, crawl_config.out)

    if quota_exhausted:
        logging.warning("Processing stopped due to API quota exhaustion")
        logging.info("Run the crawler again later to continue with remaining states")

    logging.info("done")


async def process_state_mailboxes(
    mailboxes: list,
    proxy: SmartyClientProxy,
    crawl_config: CrawlConfig,
    state_name: str,
) -> tuple[list[Record], bool]:
    """Process a state's mailboxes with Smarty API. Returns (records, quota_exhausted)."""
    batch_size = 50
    state_records = []
    quota_exhausted = False

    for batch_start in range(0, len(mailboxes), batch_size):
        if quota_exhausted:
            break

        batch = mailboxes[batch_start : batch_start + batch_size]
        logging.info(
            f"State {state_name}: Processing batch {batch_start + 1}-{min(batch_start + batch_size, len(mailboxes))} of {len(mailboxes)} mailboxes"
        )

        sem = asyncio.Semaphore(crawl_config.smarty_concurrency)

        async def lookup(mb: Mailbox) -> tuple:
            async with sem:
                try:
                    if crawl_config.delay_ms > 0:
                        await asyncio.sleep(crawl_config.delay_ms / 1000.0)
                    info, is_retry_result = await proxy.inquire_address(mb.address)
                    return mb, info, is_retry_result, None
                except Exception as e:
                    error_msg = str(e)
                    if (
                        "ALL_CLIENTS_EXHAUSTED" in error_msg
                        or "QUOTA_EXHAUSTED" in error_msg
                    ):
                        return None, None, None, "QUOTA_EXHAUSTED"
                    else:
                        logging.error(
                            f"cannot inquire address info for [{mb.name}]: {e}"
                        )
                        return None, None, None, "ERROR"

        batch_results = await asyncio.gather(*(lookup(m) for m in batch))

        # Process batch results
        batch_records = []
        for result in batch_results:
            mb, info, is_retry_result, error = result
            if error == "QUOTA_EXHAUSTED":
                quota_exhausted = True
                break
            elif mb and info:
                record = Record.from_mailbox_and_info(mb, info, is_retry_result)
                batch_records.append(record)
                if is_retry_result:
                    logging.info(f"Used cleaned address for: {mb.name}")

        state_records.extend(batch_records)

        if quota_exhausted:
            logging.warning(
                f"State {state_name}: API quota exhausted after processing {len(state_records)} addresses"
            )
            break

    # Return state records and quota status
    if state_records:
        logging.info(f"State {state_name}: processed {len(state_records)} new records")

    return state_records, quota_exhausted


async def _run(crawl_config: CrawlConfig, smarty_config: SmartyConfig) -> None:
    timeout = aiohttp.ClientTimeout(total=60)
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
    }
    conn = aiohttp.TCPConnector(ssl=False, limit=100)
    async with aiohttp.ClientSession(
        timeout=timeout, headers=headers, connector=conn
    ) as session:
        # Load existing records to avoid duplicate queries
        existing_records, existing_addresses = load_existing_records(crawl_config.out)
        logging.info(f"loaded [{len(existing_records)}] existing records from CSV")

        # Initialize Smarty proxy early
        proxy = SmartyClientProxy.from_config(session, smarty_config)

        # Process states one by one with pipeline processing
        await crawl_and_process_pipeline(
            session, crawl_config, existing_records, existing_addresses, proxy
        )
