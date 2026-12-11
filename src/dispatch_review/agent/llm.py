"""Claude-backed agent: a manual tool-use loop over the same controlled tools.

A manual loop (rather than the SDK's tool runner) is used on purpose: every tool call is
validated before it runs, every result is logged as evidence, and the final answer must come
through `submit_answer`, whose numbers and recommendations are checked by verify.py before
the user sees them. Needs ANTHROPIC_API_KEY (or another credential the SDK can find).
"""
from __future__ import annotations

import json

from .tools import DAYPARTS, TOOL_SPECS, Toolbox, ToolError

MODEL = "claude-opus-5-5"
MAX_TURNS = 10

SYSTEM = """You are the analytics assistant for an NYC for-hire-vehicle operations team. You answer questions
about pickup waits using the warehouse tools. Rules:
- Get every figure from a tool result. Never estimate, round loosely or fill gaps from general knowledge.
- Dates are service dates (YYYY-MM-DD). If the user says "yesterday" or "this morning", use the latest
  review date from data_coverage.
- Keep the split between demand mix and service performance: only performance_effect_min is a sign that
  service got worse for the same kind of demand.
- Recommend an action only for a problem a tool returned with a primary_driver, and list it in
  submit_answer.recommendations with that driver. Do not invent other actions.
- The data has no driver pay, company settings or personal information; say so instead of guessing.
- If a zone, date or rank does not exist in the data, say that plainly.
- Finish by calling submit_answer exactly once. Write the answer in plain sentences, short enough to read
  on a phone, with minutes to one decimal place."""

SUBMIT = {
    "name": "submit_answer",
    "description": "Return the final answer. Every number in `answer` must come from a tool result in this conversation.",
    "input_schema": {
        "type": "object",
        "properties": {
            "answer": {"type": "string"},
            "refused": {"type": "boolean", "description": "true when the question can't be answered from the data"},
            "recommendations": {"type": "array", "items": {
                "type": "object",
                "properties": {"review_date": {"type": "string"}, "location_id": {"type": "integer"},
                               "daypart": {"type": "string", "enum": list(DAYPARTS)},
                               "driver": {"type": "string"}},
                "required": ["review_date", "location_id", "daypart", "driver"], "additionalProperties": False}},
        },
        "required": ["answer", "refused", "recommendations"],
        "additionalProperties": False,
    },
}


class LLMUnavailable(RuntimeError):
    pass


def _client():
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover
        raise LLMUnavailable("the anthropic package is not installed") from e
    return anthropic.Anthropic()


def run(question: str, tb: Toolbox, client=None, model: str = MODEL, feedback: str | None = None,
        history: list | None = None) -> tuple[dict, list]:
    """Run the loop; returns (submit_answer input, messages). Raises LLMUnavailable on API failure."""
    import anthropic

    client = client or _client()
    messages = history or [{"role": "user", "content": question}]
    if feedback:
        last = messages[-1]
        if last["role"] == "user" and isinstance(last["content"], list):
            last["content"] = list(last["content"]) + [{"type": "text", "text": feedback}]
        else:
            messages.append({"role": "user", "content": feedback})
    tools = TOOL_SPECS + [SUBMIT]
    for _ in range(MAX_TURNS):
        try:
            resp = client.beta.messages.create(
                model=model, max_tokens=16000, system=SYSTEM, tools=tools, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
        except anthropic.APIConnectionError as e:
            raise LLMUnavailable(f"could not reach the API: {e}") from e
        except anthropic.AuthenticationError as e:
            raise LLMUnavailable("no valid API credential") from e
        except anthropic.APIStatusError as e:
            raise LLMUnavailable(f"API error {e.status_code}") from e
        if resp.stop_reason == "refusal":
            return {"answer": "I can't help with that request.", "refused": True, "recommendations": []}, messages
        messages.append({"role": "assistant", "content": resp.content})  # thinking blocks go back unchanged
        if resp.stop_reason == "max_tokens":
            return {"answer": "The answer ran past the length limit, so I stopped.", "refused": True,
                    "recommendations": []}, messages
        calls = [b for b in resp.content if b.type == "tool_use"]
        if not calls:
            text = "".join(b.text for b in resp.content if b.type == "text").strip()
            return {"answer": text, "refused": False, "recommendations": []}, messages
        results = []
        final = None
        for c in calls:
            if c.name == "submit_answer":
                final = dict(c.input)
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": "received"})
                continue
            try:
                r = tb.call(c.name, dict(c.input))
                payload = r.as_payload()
                payload["rows"] = payload["rows"][:50]
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": json.dumps(payload, default=str)})
            except ToolError as e:
                results.append({"type": "tool_result", "tool_use_id": c.id, "content": str(e), "is_error": True})
        messages.append({"role": "user", "content": results})
        if final is not None:
            return _clean(final), messages
    return {"answer": "I ran out of steps before finishing that answer.", "refused": True, "recommendations": []}, messages


def _clean(final: dict) -> dict:
    """submit_answer is not schema-enforced by the API here, so check its shape before use."""
    answer = final.get("answer")
    recs = final.get("recommendations") or []
    ok_recs = []
    for r in recs if isinstance(recs, list) else []:
        try:
            ok_recs.append({"review_date": str(r["review_date"])[:10], "location_id": int(r["location_id"]),
                            "daypart": str(r["daypart"]), "driver": str(r["driver"])})
        except (KeyError, TypeError, ValueError):
            ok_recs.append({"review_date": "", "location_id": -1, "daypart": "", "driver": "malformed"})
    return {"answer": answer if isinstance(answer, str) else "", "refused": bool(final.get("refused", False)),
            "recommendations": ok_recs}
