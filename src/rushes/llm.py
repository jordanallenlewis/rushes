"""Pluggable LLM providers. Optional: with provider = "none" every stage uses its deterministic fallback.

Every model output is parsed and validated by code before it is used (see ask_json and each caller). Providers:
  auto               (default) a local OpenAI-compatible server when one answers on the loopback interface, else none
  openai-compatible  any server with /v1/chat/completions: llama.cpp server, Ollama, vLLM, LM Studio
  openai             api.openai.com with the key in [llm] api_key_env
  cli:<adapter>      an installed, signed-in text program (no Rushes tools)
  anthropic          the official Anthropic SDK (pip install "rushes[llm-anthropic]"), key in api_key_env or the SDK's own auth

Constrained decoding (``llm.structured_output``): a structured call sends its JSON Schema through the capability the
provider offers, so the model cannot emit a reply the schema rejects: ``json_schema`` (OpenAI ``response_format``;
llama.cpp server, vLLM, LM Studio and Ollama's /v1 accept it, Ollama maps it to its ``format`` schema), ``grammar``
(llama.cpp's own ``json_schema`` request field, compiled to a GBNF grammar), ``tool`` (a forced tool / function call
whose input schema is the reply schema; the Anthropic default) or ``none`` (free text, today's path). ``auto`` picks
by provider. A server that refuses the constraint is asked again without it, once per process and endpoint, and the
reason is recorded. Local typed changes require the constraint. All replies are validated in code.

Text tiers (ADR 0002): rules run first and always give a result; then ``tiers`` lists who may propose, in order: a
**local** endpoint (``llm.base_url`` when the provider is openai-compatible, or one detected on loopback), then a
**hosted** provider when ``llm.provider`` names one. ``ask_tiers`` asks each in turn and returns the first proposal
that validates, with a record of every attempt. Detection is one ``GET <url>/models`` per loopback candidate with
``llm.detect_timeout``, cached per process and opt-out (``llm.detect = false`` or ``RUSHES_LLM_DETECT=0``). A local
tier is probed the same way before each request, so a down endpoint falls back at once; one that is running but busy
loading its model gets up to ``llm.timeout``, once. The detected local tier never
reads ``api_key_env`` and never sends an authorization header; attempt records and logs never hold headers or keys.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import jsonschema

from .agent.detect import TEXT_PROGRAMS
from .util import extract_json, is_loopback, log


class LLMError(Exception):
    pass


class ProviderUnavailable(LLMError):
    """The request could not be sent."""


class NoAnswer(LLMError):
    """The server took the request and gave no answer within ``llm.timeout``."""


class ModelLoading(LLMError):
    """The local model was still being loaded when the wait for it was over."""


class NoRoom(LLMError):
    """The job's editing skills do not fit beside this request, so there is no reply to use. ``rows``: the skills with
    form "none" and why; ``need``: the context in tokens that would hold them (0: unknown)."""

    def __init__(self, message: str, rows: list[dict] | None = None, need: int = 0):
        super().__init__(message)
        self.rows, self.need = rows or [], need
        self.notice = message


STRUCTURED_MODES = ("auto", "json_schema", "grammar", "tool", "none")
# which constraint each provider can carry; "auto" takes the first
_MODES_BY_PROVIDER = {
    "openai-compatible": ("json_schema", "grammar", "tool"),
    "openai": ("json_schema", "tool"),
    "anthropic": ("tool",),
}
_REFUSED: dict[tuple[str, str], str] = {}  # (endpoint, mode) -> why the server refused it (per process)
REPLY_TOOL = "reply"  # the name of the forced tool / response_format that carries the reply schema


def structured_mode(cfg: dict[str, Any]) -> tuple[str, str]:
    """(mode, why) of the constraint a structured call sends with ``cfg``: one of STRUCTURED_MODES minus auto."""
    p = cfg.get("provider", "none")
    offered = _MODES_BY_PROVIDER.get(p, ())
    want = str(cfg.get("structured_output") or "auto")
    if want == "none":
        return "none", "llm.structured_output = none"
    if want == "auto":
        return (offered[0], f"{p} default") if offered else ("none", f"provider {p} has no schema support")
    if want not in offered:
        return "none", f"llm.structured_output = {want} is not offered by provider {p} (offers: {', '.join(offered)})"
    return want, f"llm.structured_output = {want}"


def _strict_ok(schema: Any) -> bool:
    """OpenAI strict mode needs every object closed (additionalProperties false) with every property required."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" and (
            schema.get("additionalProperties") is not False
            or set(schema.get("required") or ()) != set(schema.get("properties") or {})
        ):
            return False
        return all(_strict_ok(v) for v in schema.values())
    if isinstance(schema, list):
        return all(_strict_ok(v) for v in schema)
    return True


def api_key(cfg: dict[str, Any]) -> str | None:
    """The key of the server ``cfg`` names, from the environment variable it points to."""
    env = cfg.get("api_key_env") or ""
    return os.environ.get(env) if env else None


def service(cfg: dict, *, thumbnail: str | None = None, default: str = "auto") -> str:
    """The permitted service for an [llm] section. For thumbnail jobs, auto uses the normal tiers.
    A job may opt out. Its old program applies only without a specific service or job routing.
    """
    provider = cfg.get("provider", default)
    if provider == "none" or thumbnail == "none":
        return "none"
    if thumbnail is None:
        return provider
    return thumbnail if provider == "auto" and not cfg.get("routing") else "auto"


