from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass

import aiohttp

from .models import Address, AdditionalInfo, YesOrNo, Rdi
from .utils import retry_async
from .config import SmartyConfig


# All comments are in English per user's preference.

SMARTY_ENDPOINT = "https://us-street.api.smarty.com/street-address"


def _clean_address_for_retry(address: Address) -> Address:
    """Remove unit information from address line1 for retry attempts."""
    import re

    # Remove patterns like "Unit #123", "#Unit", "Unit A", etc.
    cleaned_line1 = re.sub(
        r"\s*(?:Unit\s*)?#[^,\s]*", "", address.line1, flags=re.IGNORECASE
    )
    cleaned_line1 = re.sub(
        r"\s*Unit\s+[A-Za-z0-9]+", "", cleaned_line1, flags=re.IGNORECASE
    )
    cleaned_line1 = cleaned_line1.strip()

    return Address(
        line1=cleaned_line1,
        city=address.city,
        state=address.state,
        zip=address.zip,
        zip4=address.zip4,
    )


@dataclass(slots=True)
class _ClientState:
    """Simple in-memory budget tracker for trial accounts."""

    lookups: int = 0
    is_quota_exhausted: bool = False

    def exceeded(self) -> bool:
        return self.lookups > 1000 or self.is_quota_exhausted

    def mark_quota_exhausted(self) -> None:
        """Mark this client as quota exhausted."""
        self.is_quota_exhausted = True


class _SmartyClient:
    """Thin HTTP client for Smarty US Street API (no external SDK)."""

    def __init__(self, auth_id: str, auth_token: str, session: aiohttp.ClientSession):
        self._auth_id = auth_id
        self._auth_token = auth_token
        self._session = session

    async def inquire_address(self, address: Address) -> tuple[AdditionalInfo, bool]:
        """Return (info, is_retry_result) where is_retry_result indicates if fallback address was used."""

        async def _call_with_address(addr: Address) -> AdditionalInfo:
            params = {
                "auth-id": self._auth_id,
                "auth-token": self._auth_token,
                "street": addr.line1,
                "city": addr.city,
                "state": addr.state,
                "zipcode": addr.full_zip(),
                "candidates": "1",
                "match": "enhanced",
            }
            async with self._session.get(SMARTY_ENDPOINT, params=params) as resp:
                if resp.status == 402:  # Payment required - quota exhausted
                    raise RuntimeError("QUOTA_EXHAUSTED")
                elif resp.status == 429:  # Too many requests - rate limit
                    raise RuntimeError("RATE_LIMITED")
                resp.raise_for_status()
                data = await resp.json(content_type=None)
                if not isinstance(data, list) or not data:
                    raise RuntimeError("no response from Smarty")
                cand = data[0]
                try:
                    # Handle missing dpv_cmra field by defaulting to empty string
                    cmra_value = cand["analysis"].get("dpv_cmra", "") or ""
                    cmra = YesOrNo.parse(cmra_value)
                except Exception as e:
                    raise RuntimeError(f"failed to parse CMRA: {cand}") from e
                try:
                    rdi = Rdi.parse(cand["metadata"].get("rdi", ""))
                except Exception as e:
                    raise RuntimeError(f"failed to parse RDI: {cand}") from e
                return AdditionalInfo(cmra=cmra, rdi=rdi)

        # First try with original address
        try:
            info = await retry_async(lambda: _call_with_address(address), retries=3)
            return info, False
        except Exception as e:
            # If original address fails, try with cleaned address (remove unit info)
            cleaned_address = _clean_address_for_retry(address)
            if cleaned_address.line1 != address.line1:
                try:
                    info = await retry_async(
                        lambda: _call_with_address(cleaned_address), retries=3
                    )
                    return info, True
                except Exception:
                    # If both attempts fail, re-raise the original exception
                    raise e
            else:
                # If cleaning didn't change the address, just re-raise
                raise e


