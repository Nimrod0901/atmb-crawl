# ATMB Crawler

A Python-based crawler for AnyTimeMailbox addresses with Smarty API integration for address validation and CMRA filtering.

## Installation

### Using uv

1. Install [uv](https://docs.astral.sh/uv/):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Install dependencies:
   ```bash
   uv sync
   ```

3. Run with uv:
   ```bash
   uv run atmb-crawl
   ```

## Configuration

### 1. Create Configuration File

Create a configuration file `config.toml` in your project root:

```toml
[crawl]
# Performance settings (adjust based on your system and API limits)
state_concurrency = 4          # Number of states to crawl simultaneously
detail_concurrency = 8         # Concurrent requests for mailbox details
smarty_concurrency = 12        # Concurrent Smarty API lookups

# Crawling scope (uncomment to limit scope)
# states = ["california", "new-york"]     # Specific states only
# max_mailboxes = 100                     # Limit mailboxes per state (for testing)

# Network behavior
delay_ms = 50                  # Delay between requests (milliseconds)

# Output location
out = "result/mailboxes.csv"   # Where to save results
```

### 2. Set Up Smarty API Credentials

You have two options for providing your Smarty API credentials:

**Option A: Add to config file**
```toml
[smarty]
credentials = "YOUR_API_ID1=YOUR_API_TOKEN1,YOUR_API_ID2=YOUR_API_TOKEN2"
```

**Option B: Use environment variable**
```bash
export SMARTY_CREDENTIALS="YOUR_API_ID1=YOUR_API_TOKEN1,YOUR_API_ID2=YOUR_API_TOKEN2"
```

> **Note**: You need Smarty API credentials to validate addresses. Register at [Smarty](https://www.smarty.com/) to get your API ID and token.

## Usage

### Using uv

Run the crawler:
```bash
uv run atmb-crawl
```

Or with custom configuration:
```bash
uv run atmb-crawl --config config.toml --out result/mailboxes.csv
```

## API Keys

Register for Smarty API accounts and obtain API keys. Free accounts provide 1000 lookups. Since ATMB has over around 2000 US addresses, you'll need at least 2 accounts to complete the full crawl.

## Output

Results are saved to `result/mailboxes.csv` with the following columns:
- name: Mailbox location name
- street: Full street address
- city: City name
- state: State abbreviation
- zip: ZIP code
- price: Monthly price
- link: ATMB page URL
- rdi: Residential Delivery Indicator
- cmra: Commercial Mail Receiving Agency status

## Failover

The system automatically handles API key failures:
- Quota exhaustion detection
- Automatic switching to backup API keys
- Rate limit handling
- Network error recovery

## Inspiration

This project is inspired by [atmb-us-non-cmra](https://github.com/starccy/atmb-us-non-cmra), a Rust-based implementation of the same concept.

## License

MIT License
