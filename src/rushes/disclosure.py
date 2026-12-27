"""Disclosure (INV-54): what may leave the machine, checked before it does.

Transcript text (or any payload built from the take) sent to a hosted model, to a model or generation server off
loopback, to a signed-in CLI, or to the agent program of ``rushes agent`` / ``rushes mcp`` as a tool result
(``rushes.agent.gate``) is a disclosure. ``refusal`` runs local discovery first (the text detectors of
``rushes.detect`` over the whole transcript and over the outgoing payload, a coverage record) and refuses while the
transcript is unchecked, either holds a secret or a personal datum, a payload holds pictures of the footage without
complete OCR coverage, or the project is restricted (``rushes.privacy``). It fails closed: with no run bound it refuses. The
pipeline binds every stage run (``rushes.pipeline.RUN``); a command that sends take data outside a stage binds its
own (``bound``). A model on loopback under the user's control is not a disclosure.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
from collections.abc import Generator, Iterator
from typing import TYPE_CHECKING

from .artifacts import read_artifact
from .privacy import _scan, restricted, transcript_digest

if TYPE_CHECKING:
    from pathlib import Path

    from .pipeline import Ctx

DETECTOR = "rushes.scan.text/1"  # the built-in patterns and scan.words; gitleaks is recorded beside it
FRAMES_KEY = "frames_base64"  # thumbnail and draft images, including multimodal requests, need OCR coverage
_COVERAGE: dict[tuple, dict] = {}  # (transcript bytes digest, policy) -> its coverage record

# Every function that sends something off this machine, and how it is cleared. tests/test_disclosure.py finds every
# network call in the package and fails for one missing here, so a new outbound path cannot skip the check.
# "gated:<function>": that function calls ``refusal`` before the request; anything else says why it is no disclosure.
OUTBOUND = {
    "rushes.llm:Provider._openai": "gated:rushes.llm:Provider.complete",
    "rushes.llm:Provider._openai.post": "gated:rushes.llm:Provider.complete",
    "rushes.llm:Provider._anthropic": "gated:rushes.llm:Provider.complete",
    "rushes.reply_cache:_props": "no take data: GET <url>/props",
    "rushes.skill_guides:_tokens": "loopback only: count the request with the selected local model",
    "rushes.llm:probe": "no take data: GET <url>/models",
    "rushes.wake:Model._load": "no take data: GET <url>/models, answered when the model is there",
    "rushes.wake:Model._one_token": "no take data: one fixed word, so that a sleeping model loads",
    "rushes.wake:Model._open": "no take data: sends the two requests above",
    "rushes.llm:<module>": "no take data: builds the loopback opener",
    "rushes.net:opener": "no take data: builds the opener of every request that may carry a key",
    "rushes.cards:_fetch_once": "fetches the public page a source card cites (GET; the cited URL is the only take data)",
    "rushes.publish.youtube:_service": "signs in for a publish the user asked for",
    "rushes.publish.youtube:upload": "publishes the rendered master the user asked to publish; it holds no prohibited span",
    "rushes.agent.text:complete": "gated:rushes.llm:Provider.complete",
    "rushes.generate.builtin:OpenAICompatibleProvider.generate": "gated:rushes.generate.builtin:OpenAICompatibleProvider.generate",
    "rushes.generate.builtin:ManifestCliProvider.generate": "gated:rushes.generate.builtin:ManifestCliProvider.generate",
    "rushes.generate.cli_voice:CliVoiceProvider.generate": "starts the text-to-speech program on this computer that the "
    "person's own style names, with the words it is to speak",
    "rushes.generate.builtin:_download_image": "no take data: downloads a generated image",
    "rushes.generate.wangp:McpClient._post": "gated:rushes.generate.wangp:McpClient._post",
    "rushes.generate.wangp:<module>": "no take data: imports http.client for its exception types",
    "rushes.generate.wangp:_opener": "no take data: builds the opener _post uses",
    "rushes.generate.wangp:_download": "no take data: downloads a rendered clip",
    "rushes.generate.lumen:install": "no take data: downloads a tool archive",
    "rushes.deps:_get": "no take data: version check",
    "rushes.deps:_remote_size": "no take data: version check",
    "rushes.newest:_ask": "no take data: asks GitHub for the newest release, when the person asks or switched that on",
    "rushes.examples:_download": "no take data: downloads example footage",
    "rushes.models:_download": "no take data: downloads model weights",
    "rushes.speech_model:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.speech_model:_fetch": "no take data: downloads the speech model's small files",
    "rushes.speech_model:_weights": "no take data: downloads the speech model's weights",
    "rushes.tools:fetch_node": "no take data: downloads a tool",
    "rushes.tools:install_deepfilternet": "no take data: downloads a tool",
    # an agent program's model sees what the Rushes tools return; files the program opens by itself are not covered
    "rushes.agent.headless:HeadlessCLI._run": "gated:rushes.agent.tools:call_tool",
    "rushes.agent.claude_code:ClaudeCode": "gated:rushes.agent.tools:call_tool",
    "rushes.agent.claude_code:build_argv": "gated:rushes.agent.tools:call_tool",
    "rushes.agent.codex:Codex": "gated:rushes.agent.tools:call_tool",
    "rushes.agent.codex:build_argv": "gated:rushes.agent.tools:call_tool",
    "rushes.agent.fake:FakeAgent": "no model: plays a script of tool calls on this machine",
    # `rushes skills install --agent claude|codex|...`: the agent's name only picks its skills folder; nothing starts
    "rushes.skills_install:destination": "no program started: the agent name picks its skills folder",
    "rushes.skills_install:install": "no program started: copies bundled skills into the agent's skills folder",
    "rushes.cli:build_parser": "no program started: the agent names are choices of `rushes skills install --agent`",
    "rushes.engines.remote:Client._req": "gated:rushes.engines.remote:Client._req",
    "rushes.engines.remote:Client._open": "gated:rushes.engines.remote:Client._req",
    "rushes.engines.remote:<module>": "no take data: imports http.client for its exception types",
    "rushes.examples:<module>": "no take data: imports http.client for its exception types",
    "rushes.models:<module>": "no take data: imports http.client for its exception types",
    "rushes.util:<module>": "no take data: imports http.client for its exception types",
    "rushes.lan:<module>": "no take data: the connection that accepts only a paired worker's own certificate",
    "rushes.lan:opener": "no take data: builds the opener rushes.workers:_post and Client._open use",
    # finding footage: the words the person or their agent searches with, checked for secrets and private data by
    # ``footage.find.clean_words``; then only addresses a library gave. Never by itself, never for a private project.
    "rushes.footage.net:<module>": "no connection: imports http.client for its connection and exception types",
    "rushes.footage.net:_connect": "the search words to a public library, or a request for a file it named",
    "rushes.hub:<module>": "no take data: imports http.client for its connections and exception types",
    # every request to the hub, shared styles and the account: ``hub._on`` refuses while shared styles are off, except to
    # end a sign-in the person ended (that one token or code is all it sends). A publish is shown and confirmed first.
    "rushes.hub:_ask_once": "no take data: shared styles and the account, when the user asks; off: rushes profile hub off",
    "rushes.readiness:<module>": "no connection: http.client is imported only for the name of its error",
    "rushes.workers:<module>": "no connection: http.client is imported only for the name of its error",
    "rushes.telemetry:_post": "no take data: a usage report checked against telemetry.schema.json; not called without an address",
    "rushes.workers:_post": "no take data: pairing messages (code proof, names, token) to a computer the user typed in",
}


@contextlib.contextmanager
def bound(ctx: Ctx) -> Iterator[None]:
    """Disclosure checks in this block are made against ``ctx``'s run. The pipeline binds every stage run; a command
    that sends take data outside a stage (``rushes feedback apply --propose``) binds its own."""
    from .pipeline import RUN  # noqa: PLC0415

    token = RUN.set(ctx)
    try:
        yield
    finally:
        RUN.reset(token)


def current() -> Ctx | None:
    from .pipeline import RUN  # noqa: PLC0415

    return RUN.get()


def policy_revision(ctx: Ctx) -> str:
    """Digest of the scan settings the detectors ran with."""
    keys = ("scan.secrets", "scan.pii", "scan.words")
    return hashlib.sha256(json.dumps([ctx.p(k) for k in keys], default=str).encode()).hexdigest()[:16]


def _text_hits(ctx: Ctx, text: str) -> tuple[list[str], str]:
    """Rules the local detectors find in ``text`` (secrets and personal data always, whatever ``scan.secrets`` /
    ``scan.pii`` say, and ``scan.words``), and the gitleaks state."""
    from .detect import gitleaks_scan, scan_text  # noqa: PLC0415

    found, state = gitleaks_scan(text)
    return sorted({_rule(h) for h in scan_text(text, True, True, ctx.p("scan.words")) + found}), state


def _rule(hit: dict) -> str:
    """The rule's name for a reason; a ``scan.words`` entry is itself the private word, so it is never named."""
    return "scan.words" if hit["kind"] == "word" else hit["rule"]


