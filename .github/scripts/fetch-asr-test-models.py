"""Download the speech models the ASR smoke tests use, waiting when the Hugging Face hub refuses.

GitHub's runners share addresses, so the hub sometimes answers 429 to a job that asked for nothing yet. Its limit counts
over five minutes: the waits below outlast it. With the models in place the tests pass even while the hub refuses. Run with the project's environment, from the repository root.
"""

import sys
import time

from faster_whisper import download_model

from rushes.engines.asr import MODEL_REVISIONS
from rushes.models import models_dir

WAITS_S = (30, 60, 120, 180, 240)

for name, revision in (("tiny", None), ("tiny.en", MODEL_REVISIONS["tiny.en"]), ("small.en", MODEL_REVISIONS["small.en"])):
    for wait in (*WAITS_S, None):
        try:
            print(name, download_model(name, cache_dir=str(models_dir()), revision=revision), flush=True)
            break
        except Exception as e:  # noqa: BLE001 - the hub's refusals come in several classes
            if wait is None:
                raise
            print(f"{name}: {type(e).__name__}, next try in {wait} s", file=sys.stderr, flush=True)
            time.sleep(wait)
