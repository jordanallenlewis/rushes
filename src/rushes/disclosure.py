"""Disclosure (INV-54): what may leave the machine, checked before it does.

Transcript text (or any payload built from the take) sent to a hosted model, to a model or generation server off
loopback, to a signed-in CLI, or to the agent program of ``rushes agent`` / ``rushes mcp`` as a tool result
(``rushes.agent.gate``) is a disclosure. ``refusal`` runs local discovery first (the text detectors of
``rushes.detect`` over the whole transcript and over the outgoing payload, a coverage record) and refuses while the
transcript is unchecked, either holds a secret or a personal datum, a payload holds pictures without complete OCR
coverage, or the project is restricted (``rushes.privacy``). It fails closed: with no run bound it refuses. The
pipeline binds every stage run (``rushes.pipeline.RUN``); a command that sends take data outside a stage binds its
own (``bound``). A model on loopback under the user's control is not a disclosure.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import re
from collections.abc import Iterator, Sequence
from typing import TYPE_CHECKING

from .artifacts import read_artifact
from .privacy import _scan, restricted, transcript_digest

if TYPE_CHECKING:
    from .pipeline import Ctx

DETECTOR = "rushes.scan.text/1"  # the built-in patterns and scan.words; gitleaks is recorded beside it
FRAMES_KEY = "frames_base64"  # thumbnail and draft images, including multimodal requests, need OCR coverage
_PICTURES: set[tuple[str, str]] = set()  # (policy, digest) of pictures that were read and hold nothing private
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
    "rushes.cards:_fetch_once": "fetches the public page a source card cites (GET; the cited URL is the only take data)",
    "rushes.publish.youtube:_service": "signs in for a publish the user asked for",
    "rushes.publish.youtube:upload": "publishes the rendered master the user asked to publish; it holds no prohibited span",
    "rushes.agent.text:complete": "gated:rushes.llm:Provider.complete",
    "rushes.generate.builtin:OpenAICompatibleProvider.generate": "gated:rushes.generate.builtin:OpenAICompatibleProvider.generate",
    "rushes.generate.builtin:_download_image": "no take data: downloads a generated image",
    "rushes.generate.wangp:McpClient._post": "gated:rushes.generate.wangp:McpClient._post",
    "rushes.generate.wangp:_opener": "no take data: builds the opener _post uses",
    "rushes.generate.wangp:_download": "no take data: downloads a rendered clip",
    "rushes.generate.lumen:install": "no take data: downloads a tool archive",
    "rushes.deps:_get": "no take data: version check",
    "rushes.deps:_remote_size": "no take data: version check",
    "rushes.newest:_ask": "no take data: asks GitHub for the newest release, when the person asks or switched that on",
    "rushes.examples:_download": "no take data: downloads example footage",
    "rushes.models:_download_part": "no take data: downloads model weights",
    "rushes.hf_access:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.hf_access:allowed": "no take data: asks Hugging Face whether the person's account may download a model",
    "rushes.model_hub:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.model_hub:_get": "no take data: reads the public description of a model on Hugging Face",
    "rushes.paired_hub:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.plugin_install:_download": "no take data: downloads a plugin",
    "rushes.serve.hf_oauth:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.serve.hf_oauth:_post": "no take data: exchanges the sign-in code of Hugging Face for its access key",
    "rushes.update_catalogue:<module>": "no connection: http.client is imported only for the names of its errors",
    "rushes.update_catalogue:_fetch": "no take data: reads the signed list of plugin updates",
    "rushes.speech_model:<module>": "no connection: http.client is imported only for the names of its errors",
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
    "rushes.hub:_ask_once": "no take data: shared tastes and the account, when the user asks; off: rushes taste hub off",
    "rushes.paired_trial:<module>": "no connection: imports http.client for its exception type",
    "rushes.readiness:<module>": "no connection: http.client is imported only for the name of its error",
    "rushes.workers:<module>": "no connection: http.client is imported only for the name of its error",
    "rushes.telemetry:_post": "no take data: a usage report checked against telemetry.schema.json; not called without an address",
    "rushes.workers:_post": "no take data: pairing, preparation and built-in model test requests to a selected computer",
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


def pictures_refused(ctx: Ctx, pictures: Sequence[str]) -> str | None:
    """Why these pictures (base64) may not leave: every one is read on this computer first, whole and as it would be sent, and
    what can be read in it goes through the same detectors as the words. Nothing that could not be read is sent."""
    from .stages.scan import _ocr_engine  # noqa: PLC0415

    new = [p for p in pictures if (policy_revision(ctx), hashlib.sha256(p.encode()).hexdigest()) not in _PICTURES]
    if new:
        try:
            engine = _ocr_engine()
        except Exception:  # noqa: BLE001 - whatever keeps it from starting: then nothing is read, and nothing leaves
            engine = None
        if engine is None:
            return "the request holds pictures, and nothing on this computer can read them first (pip install 'rushes[ocr]')"
    for p in new:
        try:
            import numpy as np  # noqa: PLC0415
            from PIL import Image  # noqa: PLC0415

            with Image.open(io.BytesIO(base64.b64decode(p, validate=True))) as im:
                pixels = np.asarray(im.convert("RGB"))[:, :, ::-1]  # as OpenCV reads a frame
            lines = [str(t) for t in getattr(engine(pixels), "txts", None) or ()]
        except Exception as e:  # noqa: BLE001
            return f"a picture of the request could not be read before it leaves ({type(e).__name__})"
        rules, state = _text_hits(ctx, "\n".join(lines))
        split = _text_hits_patterns(ctx, " ".join(lines))  # a number that is broken over two lines
        if rules or split or state == "failed":
            return f"a picture of the request shows secrets or personal data ({', '.join(sorted({*rules, *split})) or 'gitleaks failed'})"
        _PICTURES.add((policy_revision(ctx), hashlib.sha256(p.encode()).hexdigest()))
    return None


def _request_scan_text(ctx: Ctx, text: str) -> str:
    """Leave out the hash of each decision id Rushes made itself, in the copy the detectors read. All else stays."""
    from .contract import RushesError  # noqa: PLC0415
    from .decision_id import HASH_LEN, digest  # noqa: PLC0415

    if ":" not in text:
        return text
    kept: dict[str, str] = {}  # id: what the detectors read in its place
    with contextlib.suppress(OSError, RushesError, ValueError, KeyError, TypeError, AttributeError):
        # MCP checks the same result against both the run and its storyboard transcript.
        work = ctx.outdir.parent if ctx.outdir.parts[-2:] == ("work", "storyboard") else ctx.work
        pack = read_artifact(work / "draft/review.json", "review_pack")
        # The pack counts its decision sections. Shorts and their crop holds are added separately.
        rows = [row for section in (*pack["counts"], "shorts") for row in pack.get(section, [])]
        rows += [crop for short in pack.get("shorts", []) for crop in short.get("crop", [])]
        for row in rows:
            m = re.fullmatch(r"(.+:)([0-9a-f]{%d,64})(-\d{1,4})?" % HASH_LEN, row["id"])
            if m and row.get("key") and digest(row["key"]).startswith(m[2]):  # the row's own content makes this hash
                kept[row["id"]] = m[1]
    with contextlib.suppress(OSError, RushesError, ValueError):
        edits = read_artifact(ctx.take / "edits.json", "edits")
        own = edits.get("profile", {})
        # The row a saved id came from may be gone, so only the exact form of a generated id counts.
        saved = {"trim:": edits.get("keep_trims"), "sfx:": own.get("sound.sfx_mute"), "split:": own.get("cut.straight_joins")}
        for kind, refs in saved.items():
            for ref in refs if isinstance(refs, list) else ():
                if isinstance(ref, str) and re.fullmatch(kind + r"[0-9a-f]{%d}(-\d{1,4})?" % HASH_LEN, ref):
                    kept[ref] = kind
    # Colons and hyphens inside a token belong to it, so a longer name around an id is not that id.
    return re.sub(r"[\w:-]*\w", lambda m: kept.get(m[0], m[0]), text) if kept else text


def refusal(
    target: str = "api_model", ctx: Ctx | None = None, text: str | None = None, pictures: Sequence[str] = ()
) -> str | None:
    """Why ``target`` may not receive this run's data (None: it may). Fails closed: with no run bound there is nothing
    to check against, so it refuses. ``text``: the payload itself, which is checked as well (what leaves is checked,
    not only the transcript it came from). ``pictures``: those of the payload, each read before it leaves
    (``pictures_refused``); a payload that holds pictures otherwise (``FRAMES_KEY``) needs complete OCR coverage of the take."""
    ctx = ctx or current()
    if ctx is None:
        return f"no take is bound to this call, so nothing can be checked before it goes to the {target}"
    rec = transcript_coverage(ctx)
    if rec["state"] != "complete":
        why = "gitleaks failed" if rec.get("gitleaks") == "failed" else "no work/sentences.json yet"
        return f"the transcript is unchecked ({why}), so nothing may go to the {target}"
    if rec["hits"]:
        what = ", ".join(
            f"sentence {sid} ({rule})" if sid is not None else f"the transcript ({rule})" for sid, rule in rec["hits"][:5]
        )
        return f"local discovery found secrets or personal data in {what}"
    if text is not None:
        rules, state = _text_hits(ctx, _request_scan_text(ctx, text))
        if rules or state == "failed":
            return f"the outgoing text holds secrets or personal data ({', '.join(rules) or 'gitleaks failed'})"
        if pictures and not ocr_complete(ctx):  # the scan reads samples of the recording; these are read one by one
            if why := pictures_refused(ctx, pictures):
                return why
        elif FRAMES_KEY in text and not ocr_complete(ctx):
            return "the request holds pictures, and OCR coverage of the take is not complete (sampled at best)"
    if why := restricted(ctx):
        return f"the project is restricted ({why})"
    return None
