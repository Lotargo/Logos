import json
from pathlib import Path
from time import monotonic

from ..contract import RadioResult, RadioTask
from ..engine import TASK_TIMEOUT_SECONDS, EngineFailure
from .model import (
    AZIMUTHS,
    DEFAULT_INSTALL_BUDGET,
    FREQUENCY_MHZ,
    HALF_POWER_BEAMWIDTH_DEG,
    MASTS,
    SCENARIOS,
    CoverageModel,
    load_case,
    option_costs,
)
from .search import plan_radio

WEB_DIR = Path(__file__).resolve().parent / "web"


class RadioPlanner:
    def __init__(self, directory: Path):
        self.case = load_case(directory)
        self.roof_costs = option_costs(self.case)
        self.basemap = (directory / "basemap.png").read_bytes()
        path = directory / "reference.json"
        self.reference = None
        if path.is_file():
            report = json.loads(path.read_bytes())
            if report["result"]["case_revision"] == self.case["revision"]:
                self.reference = report
        self.study = self._load_study(directory / "study.json")
        self.timed_study = self._load_study(directory / "timed-study.json")
        self._model = None

    def _load_study(self, path: Path) -> dict | None:
        if path.is_file():
            study = json.loads(path.read_bytes())
            if study["case_revision"] == self.case["revision"]:
                return study
        return None

    def metadata(self) -> dict:
        return {
            **{key: self.case[key] for key in (
                "revision", "name", "retrieved_at", "bounds", "map_bounds_m", "cell_m", "crs", "sources",
                "buildings", "candidate_indices",
                "terrain_missing_cells",
            )},
            "frequency_mhz": FREQUENCY_MHZ,
            "mast_options_m": MASTS,
            "azimuths_deg": AZIMUTHS,
            "beamwidth_deg": HALF_POWER_BEAMWIDTH_DEG,
            "candidate_base_costs": self.roof_costs,
            "default_install_budget": DEFAULT_INSTALL_BUDGET,
            "scenarios": [
                {"id": key, "label": label, "entry_loss_db": entry, "external_interference_dbm": interference,
                 "unknown_building_floors": floors}
                for key, label, entry, interference, floors in SCENARIOS
            ],
        }

    def install_budget(self, task: RadioTask) -> int:
        budget = task.input.install_budget or DEFAULT_INSTALL_BUDGET
        minimum = sum(sorted(self.roof_costs)[:task.input.towers])
        if task.input.towers > len(self.roof_costs) or minimum > budget:
            raise ValueError(f"Для {task.input.towers} вышек нужен бюджет от {minimum} у. е.")
        return budget

    def run(self, task: RadioTask) -> RadioResult:
        if task.input.case_revision != self.case["revision"]:
            raise EngineFailure("case_revision_changed", "The selected geodata revision is unavailable.")
        try:
            budget = self.install_budget(task)
        except ValueError as error:
            raise EngineFailure("infeasible_budget", str(error)) from error
        deadline = monotonic() + TASK_TIMEOUT_SECONDS
        try:
            if self._model is None:
                self._model = CoverageModel(self.case, deadline)
            result = plan_radio(self._model, task.input.towers, budget, task.max_evaluations, task.seed, deadline)
        except TimeoutError as error:
            raise EngineFailure("timeout", str(error)) from error
        return RadioResult.model_validate(result)