class Provider:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.version: str | None = None
        self.sent = False
        self.skills: list[dict] = []
        self.system = ""
        self.user = ""  # what was sent after the system message, with the earlier turns of a conversation
        # how the last call was constrained: {"mode": ..., "why": ...}; "why" names any fallback to free text
        self.constraint: dict[str, str] = {"mode": "none", "why": "no call yet"}
        # who answered the last call: {provider, model, seed} (a detected local server under provider auto)
        self.answered: dict[str, Any] = {}

    @property
    def enabled(self) -> bool:
        p = service(self.cfg, default="none")
        if self.cfg.get("routing"):
            return p != "none"
        if p == "auto":
            return detect_local(self.cfg)[0] is not None
        return p != "none"

    def complete(self, system: str, user: str, schema: dict | None = None, *, take_free: bool = False) -> str:
        """The reply text. With ``schema`` the reply is constrained to it when the provider can (see
        ``structured_mode``); ``self.constraint`` records the mode used and why. ``take_free``: the payload is a fixed
        sentence holding nothing from any take (the studio's connection test), so there is no take to check it against."""
        p = service(self.cfg, default="none")
        if (
            self.cfg.get("routing") == "local"
            and p not in ("none", "auto")
            and not (p == "openai-compatible" and is_loopback(self.cfg.get("base_url", "")))
        ):
            raise LLMError("local only")
        if self.cfg.get("images") and (not self.cfg.get("frames") or (p in TEXT_PROGRAMS and not self.cfg.get("program_frames"))):
            raise LLMError("frames not allowed")
        if schema is not None and p in TEXT_PROGRAMS:
            user += in_words(schema)  # before the skills are fitted and the privacy check, so both see all that is sent
        if p not in ("none", "auto") and self.cfg.get("job") and not take_free:
            from .skill_guides import matches_assignment, select, with_talk  # noqa: PLC0415

            if self.cfg.get("direction") and p == "openai-compatible" and is_loopback(self.cfg.get("base_url", "")):
                # Fit this answer to the loaded model without changing another tier's settings.
                self.cfg = {**self.cfg, "thinking": False}
            block, skills = select(self.cfg, system, user, schema)
            if not block or not matches_assignment(self.cfg["job"], skills):
                raise NoRoom("incomplete editing skills", skills)
            self.skills = skills
            if self.cfg.get("talk"):  # only the talk is shortened, never the skills or the rules
                user = with_talk(self.cfg, system, block, user, schema)
            system = f"{system}\n\n{block}"
            self.system, self.user = system, user
        if not take_free and (
            p in TEXT_PROGRAMS
            or p in ("openai", "anthropic")
            or (p == "openai-compatible" and not is_loopback(self.cfg.get("base_url") or ""))
        ):
            from .disclosure import FRAMES_KEY, refusal  # noqa: PLC0415

            target = "hosted model" if p != "openai-compatible" else "model endpoint off loopback"
            marker = "\n" + FRAMES_KEY if self.cfg.get("images") else ""
            if why := refusal(target, text=f"{system}\n{user}{marker}", pictures=self.cfg.get("images") or ()):
                raise LLMError(f"refused before any outbound call: {why}")
        if p == "none":
            raise LLMError('no LLM provider configured ([llm] provider = "none")')
        if p == "auto":
            url, model, why = detect_local(self.cfg)
            if url is None:
                raise LLMError(f"no LLM provider: llm.provider = auto and {why}")
            local = Provider(local_cfg(self.cfg, url, model))
            try:
                return local.complete(system, user, schema)
            finally:
                self.constraint, self.answered = local.constraint, local.answered
                self.system, self.user, self.skills = local.system, local.user, local.skills
        if self.skills and not self.cfg.get("routing"):
            from .disclosure import FRAMES_KEY  # noqa: PLC0415
            from .roles import record  # noqa: PLC0415

            # Direct calls (including legacy retakes and thumbnail requests) have no routing audit.
            self.sent = False
            try:
                return self._send(p, system, user, schema)
            finally:
                if self.sent:
                    audit = {**self.cfg, "images": bool(self.cfg.get("images")) or FRAMES_KEY in user}
                    outcome = "no room" if any(s["form"] == "none" for s in self.skills) else "sent"
                    record(audit, p, outcome, True, self.version or self.cfg.get("model"), self.skills)
        return self._send(p, system, user, schema)

    def _send(self, p: str, system: str, user: str, schema: dict | None) -> str:
        mode, why = structured_mode(self.cfg) if schema is not None else ("none", "free-text call")
        if mode == "tool" and (schema or {}).get("type") != "object":
            mode, why = "none", "a tool call needs an object schema; free text"
        self.constraint = {"mode": mode, "why": why}
        model_sent = self.cfg.get("model") or ("local" if p == "openai-compatible" else None)
        self.answered = {"provider": p, "model": model_sent, "seed": self.cfg.get("seed") if p in SEEDED else None}
        if p in ("openai-compatible", "openai"):
            return self._openai(system, user, p, schema if mode != "none" else None, mode)
        if p in TEXT_PROGRAMS:
            from .agent.text import complete  # noqa: PLC0415
            from .disclosure import FRAMES_KEY  # noqa: PLC0415

            prompt = f"{system}\n\n{user}"
            if FRAMES_KEY in prompt:
                raise LLMError("the signed-in program accepts text only")
            self.sent = True
            pictures = self.cfg.get("images") or ()
            timeout, model = float(self.cfg.get("timeout", 300)), self.cfg.get("model") or ""
            reply, self.version = (
                complete(p, prompt, timeout, model, pictures) if pictures else complete(p, prompt, timeout, model)
            )
            return reply
        if p == "anthropic":
            return self._anthropic(system, user, schema if mode == "tool" else None)
        raise LLMError(f"unknown provider {p}")

    def choice(self, system: str, user: str, schema: dict | None = None) -> dict[str, Any]:
        """What a decided event records of the last answer (``chosen_by: "model"``, provider, model, seed, prompt
        digest), as ``TierAnswer.choice`` does for a tier answer. A replayed answer (``reply_cache``) made no call:
        the settings stand in for who answered."""
        a = self.answered or {
            "provider": self.cfg.get("provider"),
            "model": self.cfg.get("model"),
            "seed": self.cfg.get("seed") if self.cfg.get("provider") in SEEDED else None,
        }
        return {"chosen_by": "model", **a, "prompt": a.get("prompt") or prompt_digest(self.system or system, user, schema)}

    def _content(self, user: str, *, anthropic: bool = False) -> str | list[dict]:
        if not self.cfg.get("images"):
            return user
        parts: list[dict] = [{"type": "text", "text": user}]
        for image in self.cfg["images"]:
            if anthropic:
                parts.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image}})
            else:
                parts.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + image}})
        return parts

    def _key(self) -> str | None:
        return api_key(self.cfg)

    def _openai(self, system: str, user: str, p: str, schema: dict | None = None, mode: str = "none") -> str:
        base = (self.cfg.get("base_url") or "").rstrip("/") if p == "openai-compatible" else "https://api.openai.com/v1"
        if not self.cfg.get("model") and p == "openai":
            raise LLMError("[llm] model is required for provider openai")
        req_body: dict[str, Any] = {
            "model": self.cfg.get("model") or "local",
            "temperature": 0.1,
            "max_tokens": int(self.cfg.get("max_tokens", 1500)),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": self._content(user)}],
        }
        if p == "openai-compatible":
            # reasoning models (Qwen3 and the like on llama.cpp / vLLM) otherwise spend max_tokens thinking and return an
            # empty answer; servers without chat templates ignore the field
            req_body["chat_template_kwargs"] = {"enable_thinking": bool(self.cfg.get("thinking", False))}
        if self.cfg.get("seed") is not None:  # llm.seed: the same request samples the same way where the server can
            req_body["seed"] = int(self.cfg["seed"])
        refused = _REFUSED.get((base, mode)) if schema is not None else None
        require_schema = self.cfg.get("direction") and is_loopback(base)
        if require_schema and (refused or schema is None):
            raise LLMError("The local model cannot constrain edit proposals.")
        if refused:
            self.constraint = {"mode": "none", "why": refused}
            schema = None
        if schema is not None:
            req_body.update(_openai_constraint(schema, mode))
        headers, secret = {"content-type": "application/json"}, {}
        key = self._key()
        if key:
            secret["authorization"] = f"Bearer {key}"
        opener = _DIRECT if is_loopback(base) else urllib.request.build_opener()

        def post(doc: dict, constrained: bool) -> dict:
            req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(doc).encode(), headers=headers)
            for name, value in secret.items():
                req.add_unredirected_header(name, value)
            self.sent = True
            try:
                with opener.open(req, timeout=float(self.cfg.get("timeout", 300))) as r:
                    doc = json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = e.read(4096).decode("utf-8", "replace").strip()
                if self.skills and "context_length_exceeded" in detail.lower():
                    self._overflow("the server rejected a request longer than its context")
                if require_schema or not constrained or e.code not in (400, 404, 415, 422, 501):
                    raise
                why = f"{p} at {base} refused {mode} constraint (HTTP {e.code}: {detail[:160]}); free text instead"
                with _PROBE_LOCK:
                    _REFUSED[(base, mode)] = why
                log(f"llm: {why}")
                self.constraint = {"mode": "none", "why": why}
                return post({k: v for k, v in doc.items() if k not in _CONSTRAINT_KEYS}, False)
            self._whole(doc.get("usage"), system, user)
            return doc["choices"][0]

        from . import wake  # noqa: PLC0415

        try:
            with wake.asking(base):
                choice = post(req_body, schema is not None)
        except NoRoom:
            raise
        except TimeoutError as e:
            raise NoAnswer(f"{p} model at {base} gave no answer within {float(self.cfg.get('timeout', 300)):.0f} s") from e
        except Exception as e:  # noqa: BLE001
            raise LLMError(f"{p} request to {base} failed: {e}") from e
        if self.cfg.get("direction") and choice.get("finish_reason") == "length":
            return ""  # even a parseable prefix may omit part of the requested edit
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        calls = msg.get("tool_calls") or []
        if self.constraint["mode"] == "tool" and calls:
            content = ((calls[0] or {}).get("function") or {}).get("arguments") or content
        if self.cfg.get("direction") and (not isinstance(content, str) or not content.strip()):
            return ""
        if not content.strip() and msg.get("reasoning_content"):
            raise LLMError(
                f"{p} model at {base} answered with reasoning only (finish_reason {choice.get('finish_reason')}): "
                "set llm.thinking = false or raise llm.max_tokens"
            )
        return content

    def _whole(self, usage: Any, system: str, user: str) -> None:
        """A server of unknown context can cut a long request without a word. When it read far fewer tokens than any text
        of this length has, the skills cannot be counted on and the reply is not used."""
        read = usage.get("prompt_tokens") if isinstance(usage, dict) else None
        if self.skills and type(read) is int and 0 < read * LETTERS_PER_TOKEN < len(system) + len(user):
            why = f"the server read only {read} tokens of the request"
            self._overflow(f"{why}, too few to hold the editing skills")

    def _overflow(self, why: str) -> None:
        self.skills = [{**row, "form": "none", "reason": why} for row in self.skills]
        raise NoRoom(why, self.skills)

    def _anthropic(self, system: str, user: str, schema: dict | None = None) -> str:
        try:
            import anthropic  # noqa: PLC0415
        except ImportError as e:
            raise LLMError('provider anthropic needs: pip install "rushes[llm-anthropic]"') from e
        if not self.cfg.get("model"):
            raise LLMError("[llm] model is required for provider anthropic (e.g. claude-opus-5-5)")
        key = self._key()
        opts: dict[str, Any] = {"timeout": float(self.cfg.get("timeout", 300))}
        if "max_retries" in self.cfg:  # the studio's connection test must end within its timeout, not three of them
            opts["max_retries"] = int(self.cfg["max_retries"])
        client = anthropic.Anthropic(api_key=key, **opts) if key else anthropic.Anthropic(**opts)
        extra: dict[str, Any] = {}
        if schema is not None:  # a forced tool call: its input is the reply, constrained to the schema
            extra = {
                "tools": [{"name": REPLY_TOOL, "description": "Give the reply.", "input_schema": schema}],
                "tool_choice": {"type": "tool", "name": REPLY_TOOL},
            }
        try:
            self.sent = True
            msg = client.messages.create(
                model=self.cfg["model"],
                max_tokens=int(self.cfg.get("max_tokens", 1500)),
                system=system,
                messages=[{"role": "user", "content": self._content(user, anthropic=True)}],
                **extra,
            )
        except anthropic.APIError as e:
            raise LLMError(f"anthropic request failed: {e}") from e
        if msg.stop_reason == "refusal":
            raise LLMError("anthropic declined the request (stop_reason=refusal)")
        if self.cfg.get("direction") and msg.stop_reason == "max_tokens":
            return ""
        for b in msg.content:
            if getattr(b, "type", "") == "tool_use" and getattr(b, "name", "") == REPLY_TOOL:
                return json.dumps(b.input)
        if schema is not None:
            self.constraint = {"mode": "none", "why": "anthropic answered without the reply tool call; free text used"}
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


