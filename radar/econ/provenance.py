"""
provenance.py (v3) — пункты 11–12: происхождение чисел и журнал расчёта.
Fact: значение + источник + дата + знаменатель + тип («наблюдение»/«оценка»).
Trace: шаги расчёта «вход → формула → результат».  explain_change: что изменилось после правки допущения.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional, Iterable

TAGS = ("наблюдение", "оценка")


@dataclass(frozen=True)
class Fact:
    value: Any
    unit: str = ""
    source: Optional[str] = None        # URL/библиографическая ссылка
    as_of: Optional[str] = None         # дата среза, ISO
    denominator: Optional[str] = None   # «из скольких» посчитано
    tag: str = "оценка"
    note: str = ""                      # для оценки — метод/обоснование

    def __post_init__(self):
        if self.tag not in TAGS:
            raise ValueError(f"tag должен быть одним из {TAGS}")

    def gaps(self) -> List[str]:
        g = []
        if self.tag == "наблюдение":
            for f in ("source", "as_of", "denominator"):
                if not getattr(self, f):
                    g.append(f"наблюдение без поля {f}")
        elif not (self.source or self.note):
            g.append("оценка без источника и без описания метода")
        return g


class FactLedger:
    """Реестр входных чисел модели. Модель читает значения через get(), аудит показывает пробелы."""
    def __init__(self):
        self._f: Dict[str, Fact] = {}

    def add(self, name: str, fact: Fact) -> "FactLedger":
        self._f[name] = fact
        return self

    def get(self, name: str):
        return self._f[name].value

    def fact(self, name: str) -> Fact:
        return self._f[name]

    def audit(self) -> Dict[str, Any]:
        gaps = [{"name": n, "issues": f.gaps()} for n, f in self._f.items() if f.gaps()]
        return {"n_facts": len(self._f),
                "observed": sum(f.tag == "наблюдение" for f in self._f.values()),
                "estimated": sum(f.tag == "оценка" for f in self._f.values()),
                "facts_with_gaps": len(gaps), "gaps": gaps}

    def rows(self) -> List[Dict[str, Any]]:
        return [{"name": n, **asdict(f)} for n, f in self._f.items()]


class Trace:
    """Журнал шагов: что считали, по какой формуле, из каких входов, что получили."""
    def __init__(self):
        self.steps: List[Dict[str, Any]] = []

    def add(self, step: str, formula: str, inputs: Dict[str, Any], result: Any, tag: str = "оценка") -> None:
        self.steps.append({"n": len(self.steps) + 1, "step": step, "formula": formula,
                           "inputs": inputs, "result": result, "tag": tag})

    def to_list(self) -> List[Dict[str, Any]]:
        return list(self.steps)


def _flatten(x: Any, path: str, out: Dict[str, float], ignore: Iterable[str]) -> None:
    if isinstance(x, dict):
        for k, v in x.items():
            if k in ignore:
                continue
            _flatten(v, f"{path}.{k}" if path else str(k), out, ignore)
    elif isinstance(x, (list, tuple)):
        for i, v in enumerate(x):
            _flatten(v, f"{path}[{i}]", out, ignore)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        out[path] = float(x)


def explain_change(before: Dict[str, Any], after: Dict[str, Any], ignore: Iterable[str] = ("monthly_breakdown", "assumptions", "trace"),
                   min_rel: float = 1e-9) -> List[Dict[str, Any]]:
    """Сравнить два результата расчёта: «изменил одно допущение — вот что поменялось»."""
    a, b = {}, {}
    _flatten(before, "", a, ignore)
    _flatten(after, "", b, ignore)
    rows = []
    for k in sorted(set(a) & set(b)):
        if abs(b[k] - a[k]) > min_rel * max(1.0, abs(a[k])):
            rows.append({"path": k, "before": a[k], "after": b[k], "delta": b[k] - a[k],
                         "delta_pct": round((b[k] - a[k]) / a[k] * 100, 2) if a[k] else None})
    return rows
