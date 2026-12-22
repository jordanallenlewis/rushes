"""The contract coverage table (DESIGN 8.3, P0.6b): every registry component states whether Rushes calls it and, if
it does, which contract covers the call; a new component cannot be added without saying so."""

from __future__ import annotations

from pathlib import Path

import pytest

from rushes import contracts, deps

ROOT = Path(__file__).resolve().parents[2]


def test_every_component_states_its_contract():
    comps = deps.load()
    states = {c["id"]: contracts.status(c) for c in comps}  # raises for an entry that states none or several
    contracted = {cid for cid, (st, _) in states.items() if st == "contract"}
    for cid, (st, detail) in states.items():
        if st == "covered_by":
            assert detail in contracted, f"{cid} is covered by {detail}, which has no contract"
        if st == "none":
            assert len(detail) > 10, f"{cid}: say why Rushes does not call it"


def test_the_published_table_is_current():
    doc = ROOT / "docs" / "reference" / "contract-coverage.md"
    assert doc.read_text() == contracts.coverage_markdown(), (
        "run: python -m rushes.contracts > docs/reference/contract-coverage.md"
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"id": "x"},
        {"id": "x", "invocation": {}},
        {"id": "x", "invocation": {"entry": " "}},
        {"id": "x", "invocation": None, "contract": {"pending": "face"}},
        {"id": "x", "invocation": {"entry": "m:f"}, "contract": {}},
        {"id": "x", "contract": {"pending": None}},
        {"id": "x", "contract": {"pending": " "}},
        {"id": "x", "contract": {"none": ["why"]}},
        {"id": "x", "contract": {"covered_by": ""}},
        {"id": "x", "contract": {"pending": "a", "none": "b"}},
        {"id": "x", "invocation": {"entry": "m:f"}, "contract": {"pending": "a"}},
        {"id": "x", "contract": {"typo": "a"}},
    ],
)
def test_an_entry_must_state_exactly_one(entry):
    with pytest.raises(ValueError):
        contracts.status(entry)


def test_the_share_counts_only_components_rushes_calls():
    reg = [
        {"id": "a", "invocation": {"entry": "m:f"}},
        {"id": "b", "contract": {"covered_by": "a"}},
        {"id": "c", "contract": {"pending": "audio"}},
        {"id": "d", "contract": {"none": "not called by Rushes"}},
    ]
    cov = contracts.coverage(reg)
    assert (cov["wired"], cov["contracted"]) == (3, 2) and cov["share"] == pytest.approx(2 / 3)
    assert "2 of 3 components" in contracts.coverage_markdown(reg)


@pytest.mark.parametrize("target", ["missing", "pending", "alias"])
def test_coverage_rejects_indirect_or_missing_contracts(target):
    registry = [
        {"id": "owner", "invocation": {"entry": "m:f"}},
        {"id": "alias", "contract": {"covered_by": "owner"}},
        {"id": "pending", "contract": {"pending": "audio"}},
        {"id": "x", "contract": {"covered_by": target}},
    ]
    with pytest.raises(ValueError, match=f"x.*{target}"):
        contracts.coverage_markdown(registry)
