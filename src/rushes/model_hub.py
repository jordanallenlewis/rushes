"""Anonymous discovery of Hub exports compatible with the existing offline engines.

An engine's reviewed ONNX graph and helper digests are its format contract. A new
repository or commit may supply these bytes. No task tag, filename or header by
itself proves a graph has the right operators, precision, dimensions or memory use.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import PurePosixPath

from . import model_advice, model_choices, model_origins, models, origin
from .profiles import Profile

SITE = "https://huggingface.co"
TASKS = {
    "face": ("object-detection", "yunet", "OpenCV", "YuNet"),
    "matte": ("image-segmentation", "birefnet", "ZhengPeng7", "BiRefNet"),
    "thumbnail": ("image-segmentation", "birefnet", "ZhengPeng7", "BiRefNet"),
    "align": ("automatic-speech-recognition", "wav2vec2-base-960h", "facebook", "Wav2Vec2ForCTC"),
    "depth": ("depth-estimation", "video-depth-anything", "depth-anything", "VideoDepthAnything"),
    "audiotag": ("audio-classification", "ced-base", "mispeech", "CedForAudioClassification"),
}
REPO = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,95}/[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,95}")
SHA = re.compile("[a-f0-9]{40}")
CURSOR = re.compile(r"[A-Za-z0-9+/_=-]{0,1024}")
PAGE = 10
UNSUPPORTED = "This export does not match a model Rushes can run for this job. Try a suggested model."
CHANGED = "The files or terms have changed. Review the model again."
OFFLINE = "Could not reach Hugging Face. Check your connection or choose an installed model."


class Refused(ValueError):
    """A fixed, safe explanation for the studio."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None


def _get(path: str, token: str = "") -> tuple[dict | list, str]:
    """No cookies, saved credentials, Hub client defaults or arbitrary next-page URLs."""
    if origin.guarded():
        raise Refused("Open Local models on this computer.")
    req = urllib.request.Request(SITE + path, headers={"Accept": "application/json"})
    if token:
        req.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=8) as response:
            data = json.loads(response.read(2 << 20))
            if isinstance(data, (dict, list)):
                return data, response.headers.get("Link", "")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            raise Refused("Check the model name and access on Hugging Face.") from None
    except (ValueError, OSError, HTTPException, RecursionError):
        pass
    raise Refused(OFFLINE)


def _repo(name: str) -> str:
    if (
        not isinstance(name, str)
        or "hf_" in name.lower()
        or not REPO.fullmatch(name)
        or ".." in name
        or "--" in name
        or name.endswith(".git")
    ):
        raise Refused("Enter the author and model name, such as looplj/video-depth-anything-small-onnx.")
    return name


def _files(entry: dict, siblings: list, *, gated_source: str = "") -> list[dict]:
    """Match every engine input once. Only the known data files enter the loader directory."""
    selected = []
    for expected in entry["files"]:
        matches = []
        for raw in siblings:
            name = raw["rfilename"]
            if not isinstance(name, str) or PurePosixPath(name).suffix not in (".onnx", ".json"):
                continue
            lfs = raw.get("lfs") or {}
            sha = lfs.get("sha256")
            blob = raw.get("blobId", "")
            size = raw.get("size")
            # A public listing may hide gated file details. Show only exact publisher pins in
            # that case. After sign-in inspect() requires the full metadata before any download.
            if gated_source and expected["url"] == gated_source + name:
                if size is None:
                    size = expected["size"]
                if sha is None:
                    sha = expected["sha256"]
            if size != expected["size"] or lfs.get("size", size) != expected["size"]:
                continue
            if name.endswith(".onnx") != expected["name"].endswith(".onnx"):
                continue
            if sha != expected["sha256"]:
                if sha or name.endswith(".onnx") or not SHA.fullmatch(blob) or PurePosixPath(name).name != expected["name"]:
                    continue
                # Ordinary Git files carry a blob id. Check it AND the registry SHA-256 before publication.
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*", name) or ".." in name:
                raise Refused("This model has an unsafe file name.")
            matches.append({**expected, "remote": name, "git": "" if sha else blob})
        if len(matches) != 1:
            return []
        selected.append(matches[0])
    return selected


