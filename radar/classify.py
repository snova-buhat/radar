"""Классификация направления, модальности и фазы.

Правила детерминированные и проверяемые: одна и та же запись всегда получает
один и тот же класс, а решение можно воспроизвести по сработавшим ключам.
"""

from __future__ import annotations

import re
from typing import Iterable

# area -> (keyword, weight). Вес отражает специфичность термина.
AREA_RULES: dict[str, list[tuple[str, int]]] = {
    "oncology": [
        ("carcinoma", 3), ("adenocarcinoma", 3), ("neoplasm", 3), ("tumor", 2),
        ("tumour", 2), ("cancer", 3), ("metastatic", 2), ("metastasis", 2),
        ("melanoma", 3), ("leukemia", 3), ("leukaemia", 3), ("lymphoma", 3),
        ("myeloma", 3), ("sarcoma", 3), ("glioblastoma", 3), ("glioma", 3),
        ("nsclc", 3), ("sclc", 3), ("breast cancer", 3), ("prostate cancer", 3),
        ("colorectal", 3), ("pancreatic", 2), ("hepatocellular", 3),
        ("myelodysplastic", 3), ("oncolog", 3), ("chemotherapy", 2),
        ("solid tumor", 3), ("malignan", 2),
    ],
    "cardiology": [
        ("heart failure", 3), ("hypertension", 3), ("atrial fibrillation", 3),
        ("coronary", 3), ("myocardial", 3), ("cardiomyopathy", 4), ("hypertrophic", 3),
        ("cardiac", 3), ("cardiovascular", 2), ("dyslipidemia", 3),
        ("hypercholesterolemia", 3), ("arrhythmia", 3), ("aortic stenosis", 3),
        ("pulmonary arterial hypertension", 3), ("thrombosis", 2),
        ("atherosclerosis", 3), ("infarction", 2), ("valve", 2),
    ],
    "endocrinology": [
        ("diabetes", 3), ("diabetic", 2), ("obesity", 3), ("thyroid", 3),
        ("adrenal", 2), ("hypogonadism", 3), ("acromegaly", 3), ("cushing", 3),
        ("growth hormone", 2), ("polycystic ovary", 2), ("hyperlipidemia", 2),
        ("insulin resistance", 2), ("metabolic syndrome", 2), ("nash", 2),
        ("hypoparathyroidism", 3), ("hyperparathyroidism", 3),
    ],
    "immunology": [
        ("autoimmune", 3), ("lupus", 3), ("rheumatoid", 2), ("psoriasis", 2),
        ("atopic dermatitis", 3), ("allergy", 2), ("allergic", 2),
        ("immunodeficiency", 2), ("transplant", 2), ("graft", 2),
        ("immune thrombocytopenia", 2), ("myasthenia", 2),
    ],
    "neurology": [
        ("alzheimer", 3), ("parkinson", 3), ("epilep", 3), ("migraine", 3),
        ("multiple sclerosis", 3), ("stroke", 2), ("amyotrophic", 3),
        ("neuropathy", 2), ("dementia", 2), ("huntington", 3), ("seizure", 2),
        ("neuropathic pain", 2), ("restless legs", 2),
    ],
    "infectious": [
        ("hiv", 3), ("hepatitis", 3), ("covid", 3), ("sars-cov", 3),
        ("influenza", 3), ("tuberculosis", 3), ("sepsis", 2), ("bacterial", 2),
        ("viral infection", 3), ("fungal", 2), ("malaria", 3), ("dengue", 3),
        ("antimicrobial", 2), ("clostridioides", 3), ("rsv", 3),
    ],
    "respiratory": [
        ("asthma", 3), ("copd", 3), ("pulmonary fibrosis", 3),
        ("cystic fibrosis", 3), ("ards", 3), ("bronchiectasis", 3),
        ("sleep apnea", 2), ("respiratory", 2), ("pneumonia", 2),
    ],
    "gastroenterology": [
        ("crohn", 3), ("ulcerative colitis", 3), ("inflammatory bowel", 3),
        ("gastritis", 3), ("reflux", 2), ("cirrhosis", 3), ("pancreatitis", 3),
        ("irritable bowel", 3), ("celiac", 3), ("eosinophilic esophagitis", 3),
        ("liver fibrosis", 3), ("fatty liver", 2),
    ],
    "nephrology": [
        ("chronic kidney", 3), ("dialysis", 3), ("iga nephropathy", 3),
        ("nephrotic", 3), ("acute kidney", 3), ("hyperkalemia", 2),
        ("polycystic kidney", 3), ("proteinuria", 2), ("renal", 2),
    ],
    "ophthalmology": [
        ("macular degeneration", 3), ("glaucoma", 3), ("retinopathy", 3),
        ("dry eye", 3), ("uveitis", 3), ("conjunctivitis", 3), ("allergic conjunctivitis", 4), ("keratitis", 3),
        ("presbyopia", 3), ("retinitis", 3),
    ],
    "dermatology": [
        ("eczema", 3), ("acne", 3), ("alopecia", 3), ("vitiligo", 3),
        ("hidradenitis", 3), ("dermatitis", 2), ("urticaria", 3),
        ("prurigo", 3), ("skin", 1), ("wound healing", 2),
    ],
    "hematology": [
        ("anemia", 3), ("anaemia", 3), ("hemophilia", 3), ("haemophilia", 3),
        ("thalassemia", 3), ("sickle cell", 3), ("thrombocytopenia", 3),
        ("von willebrand", 3), ("neutropenia", 3), ("bleeding disorder", 2),
    ],
    "rheumatology": [
        ("osteoarthritis", 3), ("gout", 3), ("ankylosing", 3), ("sjogren", 3),
        ("spondyloarthritis", 3), ("fibromyalgia", 3), ("osteoporosis", 2),
        ("paget", 2), ("scleroderma", 3),
    ],
    "psychiatry": [
        ("depression", 3), ("schizophrenia", 3), ("bipolar", 3),
        ("anxiety", 2), ("ptsd", 3), ("adhd", 3), ("insomnia", 3),
        ("substance use", 2), ("psychosis", 3), ("autism", 2),
    ],
    "urology": [
        ("erectile", 3), ("benign prostatic", 3), ("overactive bladder", 3),
        ("urinary incontinence", 3), ("bladder", 2), ("prostatitis", 3),
        ("urolithiasis", 3), ("kidney stone", 3),
    ],
    "gynecology": [
        ("endometriosis", 3), ("uterine", 2), ("menopause", 3),
        ("infertility", 2), ("preterm labor", 3), ("preeclampsia", 3),
        ("ovarian", 2), ("pcos", 3), ("vulvovaginal", 3),
    ],
    "musculoskeletal": [
        ("sarcopenia", 3), ("muscular dystrophy", 3), ("fracture", 2),
        ("muscle", 2), ("tendinopathy", 3), ("bone", 2), ("spinal", 1),
    ],
    "rare_genetic": [
        ("fabry", 3), ("gaucher", 3), ("phenylketonuria", 3),
        ("spinal muscular atrophy", 3), ("duchenne", 3), ("rare disease", 3),
        ("lysosomal", 3), ("inborn error", 3),
    ],
}