def transcript_coverage(ctx: Ctx) -> dict:
    """Local discovery over the transcript, as a coverage record: source (transcript digest), member, modality,
    interval, detectors (``gitleaks``: absent / ran / failed), policy revision, state (``complete``; ``failed``
    without a transcript or when gitleaks failed) and the hits as ``[sentence id, rule]`` (never the matched text;
    id None for a hit found only across sentence boundaries)."""
    p = ctx.w("sentences.json")
    rec = {"member": "main", "modality": "transcript", "detector": DETECTOR, "policy": policy_revision(ctx)}
    if not p.exists():
        return rec | {"source": None, "interval": None, "gitleaks": None, "state": "failed", "hits": []}
    raw = p.read_bytes()
    key = (hashlib.sha256(raw).hexdigest(), rec["policy"], str(ctx.p("scan.words")))
    if key in _COVERAGE:  # the same transcript bytes and settings: discovery already ran in this process
        return dict(_COVERAGE[key])
    sents = read_artifact(p, "sentences")
    hits: list[list] = []
    for s in sents:
        hits += [[int(s["id"]), rule] for rule in _text_hits_patterns(ctx, s.get("text", ""))]
    # across sentence boundaries too: a number read out with a pause is split over two sentences
    joined_rules, gl = _text_hits(ctx, " ".join(s.get("text", "") for s in sents))
    hits += [[None, rule] for rule in joined_rules if not any(h[1] == rule for h in hits)]
    span = [min(float(s["t0"]) for s in sents), max(float(s["t1"]) for s in sents)] if sents else [0.0, 0.0]
    state = "failed" if gl == "failed" else "complete"
    _COVERAGE[key] = rec | {"source": transcript_digest(sents), "interval": span, "gitleaks": gl, "state": state, "hits": hits}
    return dict(_COVERAGE[key])


