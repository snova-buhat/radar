"""Нормализация названий и дедупликация молекул.

Склейка идёт по трём каналам, каждый фиксируется в журнале:
1. точное совпадение нормализованного названия;
2. общие синонимы и коды разработки из поля otherNames (PRN1008 -> rilzabrutinib);
3. нечёткое совпадение (>=0.95) — только очередь ручной проверки, без автоматической склейки.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

from .config import DATA
from .models import stable_id, utc_now

REGISTRY_PATH = DATA / "alias_registry.json"
MERGE_LOG_PATH = DATA / "dedup_log.json"

# Интервенции, которые не являются молекулами-кандидатами.
EXCLUDED = {
    "placebo",
    "placebo oral tablet",
    "saline",
    "sodium chloride",
    "standard of care",
    "standard therapy",
    "best supportive care",
    "observation",
    "no intervention",
    "sham",
    "vehicle",
    "usual care",
    "diet",
    "exercise",
    "questionnaire",
    "device",
    "surgery",
    "radiotherapy",
    "radiation",
    "chemotherapy",
    "physical therapy",
    "cognitive behavioral therapy",
    "transcranial magnetic stimulation",
    "platelet-rich plasma",
    "platelet rich plasma",
    "prp",
    "blood",
    "plasma",
    "serum",
    "mouthwash",
    "saline solution",
    "dextrose",
}

# Классы препаратов: значимы как конкуренты, но не как отдельная молекула.
DRUG_CLASSES = {
    "corticosteroid",
    "corticosteroids",
    "glucocorticoid",
    "glucocorticoids",
    "immunoglobulin",
    "intravenous immunoglobulin",
    "insulin",
    "heparin",
    "aspirin",
    "statin",
    "statins",
    "metformin",
    "methotrexate",
    "cyclophosphamide",
    "doxorubicin",
    "paclitaxel",
    "cisplatin",
    "carboplatin",
    "rituximab biosimilar",
    "pd-1 inhibitor",
    "checkpoint inhibitor",
}

FORM_WORDS = {
    "tablet",
    "tablets",
    "capsule",
    "capsules",
    "injection",
    "injectable",
    "solution",
    "suspension",
    "infusion",
    "oral",
    "intravenous",
    "subcutaneous",
    "intramuscular",
    "intraosseous",
    "intrathecal",
    "intraarticular",
    "intravitreal",
    "topical",
    "cream",
    "ointment",
    "gel",
    "spray",
    "inhalation",
    "powder",
    "extended release",
    "immediate release",
    "er",
    "ir",
    "sr",
    "xr",
    "product",
    "oil",
    "kit",
    "patch",
    "film",
    "foam",
    "lotion",
    "serum",
    "emulsion",
    "vial",
    "ampoule",
}

NON_MOLECULE_STARTS = (
    "receive",
    "treatment",
    "therapy with",
    "combination",
    "administration",
    "use of",
    "oral ",
    "intravenous ",
    "injection of",
    "injection",
    "infusion",
    "placebo",
    "standard",
    "best ",
    "observation",
    "dose",
    "regimen",
    "procedure",
    "surgery",
    "exercise",
    "diet",
    "questionnaire",
    "part ",
    "bispecific",
    "combined",
    "anti-",
    "monoclonal",
    "recombinant",
    "humanized",
    "chimeric",
    "allogeneic",
    "autologous",
    "engineered",
    "modified",
    "pegylated",
)

DOSE_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|ug|g|ml|iu|units?|%)\b", re.I)
DOSE_PHRASE_RE = re.compile(
    r"\b(?:low|high|medium|single|multiple|fixed)[\s-]*dose\b|\bdose\s*\d+\b|\bcohort\s*\d+\b"
    r"|/\s*(?:ml|mg|kg|m2|day)\b",
    re.I,
)
PAREN_RE = re.compile(r"\([^)]*\)")
# Код разработки: латинские буквы + цифры, иногда через дефис (PRN1008, SAR444671, AB-1001).
CODE_RE = re.compile(r"^[a-z]{1,6}[- ]?\d{2,}[a-z0-9\-/]*$", re.I)


def clean_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "")
    value = value.replace("\u00a0", " ")
    value = re.sub(r"\s+", " ", value).strip()
    return value


def normalize_name(name: str) -> str:
    """Приводит название к сравнимому виду, сохраняя значимые токены."""
    s = clean_text(name).lower()
    s = PAREN_RE.sub(" ", s)
    s = DOSE_PHRASE_RE.sub(" ", s)
    s = DOSE_RE.sub(" ", s)
    s = re.sub(r"[®™]", " ", s)
    s = re.sub(r"[^a-zа-яё0-9+\-/ ]", " ", s)
    s = re.sub(r"\s+for\s+.+$", " ", s)
    tokens = [t for t in s.split() if t not in FORM_WORDS]
    out = " ".join(tokens)
    out = re.sub(r"\s*-\s*", "-", out)
    return out.strip(" -/")


def is_code_like(norm: str) -> bool:
    return bool(CODE_RE.match(norm.replace(" ", "")))


def is_excluded(norm: str) -> bool:
    return norm in EXCLUDED or any(norm.startswith(x + " ") for x in EXCLUDED)


def is_drug_class(norm: str) -> bool:
    from .catalog_quality import CHEMICAL_NAMES
    return norm in DRUG_CLASSES and norm not in CHEMICAL_NAMES


def display_name(name: str) -> str:
    """Человекочитаемое имя: без доз, служебных пометок и лекарственных форм."""
    s = clean_text(name)
    s = PAREN_RE.sub(" ", s)
    s = DOSE_PHRASE_RE.sub(" ", s)
    s = DOSE_RE.sub(" ", s)
    s = re.sub(r"[\u00ae\u2122]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -/,")
    s = re.sub(r"\s+for\s+.+$", "", s, flags=re.I)
    tokens = s.split()
    while len(tokens) > 1 and tokens[-1].lower().strip(",.;") in FORM_WORDS:
        tokens.pop()
    return " ".join(tokens).strip(" -/,")


def split_aliases(value: str) -> list[str]:
    """Разбивает комбинированные обозначения: «PRN1008/SAR444671», «A + B»."""
    parts = re.split(r"\s*[/+;]\s*|\s+and\s+", value)
    return [p for p in (x.strip() for x in parts) if p]


def is_plausible_molecule(name: str) -> bool:
    """Отсекает описательные интервенции, которые не являются молекулой.

    В CT.gov поле intervention.name иногда содержит целую фразу
    («Receive abiraterone plus prednisone in the evening»).
    """
    text = clean_text(name).lower()
    if not text or len(text) > 60:
        return False
    if "%" in text or "placebo" in text:
        return False
    if any(text.startswith(prefix) for prefix in NON_MOLECULE_STARTS):
        return False
    if re.search(r"\bplus\b|\bvs\.?\b|\bcompared\b|\bcombined\b|\bwith\s+\w+\s+and\b", text):
        return False
    return len(normalize_name(text).split()) <= 4




@dataclass
class Resolution:
    molecule_id: str
    canonical: str
    aliases: list[str]
    matched_by: str  # exact | alias | fuzzy | new
    merged_from: list[str] = field(default_factory=list)


class AliasRegistry:
    """Устойчивый во времени реестр соответствий «синоним -> молекула»."""

    def __init__(self, path: Path = REGISTRY_PATH, load_existing: bool = True):
        self.path = path
        self.molecules: dict[str, dict] = {}
        self.by_alias: dict[str, str] = {}
        self.merge_log: list[dict] = []
        self.review_pairs: list[dict] = []
        self.conflicts: list[dict] = []
        self._index: dict[str, list[str]] = {}
        self._resolve_cache: dict[tuple[str, str], str] = {}
        if load_existing and path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.molecules = payload.get("molecules", {})
            self.merge_log = payload.get("merge_log", [])
            for mol_id, rec in self.molecules.items():
                for alias in rec["aliases"]:
                    self.by_alias[alias] = mol_id
            self._reindex()

    def _reindex(self) -> None:
        self._index = {}
        for mol_id, rec in self.molecules.items():
            key = normalize_name(rec["canonical"])[:4]
            self._index.setdefault(key, []).append(mol_id)

    # -- внутреннее -------------------------------------------------------
    def _register(self, mol_id: str, canonical: str, aliases: Iterable[str]) -> None:
        rec = self.molecules.setdefault(
            mol_id,
            {"canonical": canonical, "first_seen": utc_now(), "aliases": []},
        )
        existing = set(rec["aliases"])
        for alias in aliases:
            if alias and alias not in existing:
                rec["aliases"].append(alias)
                existing.add(alias)
                self.by_alias[alias] = mol_id
        key = normalize_name(canonical)[:4]
        bucket = self._index.setdefault(key, [])
        if mol_id not in bucket:
            bucket.append(mol_id)

    def _union(self, keep: str, drop: str, reason: str, evidence: str) -> None:
        if keep == drop or drop not in self.molecules:
            return
        kept = self.molecules[keep]
        dropped = self.molecules.pop(drop)
        for alias in dropped["aliases"]:
            if alias not in kept["aliases"]:
                kept["aliases"].append(alias)
            self.by_alias[alias] = keep
        self._resolve_cache.clear()
        self.merge_log.append(
            {
                "kept": keep,
                "dropped": drop,
                "dropped_canonical": dropped["canonical"],
                "reason": reason,
                "evidence": evidence,
                "at": utc_now(),
            }
        )

    def resolve(self, primary: str, aliases: Iterable[str], area: str, allow_fuzzy: bool = True,
                is_combination: bool = False) -> Resolution:
        """Резолвит молекулу.

        Склейка допустима только по точному имени или по коду разработки.
        Произвольные otherNames не используются: в CT.gov там часто перечислены
        препараты сравнения и совместимые средства, и склейка по ним ошибочна.
        """
        primary_disp = display_name(primary)
        primary_norm = normalize_name(primary)
        if is_combination:
            # A combination is a single asset; never register component codes as aliases.
            primary_norm = 'combination:' + primary_norm
        other = [a for raw in aliases for a in split_aliases(str(raw))]

        code_aliases = {
            a for a in (normalize_name(x) for x in other) if a and is_code_like(a)
        } if not is_combination else set()
        # Если сам препарат назван кодом, он тоже участвует в склейке.
        lookup_keys = {primary_norm} | code_aliases
        lookup_keys = {k for k in lookup_keys if k and not is_excluded(k)}

        candidates: list[tuple[str, str]] = []
        if primary_norm in self.by_alias:
            candidates.append((self.by_alias[primary_norm], "exact"))
        for code in sorted(code_aliases):
            if code in self.by_alias:
                candidates.append((self.by_alias[code], "alias"))

        registered = {primary_norm} | code_aliases

        cache_key = (primary_norm, area)
        cached_id = self._resolve_cache.get(cache_key)
        # Одинаковые названия встречаются в тысячах записей: кэш убирает повторный
        # перебор кандидатов и нечёткое сравнение.
        if allow_fuzzy and cached_id and cached_id in self.molecules and all(cid==cached_id for cid,_ in candidates):
            self._register(cached_id, primary_disp, registered)
            self.molecules[cached_id].setdefault("area", area)
            return Resolution(
                cached_id, self.molecules[cached_id]["canonical"], sorted(registered), "cache"
            )

        if candidates:
            candidates.sort(key=lambda x: (x[1] != "exact", x[0]))
            mol_id, how = candidates[0]
            if len({item[0] for item in candidates}) > 1:
                self.conflicts.append({'primary':primary,'keys':sorted(lookup_keys),'candidate_ids':sorted({i[0] for i in candidates}),
                                       'reason':'conflicting_exact_or_code_aliases','action':'manual_review'})
                candidates=[]
                mol_id='mol_'+stable_id('conflict:'+primary_norm)
                # Preserve the original alias mapping; conflicts must not silently overwrite it.
                self._register(mol_id,primary_disp,[])
                return Resolution(mol_id,primary_disp,[], 'alias_conflict')
            merged_from = []
            for other_id, _ in candidates[1:]:
                if other_id != mol_id:
                    self._union(mol_id, other_id, "shared_code", f"{primary} -> {other_id}")
                    merged_from.append(other_id)
            self._register(mol_id, primary_disp, registered)
            self.molecules[mol_id].setdefault("area", area)
            self._resolve_cache[cache_key] = mol_id
            return Resolution(
                mol_id, self.molecules[mol_id]["canonical"], sorted(registered), how, merged_from
            )

        fuzzy_id = self._fuzzy_match(primary_disp, area) if allow_fuzzy else None
        if fuzzy_id:
            other=self.molecules[fuzzy_id]['canonical']
            pair={'primary':primary,'candidate_id':fuzzy_id,'candidate_name':other,
                  'similarity':round(SequenceMatcher(None,normalize_name(primary),normalize_name(other)).ratio(),4),
                  'rule':'fuzzy_name_only','decision':'pending','reason':'name similarity is not identity evidence'}
            if pair not in self.review_pairs: self.review_pairs.append(pair)

        mol_id = "mol_" + stable_id(primary_norm)
        self._register(mol_id, primary_disp, registered)
        self.molecules[mol_id].setdefault("area", area)
        self._resolve_cache[cache_key] = mol_id
        return Resolution(mol_id, primary_disp, sorted(registered), "new")

    def _fuzzy_match(self, primary_disp: str, area: str) -> str | None:
        norm = normalize_name(primary_disp)
        if is_code_like(norm) or len(norm) < 6:
            return None
        best: tuple[float, str] | None = None
        for mol_id in self._index.get(norm[:4], [])[:200]:
            rec = self.molecules.get(mol_id)
            if not rec:
                continue
            if rec.get("area") and rec["area"] != area:
                continue
            other = normalize_name(rec["canonical"])
            if is_code_like(other) or abs(len(other) - len(norm)) > 6:
                continue
            ratio = SequenceMatcher(None, norm, other).ratio()
            if ratio >= 0.95 and (best is None or ratio > best[0]):
                best = (ratio, mol_id)
        return best[1] if best else None


    def set_area(self, mol_id: str, area: str) -> None:
        if mol_id in self.molecules:
            self.molecules[mol_id].setdefault("area", area)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {"molecules": self.molecules, "merge_log": self.merge_log},
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )


def write_merge_log(registry: AliasRegistry, path: Path = MERGE_LOG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(registry.merge_log, ensure_ascii=False, indent=2), encoding="utf-8"
    )