MODALITY_RULES: list[tuple[str, list[str]]] = [
    (
        "cell_therapy",
        ["car-t", "car t", "chimeric antigen", "stem cell", "mesenchymal", "msc",
         "nk cell", "treg", "ipsc", "cell therapy", "allogeneic", "autologous",
         "dendritic cell", "t-cell", "til "],
    ),
    (
        "gene_therapy",
        ["aav", "gene therapy", "lentiviral", "crispr", "adeno-associated",
         "gene editing", "vector"],
    ),
    ("oligonucleotide", ["sirna", "antisense", "aso", "oligonucleotide", "mrna", "aptamer"]),
    ("vaccine", ["vaccine", "vaccination", "toxoid", "immunization"]),
    (
        "biologic",
        ["antibody", "immunoglobulin", "monoclonal", "fusion protein", "enzyme",
         "factor viii", "factor ix", "protein", "peptide", "interferon",
         "interleukin", "insulin glargine", "biosimilar"],
    ),
    ("device", ["device", "stent", "catheter", "implant", "pacemaker", "prosthesis"]),
]

# Суффиксы INN — сильный признак модальности.
SMALL_MOLECULE_SUFFIXES = (
    "nib", "vir", "stat", "prazole", "sartan", "gliptin", "gliflozin", "glutide",
    "oxacin", "cycline", "conazole", "dipine", "olol", "azine", "azepam", "idine",
    "amine", "amide", "azole", "mycin", "cillin", "profen", "coxib", "triptan",
)
BIOLOGIC_SUFFIXES = ("mab", "cept", "tide", "kin", "ase", "gen", "stim")


