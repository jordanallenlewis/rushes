"""Wins, losses and ties, and how sure they are.

What counts is a recording, not an answer: the judges of one recording see the same two things, so their answers are not
separate proof. The range is the exact (Clopper-Pearson) 90 % range of the share of decided recordings the new version
wins. "Clearly better" means that the whole range is above one half; that is a one-sided exact test at 5 %.
"""

from __future__ import annotations

from collections.abc import Iterable

from scipy.stats import beta

LEVEL = 0.90


def share_range(wins: int, losses: int, level: float = LEVEL) -> tuple[float, float]:
    """Between which shares of wins the truth may lie; (0, 1) when nothing was decided."""
    n, tail = wins + losses, (1 - level) / 2
    low = float(beta.ppf(tail, wins, n - wins + 1)) if wins else 0.0
    high = float(beta.ppf(1 - tail, wins + 1, n - wins)) if losses else 1.0
    return low, high


def tally(outcomes: Iterable[str]) -> dict:
    """``new``, ``old`` or ``same`` per recording -> the numbers and the verdict."""
    rows = list(outcomes)
    wins, losses, ties = (rows.count(k) for k in ("new", "old", "same"))
    low, high = share_range(wins, losses)
    verdict = "better" if low > 0.5 else "worse" if high < 0.5 else "not clear"
    return {"wins": wins, "losses": losses, "ties": ties, "share": wins / (wins + losses) if wins + losses else None,
            "low": low, "high": high, "verdict": verdict}  # fmt: skip


def wins_needed(losses: int) -> int:
    """The fewest wins that are clear beside this many losses (and the other way round)."""
    wins = losses + 1
    while share_range(wins, losses)[0] <= 0.5:
        wins += 1
    return wins


def _some(n: int, word: str) -> str:
    return f"{n} {word if n == 1 else {'win': 'wins', 'loss': 'losses', 'tie': 'ties'}[word]}"


def told(t: dict) -> str:
    """The numbers in words."""
    told = f"{_some(t['wins'], 'win')}, {_some(t['losses'], 'loss')}, {_some(t['ties'], 'tie')} for the new version."
    n = t["wins"] + t["losses"]
    if not n:
        return told
    return f"{told} Of the {n} decided it wins {t['share']:.0%}; the true share lies between {t['low']:.0%} and {t['high']:.0%} (90 % range)."


def sentence(t: dict) -> str:
    """The result in words."""
    said = told(t)
    if not t["wins"] + t["losses"]:
        return f"{said} No recording was decided, so this says nothing about which one is better."
    if t["verdict"] == "better":
        return f"{said} The new version is clearly better."
    if t["verdict"] == "worse":
        return f"{said} The new version is clearly worse."
    if t["losses"] > t["wins"]:
        need = _some(wins_needed(t["wins"]), "loss")
        return f"{said} That is not clear: beside {_some(t['wins'], 'win')} it takes at least {need} to call it worse."
    need = _some(wins_needed(t["losses"]), "win")
    return f"{said} That is not clear: beside {_some(t['losses'], 'loss')} it takes at least {need} to call it better."
