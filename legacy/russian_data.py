import json
from pathlib import Path
from typing import Dict, List, Optional

DATA_DIR = Path(__file__).parent.parent / "data" / "russian"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class RussianDataSource:
    def __init__(self):
        self.grls_file = DATA_DIR / "grls.json"
        self.epidemiology_file = DATA_DIR / "epidemiology.json"
        self.guidelines_file = DATA_DIR / "guidelines.json"
        self._load_data()

    def _load_data(self):
        if not self.grls_file.exists():
            demo_grls = {
                "Pembrolizumab": {
                    "ru_name": "Китруда",
                    "status": "Зарегистрирован",
                    "price_per_pack_rub": 350000,
                    "available_oms": True,
                    "source": "ГРЛС, демо-данные",
                    "last_updated": "2026-11-29"
                },
                "Enzalutamide": {
                    "ru_name": "Энзалутамид",
                    "status": "Зарегистрирован",
                    "price_per_pack_rub": 120000,
                    "available_oms": True,
                    "source": "ГРЛС, демо-данные",
                    "last_updated": "2026-11-29"
                }
            }
            self.grls_file.write_text(json.dumps(demo_grls, ensure_ascii=False, indent=2))

        if not self.epidemiology_file.exists():
            demo_epi = {
                "prostate": {
                    "total_patients_2024": 45000,
                    "metastatic_percent": 0.15,
                    "brca_mutation_percent": 0.10,
                    "access_to_therapy_percent": 0.60,
                    "source": "Каприн А.Д. и др., 2024 (демо-данные)",
                    "last_updated": "2026-11-29"
                }
            }
            self.epidemiology_file.write_text(json.dumps(demo_epi, ensure_ascii=False, indent=2))

        if not self.guidelines_file.exists():
            demo_guidelines = {
                "prostate": {
                    "minzdrav": "КР Минздрава РФ, РПЖ, 2024",
                    "russco": "Практические рекомендации RUSSCO, 2024",
                    "esmo": "ESMO Guidelines, Prostate Cancer, 2024",
                    "lines_of_therapy": ["1-я линия: ADT", "2-я линия: энзалутамид/абиратерон"],
                    "source": "Демо-данные",
                    "last_updated": "2026-11-29"
                }
            }
            self.guidelines_file.write_text(json.dumps(demo_guidelines, ensure_ascii=False, indent=2))

        self.grls = json.loads(self.grls_file.read_text())
        self.epidemiology = json.loads(self.epidemiology_file.read_text())
        self.guidelines = json.loads(self.guidelines_file.read_text())

    def get_grls_alternative(self, drug_name: str) -> Optional[Dict]:
        return self.grls.get(drug_name)

    def get_epidemiology(self, cancer_type: str) -> Optional[Dict]:
        return self.epidemiology.get(cancer_type)

    def get_guidelines(self, cancer_type: str) -> Optional[Dict]:
        return self.guidelines.get(cancer_type)

    def update_grls(self, drug_name: str, data: Dict):
        self.grls[drug_name] = {**data, "last_updated": "2026-11-29"}
        self.grls_file.write_text(json.dumps(self.grls, ensure_ascii=False, indent=2))

    def get_alternatives_for_cohort(self, cancer_type: str, line_of_therapy: str) -> List[Dict]:
        guidelines = self.get_guidelines(cancer_type)
        if not guidelines:
            return []

        alternatives = []
        for drug_name, grls_data in self.grls.items():
            if grls_data.get("status") == "Зарегистрирован":
                alternatives.append({
                    "drug": drug_name,
                    "ru_name": grls_data.get("ru_name"),
                    "price_rub": grls_data.get("price_per_pack_rub"),
                    "available_oms": grls_data.get("available_oms"),
                    "source": grls_data.get("source")
                })

        alternatives.sort(key=lambda x: x.get("price_rub", 0), reverse=True)
        return alternatives
