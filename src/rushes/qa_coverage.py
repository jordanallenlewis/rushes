"""Report QA coverage separately from gate verdicts, including counts saved by older runs."""


def record_coverage(
    info: dict,
    name: str,
    unit: str,
    measured: int,
    total: int | None,
    *,
    sampled: bool = False,
    selected: int | None = None,
    exempt: int = 0,
) -> None:
    """Count usable readings independently of the verdict. A spot check is still a sample
    when every selected point gave a reading. A missing denominator is unknown, never zero."""
    if total == 0:
        state = "exempt"
    elif not measured:
        state = "unavailable"
    elif sampled or measured != total:
        state = "sampled"
    else:
        state = "measured"
    row = {"state": state, "unit": unit, "measured": measured, "total": total}
    if selected is not None:
        row["selected"] = selected
    if exempt:
        row["exempt"] = exempt
    info.setdefault("coverage", {})[name] = row


def with_coverage(info: dict) -> dict:
    """Show legacy join counts without rewriting the report or guessing which joins were selected."""
    joins = info.get("join_sync")
    if "coverage" in info or not isinstance(joins, dict):
        return info
    total = joins.get("joins")
    if type(total) is not int or total < 0:
        return info
    result = info.copy()
    for name, key in (("audio", "measured"), ("picture", "pictures_measured")):
        count = joins.get(key)
        if type(count) is int and 0 <= count <= total:
            record_coverage(result, f"join_sync.{name}", "joins", count, total)
    return result