LETTERS_PER_TOKEN = 12  # more than any plain text reaches (English has 4 to 5), so a full read never looks cut
_CONSTRAINT_KEYS = ("response_format", "json_schema", "tools", "tool_choice")


def _openai_constraint(schema: dict, mode: str) -> dict[str, Any]:
    """The request fields that carry ``schema`` in ``mode`` on an OpenAI-shaped chat completion."""
    if mode == "json_schema":
        spec = {"name": REPLY_TOOL, "schema": schema, "strict": _strict_ok(schema)}
        return {"response_format": {"type": "json_schema", "json_schema": spec}}
    if mode == "grammar":  # llama.cpp server: compiled to a GBNF grammar
        return {"json_schema": schema}
    if mode == "tool":
        fn = {"name": REPLY_TOOL, "description": "Give the reply.", "parameters": schema}
        return {
            "tools": [{"type": "function", "function": fn}],
            "tool_choice": {"type": "function", "function": {"name": REPLY_TOOL}},
        }
    return {}


def in_words(schema: dict) -> str:
    """The reply's shape as text, for a program that takes no constraint: untold, it guesses the names and the types."""
    return "\n\nReply with one JSON value that follows this JSON schema exactly, and nothing else:\n" + json.dumps(
        schema, ensure_ascii=False, separators=(",", ":")
    )


