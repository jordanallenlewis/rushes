"""The public identity of weights for a single job, shared by the editor and the worker.

Invariants:
- Worker approval comes from its own installed files and the decoded request. Test: tests/test_model_worker.py::test_worker_rechecks_files_and_request
- A content digest covers the speech tokenizer as well as the weights. Test: tests/test_model_worker.py::test_helper_changes_the_digest
"""

from __future__ import annotations

from typing import Any

from .. import model_choices, models
from ..contract import RushesError
from ..speech_files import PACKAGES
from .ports import EngineError, required_models

ASR = "asr/faster-whisper"


def decision(profile: Any, family: str, stage: str | None) -> dict:
    job = "thumbnail" if family == "matte" and stage == "thumbnails" else "speech" if family == "asr" else family
    return (getattr(profile, "model_decisions", None) or {}).get(job, {})


def digest(engine_id: str, model: str) -> str:
    """Speech has a separate Hub revision. Registry model revisions are already content digests."""
    if engine_id == ASR:
        from ..speech_model import identity as speech_identity

        return speech_identity(model)["digest"]
    return model_choices.revision(models._entry(model, None))


def identity(choice: dict) -> dict:
    """The only fields a worker receives or reports. Never send a computer name or private reference."""
    model = choice["model"]
    return {"model_id": model, "model_revision": choice["revision"], "model_digest": digest(choice["engine"], model)}


def matches(info: dict, choice: dict) -> bool:
    """A worker has to know this protocol and have the whole set of files at this exact revision."""
    pins = info.get("model_digests")
    if not choice.get("model") or not isinstance(pins, dict):
        return False
    pin = identity(choice)
    return pins.get(pin["model_id"]) == [pin["model_revision"], pin["model_digest"]]


def installed(engine_id: str, ids: tuple[str, ...]) -> dict[str, list[str]]:
    """Include the verified helper files. Keep a single missing or unreadable part out of the offer."""
    pins = {}
    for mid in ids:
        try:
            if engine_id == ASR:
                from .. import speech_model

                if mid not in PACKAGES or not speech_model.cached(mid):
                    continue
                actual = speech_model.identity(mid)
                revision, content = actual["revision"], actual["digest"]
            else:
                models.model_path(mid)
                revision = content = digest(engine_id, mid)
            pins[mid] = [revision, content]
        except (OSError, ValueError, RushesError):
            continue
    return pins


def allowance_mib(engine_id: str, req: Any, backend: str) -> float:
    """Use the same per-model allowance and margin as advice for engines without a frame budget."""
    if backend == "cpu" or engine_id not in (ASR, "depth/vda-small", "audiotag/ced-base"):
        return 0
    from ..model_advice import RAM_GB, SPEECH_GB

    if engine_id == ASR:
        model = str(getattr(req, "model", "")).removesuffix(".en")
        peak = SPEECH_GB.get("large-v3-turbo" if model == "turbo" else model)
    else:
        peak = RAM_GB.get(engine_id.partition("/")[0])
    return (peak + 1) * 1024 if peak else 0


def verify(engine: Any, req: Any, params: dict, backend: str, pin: object) -> dict:
    """Rebuild the model identity from the worker's engine and verified files, disregarding owner preferences."""
    eid = engine.manifest.id
    if eid == ASR:
        mid = getattr(req, "model", "")
        ids = ("large-v3-turbo" if mid == "turbo" else mid,)
    elif eid == "matte/birefnet" and params.get("model", "auto") == "auto":
        ids = ()  # never choose a different variant on this computer
    else:
        ids = required_models(engine, params, backend)
    if len(ids) != 1 or not isinstance(pin, dict) or pin.get("model_id") != ids[0]:
        raise EngineError("bad_input", "The requested model does not match the job.")
    mid = ids[0]
    files = installed(eid, ids).get(mid)
    verified = {"model_id": mid, "model_revision": files[0], "model_digest": files[1]} if files else {}
    if not verified or pin != verified:
        raise EngineError("unavailable", "The selected model files have changed. Install and test this version again.")
    return verified
