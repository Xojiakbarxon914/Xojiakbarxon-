"""ClaudePlanner so'rovi mahalliy soxta Messages API serveriga: SDK nima yuborishini va javobni o'qishini tekshiradi."""

from __future__ import annotations

import asyncio
import json

import anthropic
from aiohttp import web
from conftest import ROOT, fake_words

from bot.llm import ClaudeError, ClaudePlanner
from bot.templates import load_templates

PLAN = {
    "keep": [{"start": 0.2, "end": 3.1}], "hook_text": "Hook", "titles": [],
    "zooms": [{"start": 1.0, "end": 1.6, "scale": 1.15}], "subtitles": True, "music": True,
    "notes": "Pauzalar kesildi.",
}


async def _run(stop_reason: str = "end_turn", status: int = 200):
    seen: dict = {}

    async def handler(request: web.Request) -> web.Response:
        seen["path"] = request.path
        seen["headers"] = dict(request.headers)
        seen["body"] = await request.json()
        if status != 200:
            return web.json_response({"type": "error", "error": {"type": "api_error", "message": "x"}},
                                     status=status)
        return web.json_response({
            "id": "msg_1", "type": "message", "role": "assistant", "model": seen["body"]["model"],
            "content": [{"type": "text", "text": json.dumps(PLAN)}],
            "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 9000, "output_tokens": 3000, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0},
        })

    app = web.Application()
    app.router.add_post("/v1/messages", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    client = anthropic.AsyncAnthropic(api_key="test", base_url=f"http://127.0.0.1:{port}", max_retries=0,
                                      http_client=anthropic.DefaultAsyncHttpxClient(trust_env=False))
    tpl = load_templates(ROOT / "skills", ["reels-montaj"])["reels_montaj"]
    try:
        res = await ClaudePlanner("claude-opus-5-5", "medium", client).plan(
            tpl, 6.0, 1, fake_words("salom do'stlar"), "salom do'stlar")
        return res, seen, None
    except ClaudeError as e:
        return None, seen, e
    finally:
        await runner.cleanup()


def test_request_shape_and_parsed_plan():
    res, seen, err = asyncio.run(_run())
    assert err is None
    body = seen["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"]["effort"] == "medium"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "keep" in body["output_config"]["format"]["schema"]["properties"]
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["headers"].get("anthropic-beta", "")
    system = body["system"][0]
    assert system["cache_control"] == {"type": "ephemeral"}
    assert "<template_skill name=\"reels-montaj\">" in system["text"]
    assert "salom do'stlar" in body["messages"][0]["content"]
    assert res.plan.keep[0].end == 3.1 and res.plan.notes == "Pauzalar kesildi."
    assert abs(res.usd - (9000 * 4 + 3000 * 20) / 1e6) < 1e-9


def test_refusal_and_api_error_become_claude_error():
    _, _, err = asyncio.run(_run(stop_reason="refusal"))
    assert isinstance(err, ClaudeError)
    _, _, err = asyncio.run(_run(status=500))
    assert isinstance(err, ClaudeError)
