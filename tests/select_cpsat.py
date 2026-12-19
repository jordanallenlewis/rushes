"""An independent exact reference for sections too big to enumerate: the selection problem as a CP-SAT model.

OR-Tools (Apache-2.0) is a development tool here, never a dependency of rushes, and it is not in the lockfile: locking
it would move protobuf for everyone. Run the tests that use it with ``uv run --with ortools pytest
tests/test_select_oracle.py`` (Python <= 3.14 has wheels); without it they skip. It proves the best (distance,
objective) pair; ties between equal selections are not compared, because the solver does not see ``rank``'s last key.
"""

from __future__ import annotations

from rushes.direct.select import Evidence, Redundant, Requires, Section, TakeGroup


def best(section: Section, *, seconds: float = 60.0) -> tuple[int, int] | None:
    """(distance, objective) of the best selection, proven optimal, or None when no selection is feasible."""
    from ortools.sat.python import cp_model

    m = cp_model.CpModel()
    at = {u.id: i for i, u in enumerate(section.units)}
    x = [m.new_bool_var(u.id) for u in section.units]
    for xi, u in zip(x, section.units):
        if u.fixed:
            m.add(xi == (u.fixed == "keep"))
    terms = [u.value * xi for u, xi in zip(section.units, x)]
    for r in section.relations:
        if isinstance(r, Requires):
            m.add_implication(x[at[r.unit]], x[at[r.needs]])
        elif isinstance(r, Redundant):
            both = m.new_bool_var(f"{r.a}+{r.b}")
            m.add_bool_or([x[at[r.a]].Not(), x[at[r.b]].Not(), both])  # both kept -> penalty paid
            terms.append(-r.penalty * both)
        elif isinstance(r, Evidence):
            lo, hi = sorted((at[r.claim], at[r.evidence]))
            between = sum(section.units[k].ticks * x[k] for k in range(lo + 1, hi))
            m.add(between <= r.max_gap).only_enforce_if([x[lo], x[hi]])
        elif isinstance(r, TakeGroup):
            for i, take in enumerate(r.takes):
                for other in r.takes[i + 1 :]:
                    for a in take:
                        for b in other:
                            m.add_bool_or([x[at[a]].Not(), x[at[b]].Not()])
    total = sum(u.ticks for u in section.units)
    dur = sum(u.ticks * xi for u, xi in zip(section.units, x))
    dist = m.new_int_var(0, total + (section.min_ticks or 0), "distance")
    if section.min_ticks is not None:
        m.add(dist >= section.min_ticks - dur)
    if section.max_ticks is not None:
        m.add(dist >= dur - section.max_ticks)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = 0
    solver.parameters.max_time_in_seconds = seconds
    m.minimize(dist)  # nearest the window first, then the objective
    if solver.solve(m) != cp_model.OPTIMAL:
        return None if solver.status_name() == "INFEASIBLE" else _unproven(solver)
    d = round(solver.objective_value)
    m.add(dist == d)
    m.maximize(sum(terms))
    if solver.solve(m) != cp_model.OPTIMAL:
        _unproven(solver)
    return d, round(solver.objective_value)


def _unproven(solver) -> None:
    raise TimeoutError(f"CP-SAT did not prove optimality ({solver.status_name()}); raise seconds or shrink the case")
