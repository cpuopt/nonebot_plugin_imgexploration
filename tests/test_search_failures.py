"""Offline regression checks for failures in the search engines."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from test_pillow_compat import image_bytes, module, search


@pytest.mark.parametrize("engine", ["saucenao", "ascii2d", "google", "yandex"])
def test_builders_propagate_request_timeout(search, monkeypatch, tmp_path, engine):
    monkeypatch.chdir(tmp_path)

    def timeout(request):
        raise httpx.ReadTimeout("fixture timeout", request=request)

    def client(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(timeout))

    monkeypatch.setattr(module, "Network", client)
    search._Imgexploration__imgopsUrl = "https://example.invalid/input.png"
    search._Imgexploration__google_cookies = SimpleNamespace(
        cookies=httpx.Cookies(), update=lambda headers: None,
    )

    async def run():
        async with client() as search.client:
            builder = getattr(search, f"_Imgexploration__{engine}_build_result")
            with pytest.raises(httpx.ReadTimeout, match="fixture timeout"):
                await builder()

    asyncio.run(run())


def stub_search(search, monkeypatch, outcomes):
    for name in ("getImgbytes", "uploadToImgops"):
        monkeypatch.setattr(search, f"_Imgexploration__{name}", AsyncMock())
    for engine, outcome in outcomes.items():
        builder = (
            AsyncMock(side_effect=outcome) if isinstance(outcome, BaseException)
            else AsyncMock(return_value=outcome)
        )
        monkeypatch.setattr(search, f"_Imgexploration__{engine}_build_result", builder)


def test_one_timeout_keeps_other_engines_results(search, monkeypatch):
    sauce_result = {"source": "saucenao", "url": "https://example.invalid/sauce"}
    yandex_result = {"source": "Yandex", "url": "https://example.invalid/yandex"}
    stub_search(search, monkeypatch, {
        "saucenao": [sauce_result], "ascii2d": [],
        "google": httpx.ReadTimeout("fixture timeout"), "yandex": [yandex_result],
    })
    draw = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(search, "_Imgexploration__draw", draw)
    emitted = []
    sink = module.logger.add(emitted.append, format="{level} {message}")
    try:
        asyncio.run(search.doSearch())
    finally:
        module.logger.remove(sink)

    result = search.getResultDict()
    assert result["info"] == [sauce_result, yandex_result]
    assert result["failed_sources"] == ["google"]
    draw.assert_awaited_once()
    assert any("WARNING google search failed: ReadTimeout" in line for line in emitted)
    assert not any("SUCCESS google" in line for line in emitted)


@pytest.mark.parametrize("fail", [False, True])
def test_empty_search_skips_image_and_tracks_failures(search, monkeypatch, fail):
    engines = ["saucenao", "ascii2d", "google", "yandex"]
    stub_search(search, monkeypatch, {
        engine: httpx.ReadTimeout("fixture timeout") if fail else []
        for engine in engines
    })
    draw = AsyncMock()
    monkeypatch.setattr(search, "_Imgexploration__draw", draw)

    asyncio.run(search.doSearch())

    assert search.getResultDict() == {
        "pic": None, "info": [], "failed_sources": engines if fail else [],
    }
    draw.assert_not_awaited()


def test_cancelled_engine_is_not_reported_as_empty(search, monkeypatch):
    stub_search(search, monkeypatch, {
        "saucenao": asyncio.CancelledError(), "ascii2d": [], "google": [], "yandex": [],
    })

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(search.doSearch())