def schema_problems(data: Any, schema: dict) -> list[str]:
    """Every way ``data`` breaks ``schema``, as short lines naming the path ("at chapters: [...] is too short")."""
    v = jsonschema.validators.validator_for(schema)(schema)
    out = []
    for e in sorted(v.iter_errors(data), key=lambda e: [str(x) for x in e.absolute_path]):
        at = "/".join(str(x) for x in e.absolute_path)
        n = len(e.instance) if isinstance(e.instance, (list, str)) else 0
        if e.validator == "minItems":
            what = f"{n} items, need at least {e.validator_value}"
        elif e.validator == "maxItems":
            what = f"{n} items, at most {e.validator_value}"
        elif e.validator == "enum":  # candidate-id enums can be long: name a few
            vals = list(e.validator_value)
            what = f"{e.instance!r} is not one of {vals[:12]}" + (f" (+{len(vals) - 12} more)" if len(vals) > 12 else "")
        else:
            what = e.message
        out.append((f"at {at}: " if at else "") + what[:200])
    return out


@dataclass
class JsonAnswer:
    data: Any
    tries: int  # model calls it took (1 = valid first time)
    constraint: dict[str, str]  # {"mode", "why"} of the last call


def ask_json(
    provider: Provider,
    system: str,
    user: str,
    schema: dict,
    check: Callable[[Any], list[str]] | None = None,
    retries: int = 1,
    splits: bool = False,
) -> Any:
    """Ask for JSON constrained to (and validated against) a JSON Schema and an optional code check; on failure one
    repair round that shows the model its previous reply and the failed rules. Raises LLMError when the output never
    validates (callers then use their deterministic fallback), and NoRoom when the job's skills do not fit beside the
    request; ``splits``: the caller then asks again in smaller parts, so the job is not reported as stopped."""
    if isinstance(provider, Provider) and (provider.cfg.get("provider") in TEXT_PROGRAMS or provider.cfg.get("routing")):
        answer = ask_tiers(provider.cfg, system, user, schema, check, retries=retries, splits=splits)
        if answer.data is None:
            raise NoRoom(answer.why) if answer.no_room else LLMError(answer.why)
        provider.answered = answer.choice()
        provider.skills = answer.skills
        return answer.data
    try:
        if isinstance(provider, Provider):
            _awake(provider)
        return ask_json_detail(provider, system, user, schema, check, retries).data
    except (ModelLoading, NoAnswer) as e:
        _missed(provider.cfg, e)
        raise
    except NoRoom as e:
        if not splits:
            e.notice = _stopped(provider.cfg, e)
        raise


def _awake(provider: Provider) -> None:
    """A question asked without the tiers waits for a model that is loading, too."""
    url = local_endpoint(provider.cfg) if provider.cfg.get("provider") in ("auto", "openai-compatible") else None
    if url:
        forget_down(url)  # it may have been started since, and still load
        _wait_awake(url, provider.cfg, float(provider.cfg.get("timeout", 300)))


def _wait_awake(url: str, cfg: dict[str, Any], wait_s: float) -> None:
    from . import wake  # noqa: PLC0415
    from .disclosure import current  # noqa: PLC0415

    ctx = current()
    state = wake.settle(url, wait_s, ctx.stage if ctx else None, ctx)
    if state is None and probe(url, detect_timeout(cfg), strict=False) == (True, None) and is_loading(url):
        wake.start({**cfg, "provider": "openai-compatible", "base_url": url})  # nobody asked it before this question
        state = wake.settle(url, wait_s, ctx.stage if ctx else None, ctx)
    if state == "loading":
        raise ModelLoading(f"the local model at {url} was still loading when the wait for it was over")


def _missed(cfg: dict[str, Any], error: Exception | None) -> None:
    from . import wake  # noqa: PLC0415
    from .disclosure import current  # noqa: PLC0415

    reason = "loading" if isinstance(error, ModelLoading) else "slow" if isinstance(error, NoAnswer) else "down"
    wake.missed(current(), cfg.get("job"), reason)


