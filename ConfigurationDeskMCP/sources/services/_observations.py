"""Dispatch policy for bounded, non-mutating COM observations."""

from __future__ import annotations

from typing import Any, Callable

from configurationdesk_com_bridge import dispatch

from sources.config.settings import get_settings


async def dispatch_observation(fn: Callable[..., Any], *args: Any) -> Any:
    """Read COM state without reconnecting or launching ConfigurationDesk."""
    return await dispatch(
        fn,
        *args,
        timeout_ms=get_settings().com_observation_timeout_ms,
        reconnect=False,
    )