class SmartyClientProxy:
    """Multi-account proxy to rotate across free-tier usage limits."""

    def __init__(self, clients: list[_SmartyClient]) -> None:
        self._clients = clients
        self._state: list[_ClientState] = [_ClientState() for _ in clients]
        self._lock = asyncio.Lock()

    @classmethod
    def from_env(cls, session: aiohttp.ClientSession) -> "SmartyClientProxy":
        # Support both CREDENTIALS and SMARTY_CREDENTIALS env vars
        raw = os.getenv("SMARTY_CREDENTIALS") or os.getenv("CREDENTIALS")
        if not raw:
            raise RuntimeError(
                "SMARTY_CREDENTIALS or CREDENTIALS environment variable must be set: 'ID=TOKEN[,ID=TOKEN]...'"
            )
        pairs = []
        for pair in raw.split(","):
            if "=" not in pair:
                raise RuntimeError(f"Invalid credentials pair: {pair}")
            i, s = pair.split("=", 1)
            pairs.append((i.strip(), s.strip()))
        clients = [_SmartyClient(i, s, session) for i, s in pairs]
        return cls(clients)

    @classmethod
    def from_config(
        cls, session: aiohttp.ClientSession, config: "SmartyConfig"
    ) -> "SmartyClientProxy":
        """Create SmartyClientProxy from config object, with fallback to environment."""
        credentials = config.credentials

        # Fallback to environment if config doesn't have credentials
        if not credentials:
            credentials = (
                os.getenv("SMARTY_CREDENTIALS") or os.getenv("CREDENTIALS") or ""
            )

        if not credentials:
            raise RuntimeError(
                "No Smarty credentials found. Set credentials in config file or CREDENTIALS environment variable: 'ID=TOKEN[,ID=TOKEN]...'"
            )

        pairs = []
        for pair in credentials.split(","):
            if "=" not in pair:
                raise RuntimeError(f"Invalid credentials pair: {pair}")
            i, s = pair.split("=", 1)
            pairs.append((i.strip(), s.strip()))
        clients = [_SmartyClient(i, s, session) for i, s in pairs]
        return cls(clients)

    async def _next_client_idx(self) -> int:
        """Pick the first client that has not exceeded quota."""
        async with self._lock:
            for idx, st in enumerate(self._state):
                if not st.exceeded():
                    st.lookups += 1
                    return idx
            raise RuntimeError("ALL_CLIENTS_EXHAUSTED")

    async def _mark_client_exhausted(self, idx: int) -> None:
        """Mark a specific client as quota exhausted."""
        async with self._lock:
            if idx < len(self._state):
                self._state[idx].mark_quota_exhausted()

    async def inquire_address(self, address: Address) -> tuple[AdditionalInfo, bool]:
        """Return (info, is_retry_result) where is_retry_result indicates if fallback address was used."""
        idx = None
        try:
            idx = await self._next_client_idx()
            return await self._clients[idx].inquire_address(address)
        except Exception as e:
            error_msg = str(e)
            # If a specific client fails, mark it and try next client
            if idx is not None and (
                "QUOTA_EXHAUSTED" in error_msg or "RATE_LIMITED" in error_msg
            ):
                await self._mark_client_exhausted(idx)
                # Try to find another available client
                try:
                    next_idx = await self._next_client_idx()
                    return await self._clients[next_idx].inquire_address(address)
                except RuntimeError as retry_e:
                    if "ALL_CLIENTS_EXHAUSTED" in str(retry_e):
                        raise RuntimeError("ALL_CLIENTS_EXHAUSTED")
                    else:
                        raise retry_e
            # For other errors (network, auth, etc.), also try next client if available
            elif idx is not None and len(self._clients) > 1:
                # Mark current client as exhausted for temporary issues
                await self._mark_client_exhausted(idx)
                try:
                    next_idx = await self._next_client_idx()
                    return await self._clients[next_idx].inquire_address(address)
                except RuntimeError as retry_e:
                    if "ALL_CLIENTS_EXHAUSTED" in str(retry_e):
                        # If all clients are exhausted, re-raise original error
                        raise e
                    else:
                        raise retry_e
            raise e