def _stopped(cfg: dict[str, Any], error: NoRoom) -> str:
    from .roles import record  # noqa: PLC0415
    from .skill_guides import stopped  # noqa: PLC0415

    record(cfg, "rules", "stopped", skills=error.rows)
    if cfg.get("direction"):  # The thread gives one answer with a request the rules understand.
        return str(error)
    return stopped(cfg["job"], error)


def ask_json_detail(
    provider: Provider, system: str, user: str, schema: dict, check: Callable[[Any], list[str]] | None = None, retries: int = 1
) -> JsonAnswer:
    """``ask_json`` with how it went: the number of tries and the constraint used."""
    asks = [user]
    last: list[str] = []
    cfg = getattr(provider, "cfg", {})
    for attempt in range(retries + 1):
        if cfg.get("direction"):
            # Budget each attempt independently, leaving space for a short correction on the first.
            provider.cfg = {**cfg, "repair": bool(attempt)}
        try:
            txt = _first_that_fits(provider, system, asks, schema, last)
        finally:
            if cfg.get("direction"):
                provider.cfg = cfg
        try:
            data = extract_json(txt)
            problems = schema_problems(data, schema)
            if check:
                try:  # the code rules too, so one repair round can fix everything at once
                    problems += check(data)
                except (KeyError, TypeError, AttributeError, IndexError, ValueError):
                    if not problems:
                        raise
        except ValueError as e:
            problems = [str(e).splitlines()[0]]
            data = None
        if not problems:
            return JsonAnswer(data, attempt + 1, dict(getattr(provider, "constraint", None) or {"mode": "none", "why": ""}))
        if cfg.get("direction"):
            if not txt:
                hint = "The answer was empty or too long. Give only compact JSON."
            elif data is None:
                hint = "JSON was invalid or cut off. Give one short, complete object."
            elif any(p.startswith("unknown decision id") for p in problems):
                hint = "Use only listed decision ids."
            elif "repeated decision id" in problems:
                hint = "Use each decision id only once."
            elif any(p.startswith("decision cut:") for p in problems):
                hint = "Give valid cut edges (src0 or src1) or reject the piece."
            elif any(p.startswith("profile") for p in problems):
                hint = "Use a listed setting and a valid value."
            else:
                hint = "Each change needs a valid new value for that decision."
            last = [hint]
            asks = [f"{user}\n{hint}"]
            continue
        last = problems
        log(f"llm: reply failed validation (attempt {attempt + 1}): {problems[:3]}")
        fix = "\n\nFix these and reply with JSON only:\n- " + "\n- ".join(problems[:10])
        rejected = "\n\nYour previous reply was rejected by the validator"
        asks = [f"{user}{rejected}:\n{txt.strip()[:4000]}{fix}", f"{user}{rejected}.{fix}"]
    raise LLMError(f"LLM output failed validation: {last[:5]}")


def _first_that_fits(provider: Provider, system: str, asks: list[str], schema: dict, rejected: list[str]) -> str:
    """The reply to the first of ``asks`` the skills fit beside: a repair round drops the rejected reply before a skill."""
    for i, user in enumerate(asks):
        try:
            return provider.complete(system, user, schema)
        except NoRoom as error:
            if not rejected:
                raise
            if i + 1 < len(asks):
                continue
            from .roles import record  # noqa: PLC0415

            record(provider.cfg, provider.cfg["provider"], "no room", skills=error.rows)
            raise LLMError(f"LLM output failed validation and repair had no room: {error}") from error
    raise ValueError("No request to send")


# ------------------------------------------------------------------------------------------------------- text tiers
DETECT_ENV = "RUSHES_LLM_DETECT"  # "0" turns loopback detection off for the process (the test suite sets it)
DEFAULT_LOCAL_URLS = ("http://127.0.0.1:8080/v1", "http://127.0.0.1:11434/v1", "http://127.0.0.1:1234/v1")


class _LoopbackRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        if not is_loopback(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), _LoopbackRedirect())  # loopback never goes through a proxy
PROBE_TTL_S = 300.0  # a cached answer is reused for this long: one run sees one answer, a long-lived server re-checks
_LOADING: set[str] = set()  # servers whose last answer was that their model is being loaded
_WAITED: set[str] = set()  # servers that did not finish loading within the full wait: only looked at briefly from then on
_PROBES: dict[tuple[str, bool], tuple[float, bool, str | None, bool]] = {}  # last: connected, but no answer in time
_MODEL_WINDOWS: dict[str, dict[str, int]] = {}
_ANNOUNCED: set[tuple[str, str | None]] = set()
_PROBE_LOCK = threading.Lock()


def reset_probes() -> None:
    """Forget cached endpoint answers and announcements (tests; a server process after an endpoint comes up)."""
    with _PROBE_LOCK:
        _PROBES.clear()
        _MODEL_WINDOWS.clear()
        _ANNOUNCED.clear()
        _REFUSED.clear()
        _WAITED.clear()
        _LOADING.clear()
    from . import wake  # noqa: PLC0415

    wake.reset()


def context_limit(*records: dict | None) -> int:
    """A model's published maximum may be larger than the window loaded by the server."""
    sizes = (row.get(key) for row in records if isinstance(row, dict) for key in ("n_ctx", "context_length", "max_model_len"))
    return min((size for size in sizes if type(size) is int and size > 0), default=0)


