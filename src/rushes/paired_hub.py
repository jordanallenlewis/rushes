"""Review a single immutable Hub export on an enabled, directly paired computer.

Every word of the review, the download and the account stay on the receiving computer.
Only the public model reference, progress and a short confirmation code can cross the pair.

Invariants:
- No credentials, addresses or approval can travel in a request. Test: tests/test_paired_hub.py::test_only_a_public_reference_crosses_the_pair
- The receiver requires an authenticated pair over TLS. Test: tests/test_paired_hub.py::test_paired_tls_route
- Only a display code and the official confirmation page can return for sign-in. Test: tests/test_paired_hub.py::test_device_confirmation
"""

from __future__ import annotations

import http.client
import os
import re

from . import model_choices, model_hub, origin, workers
from .engines import remote

PATH = "/v1/hub-model"
VERIFY = "https://huggingface.co/oauth/device"
CODE = re.compile(r"(?:[A-Z0-9]{4,12}|(?=.{5,13}\Z)[A-Z0-9]+-[A-Z0-9]+)")
_UNAVAILABLE = "Could not review this model on the paired computer. Check sharing or choose another computer."
_ID = re.compile("[a-f0-9]{16}")
_ACTIONS = ("status", "pause", "resume", "cancel", "retry", "device")
_STATES = (
    "waiting",
    "review",
    "checking",
    "downloading",
    "testing",
    "paused",
    "failed",
    "passed",
    "cancelled",
    "signin",
    "terms",
    "device",
)


def request(body: dict) -> dict:
    """Both ends check the same short, closed set of fields before any work starts."""
    if not isinstance(body, dict) or not all(isinstance(v, str) for v in body.values()):
        raise ValueError(_UNAVAILABLE)
    if set(body) == {"id", "action"} and _ID.fullmatch(body["id"]) and body["action"] in _ACTIONS:
        return body.copy()
    if set(body) == {"job", "repo", "revision", "model"} and model_hub.SHA.fullmatch(body["revision"]):
        repo = model_hub._repo(body["repo"])
        if (
            "hf_" not in repo.lower()
            and remote.redact_url(repo) == repo
            and any(
                m.family and m.module == "onnxruntime" and m.job == body["job"] and m.model == body["model"]
                for m in model_choices.catalogue()
            )
        ):
            return body.copy()
    raise ValueError(_UNAVAILABLE)


def reply(body: dict, result: dict) -> dict:
    """No free text from the Hub, its sign-in or the remote machine is displayed here."""
    if not isinstance(result, dict):
        raise ValueError(_UNAVAILABLE)
    fields = {"id", "state", "done", "size"}
    if result.get("state") == "signin":
        if type(result.get("browser")) is not bool:
            raise ValueError(_UNAVAILABLE)
        fields.add("browser")
    elif result.get("state") == "device":
        code = result.get("user_code")
        if not isinstance(code, str) or not CODE.fullmatch(code) or result.get("verification_uri") != VERIFY:
            raise ValueError(_UNAVAILABLE)
        fields.update(("user_code", "verification_uri"))
    if (
        set(result) != fields
        or not isinstance(result["id"], str)
        or not _ID.fullmatch(result["id"])
        or result["id"] != body.get("id", result["id"])
        or result["state"] not in _STATES
        or type(result["done"]) is not int
        or type(result["size"]) is not int
        or not 0 <= result["done"] <= result["size"] < 2**63
    ):
        raise ValueError(_UNAVAILABLE)
    return result.copy()


def post(wid: str, body: dict) -> dict:
    """Use the existing pair credential only. A worker can never ask a third computer."""
    try:
        if origin.guarded() or remote.SERVING.get() or os.getenv(remote.SERVING_ENV) or wid in ("", "local", "env"):
            raise ValueError
        data = request(body)
        peer = workers.find(wid)
        if (
            not peer
            or peer.get("sharing") is False
            or not peer.get("token")
            or not peer.get("pin")
            or not peer["url"].startswith("https://")
        ):
            raise ValueError
        url = workers._checked(peer["url"])[0]
        result = workers._post(url, PATH, data, peer["pin"], peer["token"])
        return reply(data, result)
    except (OSError, http.client.HTTPException, workers.PairError, ValueError, TypeError, KeyError, IndexError):
        raise workers.PairError(_UNAVAILABLE) from None
