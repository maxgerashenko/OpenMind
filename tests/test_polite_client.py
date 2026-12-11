import asyncio

import httpx
import pytest

from openmind.discovery import base
from openmind.discovery.base import PoliteClient


def _client(delay, jitter=0.0):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    return PoliteClient(transport=transport, delay=delay, jitter=jitter)


@pytest.mark.asyncio
async def test_same_host_requests_are_spaced(monkeypatch):
    waits = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds):
        waits.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(base.asyncio, "sleep", fake_sleep)
    async with _client(delay=1.0) as client:
        await client.get("https://a.example/1")
        await client.get("https://a.example/2")
        await client.get("https://a.example/3")
    assert len(waits) == 2
    # Sleep is faked, so no real time passes: the 2nd request waits 1 s and the 3rd waits 2 s.
    assert 0.9 < waits[0] <= 1.0
    assert 1.9 < waits[1] <= 2.0


@pytest.mark.asyncio
async def test_different_hosts_do_not_wait(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(base.asyncio, "sleep", fake_sleep)
    async with _client(delay=1.0) as client:
        await client.get("https://a.example/1")
        await client.get("https://b.example/1")
    assert waits == []


@pytest.mark.asyncio
async def test_delay_zero_turns_it_off(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(base.asyncio, "sleep", fake_sleep)
    async with _client(delay=0) as client:
        await client.get("https://a.example/1")
        await client.get("https://a.example/2")
    assert waits == []
