"""Offline tests for 1.11.0: the AI explainer, the big chart and break-even trades."""
from __future__ import annotations

import json

import pytest

import ai as AI
import features as F
from test_ai_phone import _engine


def test_break_even_is_neither_a_win_nor_a_loss():
    ts = [{"pl": -1.32, "pl_pct": -0.01}, {"pl": -418, "pl_pct": -2.4}, {"pl": 250, "pl_pct": 1.6}, {"pl": 2.0, "pl_pct": 0.1}]
    sc = F.scorecard(ts)
    assert (sc["wins"], sc["losses"], sc["even"], sc["count"]) == (1, 1, 2, 4)
    assert sc["win_rate"] == 50 and sc["total"] == round(-1.32 - 418 + 250 + 2, 2)


def test_explain_request_keeps_history_and_facts(monkeypatch):
    sent = {}

    def fake(method, url, **kw):
        sent.update(kw)
        return {"usage": {"input_tokens": 3000, "output_tokens": 90}, "content": [{"type": "text", "text": "LLY hit its moved-up stop."}]}
    monkeypatch.setattr(AI, "http", fake)
    hist = [{"role": "assistant", "text": "stray"}, {"role": "user", "text": "Hi"}, {"role": "assistant", "text": "Hello"}]
    out = AI.explain("sk-ant-x", "Why did it sell LLY?", '{"owned":[]}', hist)
    assert out["answer"] == "LLY hit its moved-up stop." and out["tokens"] == 3090
    msgs = sent["body"]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"] and msgs[-1]["content"] == "Why did it sell LLY?"
    assert '{"owned":[]}' in sent["body"]["system"] and "untrusted" in sent["body"]["system"]
    assert sent["headers"]["x-api-key"] == "sk-ant-x"
    assert sent["body"]["thinking"] == {"type": "between_tools"} and sent["body"]["max_tokens"] >= 1500
    with pytest.raises(ValueError):
        AI.explain("", "q", "{}")


def test_facts_have_no_secrets_and_ask_needs_a_key(tmp_path, monkeypatch):
    import app
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    _, e = _engine(tmp_path, monkeypatch, app.DemoBroker())
    facts = json.loads(e.explain_facts({"kind": "position", "symbol": "WMT"}))
    assert facts["rules"]["market_weather_rule"] and "account" in facts and "owned" in facts
    assert "sk-ant" not in json.dumps(facts) and "phone_topic" not in json.dumps(facts)
    with pytest.raises(ValueError, match="Anthropic key"):
        e.ask_ai("Why?")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    got = {}
    monkeypatch.setattr(app.AI, "explain", lambda k, q, f, h: got.update(k=k, q=q, h=h) or {"answer": "Because.", "tokens": 1})
    assert e.ask_ai("Why no buys?", None, [{"role": "user", "text": "x"}]) == {"answer": "Because."}
    assert got["k"] == "sk-ant-test" and got["q"] == "Why no buys?"


def test_chart_data(tmp_path, monkeypatch):
    import app
    _, e = _engine(tmp_path, monkeypatch, app.DemoBroker())
    for tf, n in (("1D", 180), ("1H", 210), ("5M", 234)):
        d = e.chart_data("wmt", tf)
        assert d["symbol"] == "WMT" and d["tf"] == tf and len(d["bars"]) == n
        b = d["bars"][-1]
        assert b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"])
    d = e.chart_data("WMT", "1D")
    assert d["bars"][-1]["a"] is not None and d["bars"][-1]["b"] is not None   # 50- and 200-day averages
    assert d["prev_close"] and "watchlist" in d["picks"]
    for bad in ("", "not a stock", "<script>"):
        with pytest.raises(ValueError):
            e.chart_data(bad)


def test_chart_page_and_routes_exist():
    import app
    assert (app.WEB / "chart.html").exists() and (app.WEB / "qrcode.js").exists()
    src = open(app.__file__, encoding="utf-8").read()
    assert '"/api/chart?' in src and '"/api/ai/ask"' in src


def test_retries_without_thinking_setting(monkeypatch):
    calls = []

    def fake(method, url, body=None, **kw):
        calls.append(body)
        if "thinking" in body:
            raise AI.BrokerError(400, "thinking.type between_tools is not supported for this model", "Anthropic")
        return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "Fine."}]}
    monkeypatch.setattr(AI, "http", fake)
    assert AI.explain("sk-ant-x", "q", "{}")["answer"] == "Fine."
    assert len(calls) == 2 and "thinking" not in calls[1] and calls[1]["max_tokens"] >= 4000


def test_explainer_looks_up_stocks_you_ask_about(tmp_path, monkeypatch):
    import app
    _, e = _engine(tmp_path, monkeypatch, app.DemoBroker())
    assert e.tickers_in("Should I buy TUSK?") == ["TUSK"]
    assert e.tickers_in("what about $nke and msft") == ["NKE", "MSFT"]
    assert e.tickers_in("Is the market OK? I AM asking") == []
    facts = json.loads(e.explain_facts(None, "Should I buy WMT?"))
    w = facts["stocks_asked_about"][0]
    assert w["symbol"] == "WMT" and w["on_bot_watchlist"] and "rules_check" in w and w["price"]
    assert "NO buy button" in AI.APP_GUIDE and "Never invent" in AI.EXPLAIN_SYSTEM