@dataclass(frozen=True)
class Export:
    model: model_choices.Model
    repo: str
    revision: str
    gated: bool
    files: list[dict]
    reviewed: bool

    def entry(self) -> dict:
        url = f"{SITE}/{self.repo}/resolve/{self.revision}/"
        base = models._entry(self.model.model, None)
        return dict(base, pinned_version=self.revision, files=[dict(f, url=url + f["remote"]) for f in self.files])

    def view(self, profile: Profile, devices: list[dict]) -> dict:
        m = self.model
        files = [dict(name=f["remote"], size=f["size"], sha256=f["sha256"], git=f["git"]) for f in self.files]
        approval = [m.job, m.engine, m.model, self.repo, self.revision, self.gated, m.licence, files]
        return dict(
            job=m.job,
            repo=self.repo,
            revision=self.revision,
            author=TASKS[m.job][2],
            exporter=self.repo.split("/")[0],
            licence=m.licence,
            name=m.name,
            model=m.model,
            card=f"{SITE}/{self.repo}/blob/{self.revision}/README.md",
            gated=self.gated,
            size=m.size,
            files=files,
            approval=hashlib.sha256(json.dumps(approval, sort_keys=True).encode()).hexdigest(),
            targets=[self._target(profile, d) for d in devices],
        )

    def _target(self, profile: Profile, d: dict) -> dict:
        m = self.model
        local = d["id"] == "local"
        row = dict(
            computer=d["id"],
            where=d["name"],
            can_install=False,
            mark="Will not run here",
            backend="",
            ram=0,
            graphics=0,
            free_after=0,
        )
        if d.get("checking"):
            return dict(row, mark="Not known yet", reason="Rushes is checking this computer.")
        if not d["online"] or abs(time.time() - d["at"]) > model_advice.STALE:
            return dict(row, reason="This computer is offline or its readings are out of date.")
        if not local and (not d.get("paired") or not d.get("hub_models") or not m.family):
            return dict(row, reason="This computer cannot review this download. Choose another computer.")
        if not model_choices.enabled(profile, m.job):
            return dict(row, reason="This job is off in the current profile.")
        if m.english and model_origins.languages(profile, model_choices.read()["languages"]) != ("en",):
            return dict(row, reason="Word timing needs English speech.")
        reason = "The required tool is unavailable or disabled on this computer."
        for backend in d["engines"].get(m.engine, []):
            if not model_advice._allowed(profile, m, d, backend):
                continue
            ram, graphics = model_advice._allowances(m, d, backend)
            disk = 0 if d["installed"].get(m.model) == m.revision else m.size
            if local and disk:
                disk = models.remaining(m.model, registry=[self.entry()])
            if m.engine == "matte/birefnet" and backend == "cuda":
                disk += m.size
            row.update(backend=backend, ram=ram, graphics=graphics, free_after=d["disk"] - d.get("edit_bytes", 0) - disk)
            if row["free_after"] < 0:
                reason = "Free some disk space and check again."
            elif ram > d["free"] or ram > d["ram"]:
                reason = f"Needs {ram / model_advice.GIB:g} GB of memory. Only {d['free'] / model_advice.GIB:.1f} GB is free."
            elif graphics and (d["cards"].get(backend, {}).get("free") or 0) < graphics + model_advice.GIB:
                reason = f"Needs {graphics / model_advice.GIB:g} GB of graphics memory and 1 GB to spare."
            elif not model_advice.fits(m, d, backend) or d["busy"]:
                reason = "This computer is busy or has too little memory."
            else:
                return dict(
                    row, can_install=True, reason="", mark="Tested by Rushes" if self.reviewed else "Should fit, not tested"
                )
        return dict(row, reason=reason)