def _text_hits_patterns(ctx: Ctx, text: str) -> list[str]:
    from .detect import scan_text  # noqa: PLC0415

    return sorted({_rule(h) for h in scan_text(text, True, True, ctx.p("scan.words"))})


def ocr_complete(ctx: Ctx) -> bool:
    """Whether every picture rush has complete OCR coverage (never true for sampled OCR)."""
    cov = (_scan(ctx).get("coverage") or {}).get("ocr") or {}
    return bool(cov) and all(v == "complete" for v in cov.values())


def words_of(doc: object, skip: frozenset[str] = frozenset()) -> str:
    """The words of a request, for ``refusal``. A number that Rushes set itself, such as a random seed, says nothing about
    anybody and reads like a phone number often enough to stop honest work. ``skip``: fields whose value is not ours."""
    found: list[str] = []
    stack = [doc]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            found += [str(k) for k in node]
            stack += [v for k, v in node.items() if k not in skip]
        elif isinstance(node, (list, tuple)):
            stack += node
        elif isinstance(node, str):
            found.append(node)
    return "\n".join(found)


_STYLE: contextvars.ContextVar[bool] = contextvars.ContextVar("rushes_words_of_the_style", default=False)


@contextlib.contextmanager
def words_of_the_style() -> Generator[None, None, None]:
    """What is asked in this block was written by the person in their style, before anybody read the recording: nothing of the
    take is in it. While there is no transcript yet only the request itself is checked; once there is one, everything is."""
    token = _STYLE.set(True)
    try:
        yield
    finally:
        _STYLE.reset(token)


_MADE: contextvars.ContextVar[bool] = contextvars.ContextVar("rushes_pictures_made_here", default=False)


@contextlib.contextmanager
def pictures_made_here() -> Generator[None, None, None]:
    """Every picture sent in this block was made by a service from a request in words (``rushes.storyboard.made``): nothing of
    the footage is in it, so the OCR of the footage says nothing about it. All other checks stay."""
    token = _MADE.set(True)
    try:
        yield
    finally:
        _MADE.reset(token)


def _elsewhere(ctx: Ctx, transcript: Path) -> dict:
    from .pipeline import Ctx as Run  # noqa: PLC0415

    return transcript_coverage(Run(take=ctx.take, outdir=transcript.parent.parent, profile=ctx.profile, apply_take_profile=False))


def refusal(target: str = "api_model", ctx: Ctx | None = None, text: str | None = None) -> str | None:
    """Why ``target`` may not receive this run's data (None: it may). Fails closed: with no run bound there is nothing
    to check against, so it refuses. ``text``: the payload itself, which is checked as well (what leaves is checked,
    not only the transcript it came from); a payload holding pictures (``FRAMES_KEY``) also needs complete OCR
    coverage, unless Rushes had them made (``pictures_made_here``)."""
    ctx = ctx or current()
    if ctx is None:
        return f"no take is bound to this call, so nothing can be checked before it goes to the {target}"
    rec = transcript_coverage(ctx)
    early = _STYLE.get() and text is not None and not ctx.w("sentences.json").exists()
    if early:  # not read in this run, but perhaps in another of the same take: what is known to be private stays so
        others = [
            _elsewhere(ctx, p) for n in ("", "work/storyboard/") for p in ctx.take.glob(f"_rushes/*/{n}work/sentences.json")
        ]
        rec = next((r for r in others if r["hits"] or r["state"] != "complete"), rec)
        early = rec["source"] is None
    if rec["state"] != "complete" and not early:
        why = "gitleaks failed" if rec.get("gitleaks") == "failed" else "no work/sentences.json yet"
        return f"the transcript is unchecked ({why}), so nothing may go to the {target}"
    if rec["hits"]:
        what = ", ".join(
            f"sentence {sid} ({rule})" if sid is not None else f"the transcript ({rule})" for sid, rule in rec["hits"][:5]
        )
        return f"local discovery found secrets or personal data in {what}"
    if text is not None:
        rules, state = _text_hits(ctx, text)
        if rules or state == "failed":
            return f"the outgoing text holds secrets or personal data ({', '.join(rules) or 'gitleaks failed'})"
        if FRAMES_KEY in text and not _MADE.get() and not ocr_complete(ctx):
            return "the request holds pictures, and OCR coverage of the take is not complete (sampled at best)"
    if why := restricted(ctx):
        return f"the project is restricted ({why})"
    return None