def _hits(text: str, keyword: str) -> int:
    return len(re.findall(r"\b" + re.escape(keyword), text))


def classify_area(conditions: Iterable[str], title: str, summary: str = "") -> tuple[str, dict]:
    """Возвращает направление и сработавшие ключи (для аудита)."""
    cond_text = " ".join(conditions).lower()
    title_text = (title or "").lower()
    summary_text = (summary or "").lower()[:1200]
    scores: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}

    for area, rules in AREA_RULES.items():
        total = 0
        found: list[str] = []
        for keyword, weight in rules:
            n = 2 * _hits(cond_text, keyword) + _hits(title_text, keyword)
            if keyword in summary_text:
                n += 1
            if n:
                total += min(n, 4) * weight
                found.append(keyword)
        if total:
            scores[area] = total
            evidence[area] = found

    if not scores:
        return "other", {"matched": [], "scores": {}}
    best = max(scores.items(), key=lambda kv: kv[1])[0]
    return best, {"matched": evidence[best], "scores": scores}


def classify_modality(intervention_type: str, names: list[str], title: str = "") -> tuple[str, str]:
    text = " ".join(names + [title or ""]).lower()
    itype = (intervention_type or "").upper()
    if itype == "DEVICE":
        return "device", "intervention_type"
    if itype == "GENETIC":
        return "gene_therapy", "intervention_type"
    if itype == "BIOLOGICAL":
        for key, words in MODALITY_RULES:
            if any(w in text for w in words):
                return key, "biological+keyword"
        return "biologic", "intervention_type"

    for key, words in MODALITY_RULES:
        if any(w in text for w in words):
            return key, f"keyword:{words[0]}"

    for name in names:
        low = name.lower().strip()
        if len(low) >= 5 and low.endswith(SMALL_MOLECULE_SUFFIXES):
            return "small_molecule", f"inn_suffix:{low[-4:]}"
        if len(low) >= 5 and low.endswith(BIOLOGIC_SUFFIXES):
            return "biologic", f"inn_suffix:{low[-4:]}"
    if itype == "DRUG":
        return "small_molecule", "default_drug_type"
    if itype == "COMBINATION":
        return "other", "combination"
    return "other", "no_rule"


def normalize_phase(phases: Iterable[str] | None) -> str:
    items = [str(p).upper() for p in (phases or [])]
    if len(items)==1 and items[0] in {'1','2','3','4','1/2','2/3','E1'}:
        return items[0].lower()
    if not items:
        return "n/a"
    if "EARLY_PHASE1" in items:
        others = [p for p in items if p != "EARLY_PHASE1"]
        return "1" if others else "e1"
    has1 = "PHASE1" in items
    has2 = "PHASE2" in items
    has3 = "PHASE3" in items
    has4 = "PHASE4" in items
    if has1 and has2:
        return "1/2"
    if has2 and has3:
        return "2/3"
    if has1:
        return "1"
    if has2:
        return "2"
    if has3:
        return "3"
    if has4:
        return "4"
    return "n/a"
