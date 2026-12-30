"""Owner-only sample edit. The caller can never submit media, paths, programs or destinations."""

from __future__ import annotations

import secrets
import tempfile
import threading
from pathlib import Path

import anyio
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .. import first_setup, languages, model_choices, profiles, setup_movie
from ..contract import RushesError


def _valid(data: dict) -> bool:
    features, models = data.get("features", []), data.get("models", [])
    return (
        set(data) <= {"profile", "language", "captions", "features", "models", "speech"}
        and profiles.name_problem(data.get("profile", "talking-head")) is None
        and (data.get("language", "auto") == "auto" or bool(languages.tag(data["language"])))
        and type(data.get("captions", True)) is bool
        and type(data.get("speech", True)) is bool
        and isinstance(features, list)
        and len(features) <= len(setup_movie.PLUGINS)
        and all(isinstance(eid, str) and eid in setup_movie.PLUGINS for eid in features)
        and len(set(features)) == len(features)
        and isinstance(models, list)
        and len(models) <= len(model_choices.JOBS)
        and all(
            isinstance(m, dict)
            and m.keys() == {"job", "model", "revision", "computer"}
            and all(isinstance(v, str) and 0 < len(v) < 128 for v in m.values())
            and m["job"] in model_choices.JOBS
            for m in models
        )
        and len({m["job"] for m in models}) == len(models)
    )


def _paired(work, request: dict, row: dict) -> None:
    """Only repeat a model test already requested on this pair. The worker uses its own copy of the sample."""
    from .. import model_tests, paired_trial

    job = request["job"]
    with work.lock:
        task = work.tasks.get(job)
        if (
            task is None
            or task.intent not in ("install", "use")
            or task.active
            or task.cancel.is_set()
            or not setup_movie.matches(task.view() | {"verified": task.state == "passed"}, request)
        ):
            return
    try:
        # paired_trial checks the fresh job ID, peer, version, files and returned measurements.
        result = paired_trial.run(task.model, task.device, task.backend, timed=True, cancel=task.cancel)
        if not model_tests.valid(result):
            raise ValueError("The helper returned incomplete measurements.")
        with work.lock:
            if work.tasks.get(job) is not task or task.cancel.is_set():
                return
            row.update(
                where=task.device["name"],
                engine=task.model.engine,
                model=task.model.model,
                revision=task.model.revision,
                version=task.device["version"],
                seconds=result["seconds"],
                text=result["workload"],
                state="ok",
            )
            # The worker returns a workload, not its words or the mask of a real person.
            if job == "speech":
                row.update(state="skipped", text="The model ran. We could not check the words here.")
            if job in setup_movie.PEOPLE:
                row.update(state="skipped", text="The model ran on a sample without a face.")
    except (RushesError, ValueError, OSError):
        row.update(state="failed", text="The paired computer did not finish this check.")


def routes(handle, body, ok, local, refuse, serve_file, root: Path, profile_dirs, work) -> list[Route]:
    # Keep only two finished movies, for two simultaneous windows. A fresh check never reuses either.
    movies: dict[str, tempfile.TemporaryDirectory] = {}
    running = threading.Lock()

    def owner(request: Request) -> None:
        if not local(request):
            raise refuse(403, "usage", "Run this check on the computer that runs Rushes.", "Open setup there.")

    def release(key: str) -> None:
        if folder := movies.pop(key, None):
            folder.cleanup()

    @handle("serve setup movie")
    async def make(request: Request) -> Response:
        owner(request)
        data = await body(request)
        if set(data) == {"release"} and isinstance(data["release"], str):
            release(data["release"])
            return ok("serve setup movie", {})
        if not _valid(data):
            raise RushesError("usage", "Choose a taste, a language and the tools to check.")
        if not running.acquire(blocking=False):
            raise refuse(429, "locked", "A check is running.", "Wait a moment and try again.")
        folder = None
        try:
            revision = first_setup.read_state()["revision"]
            folder = tempfile.TemporaryDirectory(prefix="rushes-example-", ignore_cleanup_errors=True)
            destination = Path(folder.name) / "example.mp4"
            result = await anyio.to_thread.run_sync(setup_movie.make, root, destination, data, profile_dirs())
            if not destination.is_file() or not destination.stat().st_size:
                raise RushesError("stage_failed", "The example could not be saved.")
            requested = {m["job"]: m for m in data.get("models", []) if m["computer"] != "local"}
            for row in result["rows"]:
                job = row.pop("paired_job", None)
                if job in requested and work and data.get("speech") and first_setup.read_state()["revision"] == revision:
                    await anyio.to_thread.run_sync(_paired, work, requested[job], row)
            result["ready"] = bool(result["rows"]) and all(r["state"] == "ok" for r in result["rows"])
            await anyio.to_thread.run_sync(first_setup.save_proof, revision, result["rows"])
            if first_setup.read_state()["revision"] != revision:
                raise refuse(409, "locked", "The setup choices changed.", "Try the check again.")
            if len(movies) >= 2:
                release(next(iter(movies)))
            key = secrets.token_hex(16)
            movies[key] = folder
            folder = None
            return ok("serve setup movie", dict(result, key=key))
        except OSError:
            raise RushesError(
                "usage", "Could not save the example.", fix="Check the project folder and its free space."
            ) from None
        finally:
            running.release()
            if folder:
                folder.cleanup()

    @handle("serve setup movie")
    async def view(request: Request) -> Response:
        owner(request)
        folder = movies.get(request.path_params["key"])
        if folder is None:
            raise refuse(404, "usage", "This example is no longer open.", "Make the example again.")
        return serve_file(Path(folder.name) / "example.mp4", "Example", "Make the example again.", request, no_store=True)

    return [Route("/api/setup/movie", make, methods=["POST"]), Route("/api/setup/movie/{key}", view, methods=["GET"])]
