"""One destination-approved Hugging Face install per studio or shared worker.

The sending studio names an export. The receiving studio independently resolves
the revision and shows its owner the exact files, even under standing permission.
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .. import hf_access, model_devices, model_hub, model_tests, models, origin, profiles
from ..cache import RunLock
from ..contract import RushesError
from ..model_hub import Export, Refused
from . import hf_oauth

MESSAGES = {
    "waiting": "Review the download in Local models on the other computer.",
    "review": "Another computer is asking to install this model here.",
    "downloading": "Downloading and checking the files.",
    "paused": "The download is paused.",
    "testing": "Trying the built-in sample.",
    "passed": "The model is installed and passed its test.",
    "failed": "The download or test failed. Check the files and free space or choose a smaller model.",
    "cancelled": "The installation stopped. Your previous choice is unchanged.",
    "browser": "Finish signing in on Hugging Face, then return here.",
    "checking": "Checking access on Hugging Face.",
    "signin": "This model needs access on Hugging Face.",
    "terms": "Review the terms on Hugging Face. Rushes will check access again.",
    "device": "Confirm the code on Hugging Face.",
}
END = {"passed", "failed", "cancelled"}
FIELDS = {"job", "repo", "revision", "model"}
INVALID = "Check the model and computer again."


@dataclass
class Task:
    export: Export
    profile: profiles.Profile
    review: dict
    where: str
    computer: str = "local"
    pair: str = ""
    id: str = field(default_factory=lambda: secrets.token_hex(8))
    created: float = field(default_factory=time.monotonic)
    state: str = "review"
    done: int = 0
    error: str = ""
    expires: float = field(default_factory=lambda: time.monotonic() + 300)
    cancel: threading.Event = field(default_factory=threading.Event)
    resume: threading.Event = field(default_factory=threading.Event)
    grant: hf_access.Grant | None = field(default=None, repr=False)
    save: bool = False
    store_available: bool = False
    user_code: str = ""
    verification_uri: str = ""
    remote_browser: bool = False
    running: bool = False
    check: threading.Event = field(default_factory=threading.Event)

    def status(self) -> dict:
        data = dict(id=self.id, state=self.state, done=self.done, size=self.export.model.size)
        if self.state == "signin":
            data["browser"] = bool(hf_access.CLIENT_ID) if self.computer == "local" else self.remote_browser
        if self.state == "device":
            data.update(user_code=self.user_code, verification_uri=self.verification_uri)
        return data

    def view(self) -> dict:
        return dict(
            **self.status(),
            message=self.error or MESSAGES[self.state],
            where=self.where,
            computer=self.computer,
            job=self.export.model.job,
            model=self.export.model.model,
            repo=self.export.repo,
            active=self.state not in END,
            signed_in=hf_access.saved() or self.grant is not None,
            store_available=self.store_available,
            **({"review": self.review} if self.state == "review" else {}),
        )


class HubModels:
    def __init__(self, worker: Any = None):
        self.worker = worker
        self.lock = worker.active_lock if worker else threading.RLock()
        self.task: Task | None = None

    def busy(self) -> bool:
        return bool(self.task and self.task.running and self.task.state in ("testing", "downloading", "cancelled"))

    def owners(self) -> set[str]:
        with self.lock:
            t = self._current()
            return {t.pair} if t and t.pair and t.state not in END else set()

    def _current(self) -> Task | None:
        t = self.task
        if t and t.state == "review" and t.expires <= time.monotonic():
            self.stop()
        return t

    def stop(self, pair_id: str | None = None) -> None:
        with self.lock:
            t = self.task
            if t and (pair_id is None or t.pair == pair_id) and t.state not in END:
                t.cancel.set()
                t.grant = None
                t.check.set()
                t.resume.set()
                t.state = "cancelled"

    def _devices(self, profile: profiles.Profile) -> list[dict]:
        if not self.worker:
            return model_devices.readings(profile)
        offered = self.worker.health()["engines"]
        d = model_devices.worker_reading(offered)
        if not d:
            raise Refused(INVALID)
        return [dict(d, id="local", name="This computer", online=True, busy=False, paired=False)]

    def _prepare(self, profile: profiles.Profile, body: dict, pair: str = "") -> Task:
        export = model_hub.inspect(body["job"], body["repo"], body["revision"])
        if export.model.model != body["model"] or export.revision != body["revision"]:
            raise Refused(model_hub.CHANGED)
        review = export.view(profile, self._devices(profile))
        computer = body.get("computer", "local")
        target = next((d for d in review["targets"] if d["computer"] == computer and d["can_install"]), None)
        if not target:
            raise Refused(INVALID)
        return Task(export, profile, review, target["where"], computer, pair)

    def _admit(self, t: Task) -> None:
        w = self.worker
        if w and (
            w._closed
            or w.active
            or w.running
            or w.trials.busy()
            or w.preparation.downloading()
            or w.busy_check()
            or not any(p["id"] == t.pair for p in w.pairing.pairs())
        ):
            raise Refused("This computer is busy. Check again when the current job finishes.")

    def _start(self, t: Task) -> None:
        self._admit(t)
        if t.export.gated and not t.grant:
            t.store_available = hf_access.available()
            t.state = "signin"
            return
        t.state = "checking" if t.grant else "downloading"
        t.resume.set()
        t.running = True
        threading.Thread(target=self._supervise, args=(t,), daemon=True).start()

    def _oauth(self, t: Task, save: bool, *, device: bool = False) -> None:
        if not hf_access.CLIENT_ID or t.state != "signin":
            raise Refused(INVALID)
        self._admit(t)
        t.state, t.error, t.save = "checking" if device else "browser", "", save

        def show(code: str, url: str) -> None:
            with self.lock:
                if not t.cancel.is_set():
                    t.user_code, t.verification_uri, t.state = code, url, "device"

        def finish() -> None:
            grant = None
            try:
                grant = hf_oauth.device(t.cancel, show) if device else hf_oauth.browser(t.cancel)
                with self.lock:
                    if not t.cancel.is_set() and self.task is t:
                        t.grant = grant
                        self._start(t)
                        return
            except Exception:  # noqa: BLE001 - OAuth failures never include provider response text
                with self.lock:
                    if not t.cancel.is_set():
                        t.state, t.error, t.grant = "signin", hf_access.AGAIN, None
            hf_oauth.revoke(grant)

        threading.Thread(target=finish, daemon=True).start()

    def _renew(self, t: Task) -> hf_access.Grant:
        old = t.grant
        if t.cancel.is_set() or not old:
            raise Refused(hf_access.AGAIN)
        new = hf_oauth.renew(old)
        with self.lock:
            if t.cancel.is_set():
                raise InterruptedError
            if new is not old:
                t.grant = new
                if t.save:
                    hf_access.keep(new)
            return new

    def _supervise(self, t: Task) -> None:
        try:
            result = self._run(t)
        except Refused as exc:
            state = "signin" if t.export.gated and str(exc) in (hf_access.LOCKED, hf_access.AGAIN) else "failed"
            result = state, str(exc)
        except Exception:  # noqa: BLE001 - never expose a loader, HTTP or system error
            result = "failed", ""
        with self.lock:
            if result and not t.cancel.is_set():
                t.state, t.error = result
            t.grant = None
            t.running = False

    def _run(self, t: Task) -> tuple[str, str] | None:
        export = t.export
        if export.gated:
            while True:
                if t.cancel.is_set() or not t.grant:
                    return
                if hf_access.allowed(export.repo, self._renew(t)):
                    break
                with self.lock:
                    if t.cancel.is_set():
                        return
                    t.state = "terms"
                t.check.wait(15)
                t.check.clear()
            with self.lock:
                if t.cancel.is_set() or not t.grant:
                    return
                if t.save:
                    hf_access.keep(t.grant)
                self._admit(t)
                t.state = "downloading"
        current = model_hub.inspect(
            export.model.job, export.repo, export.revision, token=self._renew(t).access if export.gated else ""
        )
        if current != export:
            raise Refused(model_hub.CHANGED)
        d = self._devices(t.profile)[0]
        target = export._target(t.profile, d)
        if not target["can_install"]:
            raise Refused(target["reason"])
        entry = export.entry()
        partial = {}

        def progress(_mid: str, name: str, n: int, total: int) -> None:
            if name:
                partial[name] = n
                t.done = sum(partial.values())
            if not t.resume.is_set():
                t.resume.wait()
                models._room(models.remaining(entry["id"], registry=[entry]))
            if t.cancel.is_set():
                raise InterruptedError

        def authorize(request: Any) -> None:
            # urllib drops unredirected headers even on a redirect to a file CDN.
            if (
                not t.grant
                or t.cancel.is_set()
                or not request.full_url.startswith(f"{model_hub.SITE}/{export.repo}/resolve/{export.revision}/")
            ):
                raise Refused(hf_access.AGAIN)
            request.add_unredirected_header("Authorization", "Bearer " + self._renew(t).access)

        with RunLock(models.models_dir()):
            progress("", "", 0, 0)
            models.fetch(
                entry["id"],
                registry=[entry],
                progress=progress,
                retry=lambda once, _: once(),
                authorize=authorize if export.gated else None,
            )
        while True:
            t.resume.wait()
            with self.lock:
                if t.cancel.is_set():
                    return
                if not t.resume.is_set():
                    continue
                self._admit(t)
                t.state = "testing"
                t.done = export.model.size
                break
        model_tests.check(export.model, d, target["backend"], timed=False, cancel=t.cancel)
        return "passed", ""

    def paired(self, pair_id: str, body: dict) -> dict:
        """An authenticated peer cannot consent, change the file list or supply credentials."""
        w = self.worker
        if not (
            w
            and pair_id
            and w.lan_only
            and w.pairing
            and not w._closed
            and not origin.guarded()
            and any(p["id"] == pair_id for p in w.pairing.pairs())
        ):
            raise Refused(INVALID)
        if set(body) == FIELDS:
            with self.lock:
                old = self._current()
                if old and (old.state not in END or old.running):
                    if old.pair == pair_id and all(old.review[k] == body[k] for k in FIELDS):
                        return self._wire(old)
                    raise Refused(INVALID)
            # The sender's profile switches never travel. This only enables a sample on the receiver.
            profile = profiles.load(
                "base",
                overrides=[
                    "matte.enabled=true",
                    "bokeh.enabled=true",
                    "depth.engine=depth/vda-small",
                    "thumbnails.style=face",
                    "thumbnails.count=1",
                ],
            )
            t = self._prepare(profile, body, pair_id)
            with self.lock:
                if self.task is not old or w._closed or not any(p["id"] == pair_id for p in w.pairing.pairs()):
                    raise Refused(INVALID)
                self.task = t
                return self._wire(t)
        with self.lock:
            t = self._current()
            if not t or t.pair != pair_id or set(body) != {"id", "action"} or t.id != body["id"]:
                raise Refused(INVALID)
            if body["action"] != "status":
                self._control(t, body["action"])
            return self._wire(t)

    @staticmethod
    def _wire(t: Task) -> dict:
        row = t.status()
        if t.state == "browser":
            row["state"] = "waiting"
        return row

    def _control(self, t: Task, action: str) -> None:
        if action == "device":
            self._oauth(t, False, device=True)
        elif action == "cancel":
            self.stop()
        elif action == "pause" and t.state == "downloading":
            t.resume.clear()
            t.state = "paused"
        elif action == "resume" and t.state == "paused":
            self._admit(t)
            t.state = "downloading"
            t.resume.set()
        elif action == "retry" and t.state == "failed":
            t.error = ""
            if t.pair:
                t.expires = time.monotonic() + 300
                t.state = "review"
            else:
                self._start(t)
        else:
            raise Refused(INVALID)

    def _remote(self, t: Task, action: str) -> dict:
        from .. import paired_hub, workers  # noqa: PLC0415

        body = {k: t.review[k] for k in FIELDS} if action == "install" else {"id": t.id, "action": action}
        try:
            reply = paired_hub.post(t.computer, body)
        except workers.PairError:
            raise Refused("Could not reach that computer. Check the pairing or choose this computer.") from None
        if action != "install" and reply["id"] != t.id:
            raise Refused(INVALID)
        t.id, t.state, t.done = reply["id"], reply["state"], reply["done"]
        t.remote_browser = reply.get("browser", False)
        t.user_code = reply.get("user_code", "")
        t.verification_uri = reply.get("verification_uri", "")
        if t.state in ("review", "terms"):
            t.state = "waiting"
        return t.view()

    def answer(self, profile: profiles.Profile, body: dict) -> dict:
        if origin.guarded() or not all(isinstance(v, str) or (k == "save" and type(v) is bool) for k, v in body.items()):
            raise Refused(INVALID)
        action = body.get("action", "")
        if action == "search" and set(body) - {"cursor"} == {"job", "query", "action"}:
            return model_hub.search(profile, self._devices(profile), body["job"], body["query"], body.get("cursor", ""))
        if action == "install" and set(body) == FIELDS | {"computer", "approval", "action"}:
            t = self._prepare(profile, body)
            with self.lock:
                if self.task and (self.task.state not in END or self.task.running):
                    raise Refused("Wait for the other installation or cancel it.")
                if t.review["approval"] != body["approval"]:
                    raise Refused(model_hub.CHANGED)
                if t.computer != "local":
                    self._remote(t, action)
                else:
                    self._start(t)
                self.task = t
                return t.view()
        with self.lock:
            t = self._current()
            if body == {"action": "signout"}:
                active = None
                if t and t.computer == "local" and t.export.gated:
                    active = t.grant
                    self.stop()
                saved = hf_access.forget()
                hf_oauth.revoke(saved)
                if active != saved:
                    hf_oauth.revoke(active)
                return t.view() if t else {"state": "idle", "message": ""}
            if body == {"action": "status"}:
                if not t:
                    return {"state": "idle", "message": "", "signed_in": hf_access.saved(), "browser": bool(hf_access.CLIENT_ID)}
                if t.computer != "local" and t.state not in END:
                    return self._remote(t, action)
                return t.view()
            if not t or body.get("id") != t.id:
                raise Refused(INVALID)
            if t.computer == "local" and t.export.gated:
                if t.state == "terms" and set(body) == {"action", "id"} and action == "check":
                    t.check.set()
                    return t.view()
                if action == "browser" and set(body) == {"action", "id", "save"} and type(body["save"]) is bool:
                    self._oauth(t, body["save"])
                    return t.view()
                if t.state == "signin" and action in ("token", "local", "saved"):
                    keys = {"action", "id"} if action == "saved" else {"action", "id", "save"}
                    if action == "token":
                        keys.add("token")
                    if set(body) != keys or type(body.get("save", False)) is not bool:
                        raise Refused(INVALID)
                    if action == "token":
                        grant = hf_access.Grant(body["token"].strip())
                    else:
                        grant = hf_access.read() if action == "saved" else hf_access.existing()
                    t.save, t.grant, t.error = action == "saved" or body.get("save", False), grant, ""
                    self._start(t)
                    return t.view()
            if (
                action == "allow"
                and t.state == "review"
                and body == {"action": "allow", "id": t.id, "approval": t.review["approval"]}
            ):
                self._start(t)
                return t.view()
            if set(body) != {"action", "id"} or action not in ("cancel", "pause", "resume", "retry", "device"):
                raise Refused(INVALID)
            if t.computer != "local":
                if action == "device" and not (t.state == "signin" and t.remote_browser):
                    raise Refused(INVALID)
                return self._remote(t, action)
            self._control(t, action)
            return t.view()


def answer(local: HubModels, sharing: Any, name: str, dirs: list[str], body: dict) -> dict:
    """Only a local owner can accept incoming requests or start a new search."""
    try:
        profile = profiles.load(name, dirs)
        incoming = sharing.worker.model_hub if sharing else None
        if body == {"action": "signout"} and incoming and incoming.task and incoming.task.export.gated:
            result = incoming.answer(profile, body)
            if not local.task or local.task.state in END:
                return result
        if (
            incoming
            and incoming.task
            and (
                body.get("id") == incoming.task.id
                or (
                    body.get("action") == "status"
                    and (
                        not local.task
                        or (local.task.state in END and (incoming.owners() or incoming.task.created > local.task.created))
                    )
                )
            )
        ):
            return incoming.answer(profile, body)
        return local.answer(profile, body)
    except (ValueError, OSError, TypeError, profiles.ProfileError) as exc:
        raise RushesError(
            "usage", str(exc) if isinstance(exc, Refused) else INVALID, fix="Check Local models and try again."
        ) from None