def probe(base_url: str, timeout: float, *, strict: bool, wake: float = 0) -> tuple[bool, str | None]:
    """(up, first model id) for an OpenAI-compatible base URL: one ``GET <base>/models``, cached for ``PROBE_TTL_S``.
    ``strict`` (detection): only a well-formed OpenAI-compatible model list counts (``{"data": [{"id": "<str>"},
    ...]}`` with at least one model), so an unrelated service on a well-known port is never taken for an LLM;
    otherwise any HTTP answer means the server is up. ``wake``: a server that takes the connection but does not answer
    within ``timeout`` is running and busy (a local model that sleeps when idle loads again first), so it is asked once
    more and given up to ``wake`` seconds. That happens once: after a wait in vain each caller with ``wake`` looks again
    for ``timeout`` only, so a model that finishes loading later is used. A server that refuses the connection is down
    at once either way."""
    base = base_url.rstrip("/")
    key = (base, strict)
    now = time.monotonic()
    with _PROBE_LOCK:
        hit = _PROBES.get(key)
        if hit and now - hit[0] < PROBE_TTL_S and not (hit[3] and wake > timeout):
            return hit[1], hit[2]
    opener = _DIRECT if is_loopback(base) else urllib.request.build_opener()
    up, model, silent = False, None, False
    windows = {}
    try:
        req = urllib.request.Request(f"{base}/models", headers={"accept": "application/json"})
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(1 << 16)
        try:
            doc = json.loads(raw)
            data = doc.get("data") if isinstance(doc, dict) else None
            items = data if isinstance(data, list) else []
            ids = [m["id"] for m in items if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("id"), str) and (size := context_limit(item)):
                    windows[item["id"]] = size
            well_formed = bool(items) and len(ids) == len(items)
            up, model = (well_formed or not strict), (ids[0] if ids else None)
        except ValueError:
            up = not strict
    except urllib.error.HTTPError as e:
        up = not strict
        if e.code == 503 and _says_loading(e):  # an LLM server for sure; asked again, for the name of its model
            with _PROBE_LOCK:
                _LOADING.add(base)
            return True, None
    except TimeoutError:  # connected, no answer yet (a connection that cannot be made is a URLError)
        with _PROBE_LOCK:
            wait = wake > timeout and base not in _WAITED
        if wait:
            log(f"llm: {base} is running but not answering yet; waiting up to {wake:.0f} s for its model to load")
            with _PROBE_LOCK:
                _PROBES.pop(key, None)
            got = probe(base, wake, strict=strict)
            if not got[0]:
                with _PROBE_LOCK:
                    _WAITED.add(base)
                log(f"llm: {base} did not answer within {wake:.0f} s")
            return got
        silent = True
    except Exception:  # noqa: BLE001 - refused, unreachable: down
        up = False
    with _PROBE_LOCK:
        _PROBES[key] = (time.monotonic(), up, model, silent)
        _LOADING.discard(base)
        if up:  # it may sleep and wake again later
            _WAITED.discard(base)
        _MODEL_WINDOWS[base] = windows
    return up, model


def _says_loading(error: urllib.error.HTTPError) -> bool:
    """llama.cpp answers HTTP 503 ``{"error": {"message": "Loading model"}}`` until its model is there."""
    try:
        doc = json.loads(error.read(4096))
        return "loading model" in str(doc["error"]["message"]).lower()
    except (OSError, ValueError, KeyError, TypeError):
        return False


def is_loading(base_url: str) -> bool:
    """The last look at this server found it loading its model."""
    with _PROBE_LOCK:
        return base_url.rstrip("/") in _LOADING


def is_silent(base_url: str) -> bool:
    """The last look at this server found it taking the connection without an answer."""
    with _PROBE_LOCK:
        hit = _PROBES.get((base_url.rstrip("/"), False))
        return bool(hit and hit[3])


def forget(base_url: str) -> None:
    """Ask this server anew the next time."""
    with _PROBE_LOCK:
        for strict in (True, False):
            _PROBES.pop((base_url.rstrip("/"), strict), None)


def forget_down(base_url: str) -> None:
    """Ask this server anew the next time if it did not answer the last time."""
    key = (base_url.rstrip("/"), False)
    with _PROBE_LOCK:
        if (hit := _PROBES.get(key)) and not hit[1]:
            _PROBES.pop(key, None)


def model_window(cfg: dict) -> int:
    """The selected model's advertised capacity, if included in the detection response."""
    base = cfg["base_url"].rstrip("/")
    _, first = probe(base, detect_timeout(cfg), strict=False)
    with _PROBE_LOCK:
        windows = _MODEL_WINDOWS.get(base, {})
        model = cfg.get("model") or first
        if model == "local" and model not in windows:
            model = first
        return windows.get(model, 0)


def detect_timeout(cfg: dict[str, Any]) -> float:
    return max(0.05, float(cfg.get("detect_timeout", 0.5)))


def detect_local(cfg: dict[str, Any], *, announce: bool = True) -> tuple[str | None, str | None, str]:
    """(base_url, model id, why) of the first loopback OpenAI-compatible endpoint that answers; (None, None, why)
    when detection is off or nothing answers. Candidates: ``llm.base_url`` then ``llm.local_urls``; any that is not
    on the loopback interface is skipped (detection never reaches another machine). ``announce=False`` is for a caller
    that only reports: the "text proposals are sent there" line would be untrue."""
    if os.environ.get(DETECT_ENV, "1").strip().lower() in ("0", "false", "no", "off"):
        return None, None, f"local detection off ({DETECT_ENV}=0)"
    if cfg.get("detect", True) is False:
        return None, None, "local detection off (llm.detect = false)"
    if os.environ.get("RUSHES_AGENT_GUARD") == "1":
        # agent sessions: transcripts go to a local model only when the profile names one (openai-compatible)
        return None, None, "local detection off in agent sessions (RUSHES_AGENT_GUARD=1)"
    urls = cfg.get("local_urls")
    cands = [cfg.get("base_url") or ""] + list(DEFAULT_LOCAL_URLS if urls is None else urls)
    seen: list[str] = []
    for u in cands:
        u = str(u).rstrip("/")
        if u and u not in seen and is_loopback(u):
            seen.append(u)
    t = detect_timeout(cfg)
    for u in seen:
        up, model = probe(u, t, strict=True)
        if up:
            first = False
            if announce:
                with _PROBE_LOCK:
                    first = (u, model) not in _ANNOUNCED
                    _ANNOUNCED.add((u, model))
            if first:  # once per run: where transcripts will go
                log(f"llm: local model server detected at {u} (model {model}); text proposals are sent there")
            return u, model, f"local endpoint answered at {u}"
    return None, None, f"no local endpoint answered ({', '.join(seen) or 'no loopback candidates'})"