def inspect(job: str, repo: str, revision: str = "", *, token: str = "") -> Export:
    """Re-fetch by immutable commit for approval and resume. Never follow a moving branch."""
    _repo(repo)
    if job not in TASKS or (revision and not SHA.fullmatch(revision)):
        raise Refused(UNSUPPORTED)
    suffix = f"/revision/{revision}" if revision else ""
    raw, _ = _get(f"/api/models/{repo}{suffix}?blobs=true", token)
    try:
        if not isinstance(raw, dict) or raw["id"] != repo or not SHA.fullmatch(raw["sha"]) or raw.get("private"):
            raise Refused("The model needs a public, pinned revision.")
        if revision and revision != raw["sha"]:
            raise Refused(CHANGED)
        tags = raw.get("tags") or []
        cfg = raw.get("config") or {}
        task, _, _, architecture = TASKS[job]
        if raw.get("pipeline_tag") not in (None, task) or (cfg.get("architectures") and cfg["architectures"] != [architecture]):
            raise Refused("This architecture does not work with the selected job.")
        if "custom_code" in tags or cfg.get("auto_map") or cfg.get("trust_remote_code") or raw.get("library_name") == "custom":
            raise Refused("Rushes cannot run code from a model repository.")
        licences = {v[8:].lower() for v in tags if v.startswith("license:")}
        card = raw.get("cardData") or {}
        licence = card.get("license")
        if licence:
            licences.update(v.lower() for v in ([licence] if isinstance(licence, str) else licence))
        if len(licences) != 1:
            raise Refused("The licence is missing or conflicting. Choose a model with a clear licence.")
        siblings = raw["siblings"]
        if len({f["rfilename"] for f in siblings}) != len(siblings):
            raise Refused("The model lists duplicate files.")
        if any(f["rfilename"].lower().endswith((".pkl", ".pickle", ".pt", ".pth", ".bin", ".ckpt")) for f in siblings):
            raise Refused("Rushes cannot install pickle weights, programs or unreviewed binary files.")
        gated = raw.get("gated", False)
        if gated not in (False, True, "auto", "manual"):
            raise Refused("Check the model's access requirements on Hugging Face.")
        source = f"https://huggingface.co/{repo}/resolve/{raw['sha']}/"
        for m in model_choices.catalogue():
            if m.job != job or m.module != "onnxruntime":
                continue
            entry = models._entry(m.model, None)
            pinned = entry.get("pinned_version") == raw["sha"]
            files = _files(entry, siblings, gated_source=source if pinned and gated and not token else "")
            if not files:
                continue
            if licences != {m.licence.lower()}:
                raise Refused("This licence does not match the original model.")
            reviewed = pinned and all(f["url"] == source + f["remote"] for f in files)
            # The reviewed depth release also publishes exporter scripts. They are never selected.
            if not reviewed and any(f["rfilename"].lower().endswith(".py") for f in siblings):
                raise Refused("Rushes cannot run code from a model repository.")
            return Export(m, repo, raw["sha"], bool(gated), files, reviewed)
    except (KeyError, TypeError, AttributeError):
        raise Refused("Hugging Face did not return complete file details.") from None
    raise Refused("The files, sizes or hashes do not match a supported ONNX export for this job.")


def search(profile: Profile, devices: list[dict], job: str, query: str, cursor: str = "") -> dict:
    if job not in TASKS:
        message = "Speech uses reviewed Whisper packages. Choose one from the list above." if job == "speech" else UNSUPPORTED
        return dict(results=[], cursor="", message=message)
    if (
        "hf_" in (query + cursor).lower()
        or not CURSOR.fullmatch(cursor)
        or len(query) > 190
        or not re.fullmatch(r"[\w .@/-]*", query)
    ):
        raise Refused("Search by model name, author or author/model.")
    query = query.strip()
    exact = "/" in query
    next_page = ""
    if exact:
        names = [_repo(query)]
    else:
        task, hint, *_ = TASKS[job]
        params = {"pipeline_tag": task, "filter": "onnx", "limit": PAGE}
        if query.startswith("@"):
            params["author"] = query[1:]
        else:
            params["search"] = query or hint
        if cursor:
            params["cursor"] = cursor
        data, link = _get("/api/models?" + urllib.parse.urlencode(params))
        if not isinstance(data, list):
            raise Refused(OFFLINE)
        names = [r["id"] for r in data[:PAGE] if isinstance(r, dict) and isinstance(r.get("id"), str)]
        if match := re.search(r'<([^>]+)>;\s*rel="next"', link):
            candidate = urllib.parse.parse_qs(urllib.parse.urlsplit(match[1]).query).get("cursor", [""])[0]
            next_page = candidate if CURSOR.fullmatch(candidate) else ""
    results = []
    message = "No compatible models found. Try author/model for details or choose a suggested model."
    for name in names:
        try:
            row = inspect(job, name).view(profile, devices)
            if exact or any(t["can_install"] for t in row["targets"]):
                results.append(row)
        except Refused as exc:
            if exact:
                message = str(exc)
    return dict(results=results, cursor=next_page, message="" if results else message)
