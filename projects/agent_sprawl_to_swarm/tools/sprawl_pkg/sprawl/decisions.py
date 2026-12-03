"""First-match decision-table evaluator.

Mirrors the semantics of the ADK Decisions node (Public Preview): rules are read top to bottom, the first rule
whose conditions all match wins, otherwise the default applies. It is plain synchronous Python so the stage
libraries (and their tests) do not depend on an async flow runtime. The same table data could later be
generated into a real Decisions-node flow.

A table is plain data (and therefore YAML/JSON friendly)::

    {"inputs": ["evidence_kind", "traces"],
     "rules": [{"when": {"evidence_kind": "bounce", "traces": "< 5"}, "decision": "defer", "reason": "..."}],
     "default": {"decision": "defer", "reason": "..."}}

A condition is either a scalar (equality) or a string ``"<op> <value>"`` where ``<op>`` is one of
``== != > >= < <= contains doesNotContain startsWith endsWith``, or a range ``"(min:max]"`` (``(``/``)``
exclusive, ``[``/``]`` inclusive). A rule whose input has no fact never matches.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

_OPS = ("==", "!=", ">=", "<=", ">", "<", "contains", "doesNotContain", "startsWith", "endsWith")
_OP_RE = re.compile(r"^(==|!=|>=|<=|>|<|contains|doesNotContain|startsWith|endsWith)\s+(.+)$")
_RANGE_RE = re.compile(r"^([\(\[])\s*([^:]+?)\s*:\s*([^:]+?)\s*([\)\]])$")


def _scalar(text: str) -> Any:
    t = text.strip()
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        return t


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _compare(op: str, fact: Any, value: Any) -> bool:
    if op == "==":
        return fact == value
    if op == "!=":
        return fact != value
    if op in (">", ">=", "<", "<="):
        if not (_num(fact) and _num(value)):
            return False
        return {">": fact > value, ">=": fact >= value, "<": fact < value, "<=": fact <= value}[op]
    f, v = str(fact), str(value)
    return {"contains": v in f, "doesNotContain": v not in f,
            "startsWith": f.startswith(v), "endsWith": f.endswith(v)}[op]


def compile_condition(cond: Any) -> Callable[[Any], bool]:
    """Turn one condition into a predicate over a fact. Raises ValueError for unparseable operator strings."""
    if not isinstance(cond, str):
        return lambda fact: fact == cond
    text = cond.strip()
    m = _OP_RE.match(text)
    if m:
        op, value = m.group(1), _scalar(m.group(2))
        return lambda fact: _compare(op, fact, value)
    r = _RANGE_RE.match(text)
    if r:
        lo, hi = _scalar(r.group(2)), _scalar(r.group(3))
        if not (_num(lo) and _num(hi)):
            raise ValueError(f"range bounds must be numbers: {cond!r}")
        lo_incl, hi_incl = r.group(1) == "[", r.group(4) == "]"

        def in_range(fact: Any) -> bool:
            if not _num(fact):
                return False
            return (fact >= lo if lo_incl else fact > lo) and (fact <= hi if hi_incl else fact < hi)
        return in_range
    if text and text[0] in "<>=!([":
        raise ValueError(f"unparseable condition {cond!r}; use '<op> <value>' with op in {', '.join(_OPS)}, or '(min:max]'")
    value = _scalar(text)
    return lambda fact: fact == value


def validate_table(name: str, table: Any, allowed_inputs: Optional[List[str]] = None) -> None:
    """Raise ValueError with a precise message when a table is malformed."""
    if not isinstance(table, dict):
        raise ValueError(f"table '{name}': must be a mapping")
    inputs = table.get("inputs")
    if not isinstance(inputs, list) or not all(isinstance(i, str) for i in inputs):
        raise ValueError(f"table '{name}': 'inputs' must be a list of names")
    if allowed_inputs is not None and set(inputs) != set(allowed_inputs):
        raise ValueError(f"table '{name}': inputs must be exactly {sorted(allowed_inputs)}, got {sorted(inputs)}")
    rules = table.get("rules")
    if not isinstance(rules, list):
        raise ValueError(f"table '{name}': 'rules' must be a list")
    default = table.get("default")
    if not isinstance(default, dict) or "decision" not in default:
        raise ValueError(f"table '{name}': 'default' with a 'decision' is required")
    for n, rule in enumerate(rules, 1):
        if not isinstance(rule, dict) or not isinstance(rule.get("when"), dict) or not rule["when"] or "decision" not in rule:
            raise ValueError(f"table '{name}' rule {n}: needs a non-empty 'when' mapping and a 'decision'")
        for key, cond in rule["when"].items():
            if key not in inputs:
                raise ValueError(f"table '{name}' rule {n}: unknown input '{key}'")
            try:
                compile_condition(cond)
            except ValueError as exc:
                raise ValueError(f"table '{name}' rule {n}: {exc}") from None


def evaluate(table: Dict[str, Any], facts: Dict[str, Any]) -> Dict[str, Any]:
    """First matching rule wins. Returns ``{"rule": <1-based index | "default">, "decision", "reason"}``."""
    for n, rule in enumerate(table["rules"], 1):
        if all(k in facts and facts[k] is not None and compile_condition(c)(facts[k]) for k, c in rule["when"].items()):
            return {"rule": n, "decision": rule["decision"], "reason": rule.get("reason", "")}
    d = table["default"]
    return {"rule": "default", "decision": d["decision"], "reason": d.get("reason", "")}