def local_cfg(cfg: dict[str, Any], url: str, model: str | None) -> dict[str, Any]:
    """The provider settings of a detected local tier: openai-compatible at ``url``, no key."""
    name = cfg.get("local_model") or (cfg.get("model") if cfg.get("provider") in ("auto", "openai-compatible") else "")
    return {**cfg, "provider": "openai-compatible", "base_url": url, "api_key_env": "", "model": name or model or "local"}


def local_endpoint(cfg: dict[str, Any]) -> str | None:
    """The local tier's base URL for a stage key: the configured openai-compatible URL, the detected one, or None."""
    p = service(cfg)
    if p == "none":
        return None
    if p == "openai-compatible":
        return (cfg.get("base_url") or "").rstrip("/") or None
    return detect_local(cfg)[0]


@dataclass
class Tier:
    name: str  # "local" or "hosted"
    provider: Provider
    why: str  # how this tier was chosen (never a key)
    url: str | None = None  # probed before each request (local tiers)


def tiers(cfg: dict[str, Any]) -> tuple[list[Tier], str]:
    """(model tiers in the order they may propose, why there is no local tier or no tier at all)."""
    p = service(cfg)
    if p == "none":
        return [], "llm.provider = none"
    if cfg.get("routing"):
        from .roles import tiers as job_tiers  # noqa: PLC0415

        return job_tiers(cfg)
    out: list[Tier] = []
    note = ""
    if p == "openai-compatible":
        base = (cfg.get("base_url") or "").rstrip("/")
        out.append(Tier("local", Provider(cfg), f"llm.provider = openai-compatible at {base}", base or None))
    else:
        url, model, why = detect_local(cfg)
        if url:
            out.append(Tier("local", Provider(local_cfg(cfg, url, model)), why, url))
        else:
            note = why
        if p in TEXT_PROGRAMS or p in ("openai", "anthropic"):
            out.append(Tier("hosted", Provider(cfg), f"llm.provider = {p}"))
    return out, note


SEEDED = ("openai-compatible", "openai")  # providers whose request takes llm.seed (Anthropic's API has no seed)


def prompt_digest(system: str, user: str, schema: dict | None = None) -> str:
    """The first 16 hex digits of sha256 over the prompt: two runs asked the same thing when their digests match."""
    import hashlib  # noqa: PLC0415

    doc = json.dumps({"system": system, "user": user, "schema": schema}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(doc.encode()).hexdigest()[:16]


CHOICE_KEYS = ("provider_version", "chosen_by", "provider", "model", "seed", "prompt")


def choice_of(record: dict) -> dict:
    """The model-choice fields of a tier record (``TierAnswer.record``), for a decided event; {} for a rules result."""
    return {k: record[k] for k in CHOICE_KEYS if k in record} if record.get("chosen_by") == "model" else {}


@dataclass
class TierAnswer:
    data: Any  # the validated proposal, or None (callers keep their rules result)
    tier: str | None  # "local" / "hosted", or None
    why: str
    attempts: list[dict] = field(default_factory=list)  # {tier, why, ok, error, url, model, tries, constraint}
    url: str | None = None  # the server that answered (None: hosted SDK or no answer)
    model: str | None = None  # the model name sent
    provider: str | None = None  # the provider that answered (openai-compatible, openai, anthropic)
    seed: int | None = None  # llm.seed sent with the request (None: the provider takes no seed)
    prompt: str | None = None  # prompt digest: the first 16 hex digits of sha256(system, user, schema)
    provider_version: str | None = None  # installed program version for CLI answers

    skills: list[dict] = field(default_factory=list)
    no_room: bool = False  # nothing usable, and a service had no room for the skills: a smaller request may still work

    def record(self) -> dict:
        return {
            "tier": self.tier or "rules",
            "why": self.why,
            "attempts": self.attempts,
            "url": self.url,
            "model": self.model,
            **self.choice(),
        }

    def choice(self) -> dict:
        """What a decided event records of a model's choice: provider, model, seed and prompt digest ({} for rules)."""
        if self.tier is None:
            return {}
        version = {"provider_version": self.provider_version} if self.provider_version else {}
        return {
            **version,
            "chosen_by": "model",
            "provider": self.provider,
            "model": self.model,
            "seed": self.seed,
            "prompt": self.prompt,
        }

    def where(self) -> str:
        """Human text: "the local tier at <url> (model <m>)"."""
        at = f" at {self.url}" if self.url else ""
        return f"the {self.tier} tier{at} (model {self.model or 'default'})"


@dataclass
class TierBudget:
    """Shared proposal calls and monotonic deadline for callers managing their own repairs."""

    remaining: int
    deadline: float


def ask_tiers(
    cfg: dict[str, Any],
    system: str,
    user: str,
    schema: dict,
    check: Callable[[Any], list[str]] | None = None,
    *,
    label: str = "llm",
    prefer_hosted: bool = False,
    retries: int = 1,
    budget: TierBudget | None = None,
    splits: bool = False,
) -> TierAnswer:
    """Ask each tier in order for a proposal that passes ``schema`` and ``check`` (one repair round each); the first
    valid one wins. No tier, every tier down or every reply rejected: ``data`` is None and ``why`` says so.

    A tier whose context cannot hold the job's editing skills is passed over, with nothing sent to it: the next one the
    person allowed is asked. When none is left the answer has ``no_room``; with ``splits`` the caller asks again for less
    (``in_parts``), otherwise the job stops here and the person is told."""
    from .roles import record  # noqa: PLC0415
    from .skill_guides import look_anew  # noqa: PLC0415

    ts, note = tiers(cfg)
    if prefer_hosted and not cfg.get("routing"):
        ts.sort(key=lambda t: t.name != "hosted")
    attempts: list[dict] = []
    full: NoRoom | None = None
    gone: Exception | None = None  # the local model was there to be asked and did not answer
    if not ts:
        record(cfg, "rules", "fallback")
        return TierAnswer(None, None, f"no model tier ({note})", attempts)
    for t in ts:
        if budget and (budget.remaining <= 0 or time.monotonic() >= budget.deadline):
            break
        if t.url:
            before = time.monotonic()
            wake = budget.deadline - before if budget else float(cfg.get("timeout", 300))
            look_anew(t.url)  # before the wait: a server that was started since may still load its model
            try:
                _wait_awake(t.url, t.provider.cfg, wake)
            except ModelLoading as e:
                gone = e
                attempts.append({"tier": t.name, "why": t.why, "ok": False, "error": str(e)})
                record(cfg, t.why, "unavailable")
                if not cfg.get("direction"):
                    log(f"{label}: {t.name} tier skipped ({e})")
                continue
            finally:
                if budget:  # loading is not the time to think: the question keeps its own
                    budget.deadline += time.monotonic() - before
            up, model = probe(t.url, detect_timeout(cfg), strict=False, wake=wake)
            if not up:
                gone = gone or ConnectionError()
                attempts.append({"tier": t.name, "why": t.why, "ok": False, "error": f"endpoint down at {t.url}"})
                record(cfg, t.why, "unavailable")
                if not cfg.get("direction"):
                    log(f"{label}: {t.name} tier skipped (endpoint down at {t.url})")
                continue
            if model and t.provider.cfg.get("model") in (None, "", "local"):
                t.provider.cfg = {**t.provider.cfg, "model": model}
        if budget:
            remaining = budget.deadline - time.monotonic()
            if remaining <= 0:
                break
            budget.remaining -= 1
            t.provider.cfg = {**t.provider.cfg, "timeout": remaining, "max_retries": 0}
        model = t.provider.cfg.get("model") or None
        try:
            got = ask_json_detail(t.provider, system, user, schema, check, retries=0 if budget else retries)
        except NoRoom as e:
            full = e
            if budget and not t.provider.sent:
                budget.remaining += 1  # nothing was asked
            record(cfg, t.why, "no room", t.provider.sent, t.provider.version, e.rows, model)
            attempts.append({"tier": t.name, "why": t.why, "ok": False, "error": str(e)[:300], "url": t.url, "model": model})
            if not cfg.get("direction"):
                log(f"{label}: {t.name} tier passed over ({e})")
            continue
        except (LLMError, TimeoutError, OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            if not isinstance(e, LLMError) and not cfg.get("routing"):
                raise
            record(
                cfg,
                t.why,
                "failed",
                t.provider.sent and not isinstance(e, ProviderUnavailable),
                t.provider.version or model,
                t.provider.skills,
                model,
            )
            if t.url and isinstance(e, NoAnswer):
                gone = e
            msg = str(e)[:300] if isinstance(e, LLMError) else type(e).__name__
            attempts.append(
                {
                    "tier": t.name,
                    "why": t.why,
                    "ok": False,
                    "error": msg,
                    "url": t.url,
                    "model": model,
                    "constraint": dict(t.provider.constraint),
                }  # fmt: skip
            )
            if not cfg.get("direction"):
                log(f"{label}: {t.name} tier proposal rejected ({msg}; constraint {t.provider.constraint['mode']})")
            continue
        attempts.append(
            {
                "tier": t.name,
                "why": t.why,
                "ok": True,
                "url": t.url,
                "model": model,
                "tries": got.tries,
                "constraint": got.constraint,
            }  # fmt: skip
        )
        record(cfg, t.why, "accepted", t.provider.sent, t.provider.version or model, t.provider.skills, model)
        why = f"{t.name} tier proposal passed validation ({t.why}; constraint {got.constraint['mode']}: {got.constraint['why']})"
        provider = str(t.provider.cfg.get("provider") or "")
        seed = t.provider.cfg.get("seed") if provider in SEEDED else None
        digest = prompt_digest(t.provider.system or system, t.provider.user if cfg.get("talk") else user, schema)
        return TierAnswer(
            got.data,
            t.name,
            why,
            attempts,
            url=t.url,
            model=model,
            provider=provider,
            seed=seed,
            prompt=digest,
            provider_version=t.provider.version,
            skills=t.provider.skills,
        )
    fails = "; ".join(f"{a['tier']}: {a['error']}" for a in attempts)
    why = f"no valid model proposal ({fails})" + (f"; {note}" if note else "")
    if gone is not None:
        _missed(cfg, gone)
    if full is None:
        record(cfg, "rules", "fallback")
    elif not splits:
        why = _stopped(cfg, full)
    return TierAnswer(None, None, why, attempts, no_room=full is not None)


def halves(rows: list) -> list[list]:
    """Two parts of a list in its order; none when there is nothing left to part."""
    return [rows[: len(rows) // 2], rows[len(rows) // 2 :]] if len(rows) > 1 else []


def in_parts(
    ask: Callable[[Any, bool], TierAnswer],
    request: Any,
    join: Callable[[list[Any]], Any],
    split: Callable[[Any], list] = halves,
) -> TierAnswer:
    """``ask(request, splits)``; where no service has room for the skills beside it, the same for each part of
    ``split(request)``, every part with the skills, and the replies put together by ``join``. All parts or nothing."""
    parts = split(request)
    answer = ask(request, bool(parts))
    if answer.data is not None or not answer.no_room or not parts:
        return answer
    got = []
    for part in parts:
        got.append(in_parts(ask, part, join, split))
        if got[-1].data is None:
            return got[-1]
    log(f"llm: read in {len(got)} parts, so that the editing skills fit beside each")
    tried = [*answer.attempts, *(a for g in got for a in g.attempts)]
    return replace(got[-1], data=join([g.data for g in got]), attempts=tried)


# The reply cache wraps both entry points (``rushes.reply_cache``): recorded per run, answered from it under --replay.
from . import reply_cache as _reply_cache  # noqa: E402

ask_json = _reply_cache.cached_ask_json(ask_json)
ask_tiers = _reply_cache.cached_ask_tiers(ask_tiers)
