import json
from pathlib import Path
from time import monotonic

import numpy as np

CASE_DIR = Path(__file__).resolve().parent / "case"
MASTS = (3, 9)
AZIMUTHS = tuple(range(0, 360, 45))
OPTIONS_PER_SITE = len(MASTS) * len(AZIMUTHS)
HALF_POWER_BEAMWIDTH_DEG = 65
MAX_BACK_LOSS_DB = 30
MAX_TOWERS = 6
MAX_EVALUATIONS = 12000
DEFAULT_INSTALL_BUDGET = 84
SCENARIOS = (
    ("low", "Малые потери", 12.0, -108.0, 2),
    ("typical", "Номинальный", 19.0, -102.0, 3),
    ("high", "Высокие потери", 26.0, -96.0, 5),
)
FREQUENCY_MHZ = 3500
EIRP_DBM = 43.0
SENSITIVITY_DBM = -100.0
MIN_SINR_DB = 4.0
NOISE_DBM = -94.0
COCHANNEL_LOAD = 0.50


def milliwatts(dbm):
    return np.power(10.0, np.asarray(dbm) / 10.0)


def roof_cost(building: dict) -> int:
    """Estimate site effort in planning units using the published building record."""
    return 14 + min(building["floors"], 12) + (3 if building["area"] < 350 else 0)


def option_costs(case: dict) -> tuple[int, ...]:
    return tuple(roof_cost(case["buildings"][index]) for index in case["candidate_indices"])


class CoverageModel:
    def __init__(self, case: dict, deadline: float = float("inf")):
        self.case = case
        self.buildings = case["buildings"]
        self.site_ids = case["candidate_indices"]
        self.roof_costs = option_costs(case)
        self.costs = tuple(base + (5 if mast == 9 else 0) for base in self.roof_costs for mast in MASTS for _ in AZIMUTHS)
        self.cheapest_roofs = tuple(sorted(range(len(self.site_ids)), key=self.roof_costs.__getitem__))
        self.points = np.array([building["point"] for building in self.buildings])
        self.terrain = np.asarray(case["terrain"], dtype=float)
        self.obstacles = np.asarray(case["obstacle"], dtype=float)
        self.owner = np.asarray(case["owner"], dtype=int)
        self.cell = case["cell_m"]
        columns, rows = self._grid_indices(self.points)
        self.ground = self.terrain[rows, columns]
        self.noise = milliwatts(NOISE_DBM) + milliwatts([row[3] for row in SCENARIOS])
        self.min_signal = milliwatts(SENSITIVITY_DBM)
        self.min_ratio = milliwatts(MIN_SINR_DB)
        self.links = self._prepare_links(deadline)

    def _grid_indices(self, points):
        grid = (points / self.cell).astype(int)
        return (
            grid[..., 0].clip(0, self.terrain.shape[1] - 1),
            grid[..., 1].clip(0, self.terrain.shape[0] - 1),
        )

    def _prepare_links(self, deadline: float) -> np.ndarray:
        links = []
        wavelength = 299.792458 / FREQUENCY_MHZ
        targets = np.arange(len(self.buildings))[:, None]
        indoor_loss = np.asarray([row[2] for row in SCENARIOS])[:, None]
        unknown_floors = np.array([building["floors"] is None for building in self.buildings])
        default_heights = 3.1 * np.asarray([row[4] for row in SCENARIOS])[:, None, None]
        for site_id in self.site_ids:
            if monotonic() >= deadline:
                raise TimeoutError("Link preparation exceeded the task deadline")
            offset = self.points - self.points[site_id]
            bearing = np.degrees(np.arctan2(offset[:, 0], offset[:, 1]))
            relative = (bearing[None, :] - np.asarray(AZIMUTHS)[:, None] + 180) % 360 - 180
            pattern_loss = np.minimum(12 * (relative / HALF_POWER_BEAMWIDTH_DEG) ** 2, MAX_BACK_LOSS_DB)
            pattern_loss[:, site_id] = 0
            distance = np.linalg.norm(offset, axis=1).clip(10)
            segments = np.ceil(distance / self.cell).astype(int)
            step = np.arange(1, segments.max())
            if not step.size:
                step = np.array([1])
            fraction = (step / segments[:, None]).clip(0.001, 0.999)
            valid = step < segments[:, None]
            sample = self.points[site_id] + fraction[..., None] * offset[:, None, :]
            columns, rows = self._grid_indices(sample)
            owner = self.owner[rows, columns]
            # Terminal buildings are represented by the rooftop height and the indoor loss.
            unknown = (owner >= 0) & unknown_floors[owner.clip(0)]
            clutter = np.where(unknown, default_heights, self.obstacles[rows, columns])
            clutter = np.where((owner == site_id) | (owner == targets), 0, clutter)
            obstacle_height = self.terrain[rows, columns] + clutter
            receiver_height = self.ground + 1.5
            d1 = distance[:, None] * fraction
            d2 = distance[:, None] - d1
            fresnel = np.sqrt((2 / wavelength) * (1 / d1 + 1 / d2))
            for mast in MASTS:
                transmitter_height = self.ground[site_id] + self.buildings[site_id]["height"] + mast
                ray_height = transmitter_height + (receiver_height[:, None] - transmitter_height) * fraction
                nu = np.max(np.where(valid, (obstacle_height - ray_height) * fresnel, -1), axis=2)
                edge = np.where(nu > -0.78, 6.9 + 20 * np.log10(np.sqrt((nu - 0.1) ** 2 + 1) + nu - 0.1), 0)
                slant = np.hypot(distance, transmitter_height - receiver_height)
                free_space_loss = 32.45 + 20 * np.log10(FREQUENCY_MHZ) + 20 * np.log10(slant / 1000)
                received = EIRP_DBM - free_space_loss - edge - indoor_loss
                links.extend(milliwatts(received[None, :, :] - pattern_loss[:, None, :]))
        return np.asarray(links)

    def layout_cost(self, layout: tuple[int, ...]) -> int:
        return sum(self.costs[option] for option in layout)

    def _signal_and_interference(self, layout: tuple[int, ...]) -> tuple[np.ndarray, np.ndarray]:
        signals = self.links[list(layout)]
        serving = signals.max(axis=0)
        interference = (signals.sum(axis=0) - serving) * COCHANNEL_LOAD + self.noise[:, None]
        return serving, interference

    def margins(self, layout: tuple[int, ...]) -> np.ndarray:
        serving, interference = self._signal_and_interference(layout)
        return 10 * np.log10(np.minimum(serving / self.min_signal, serving / interference / self.min_ratio))

    def score(self, layout: tuple[int, ...]) -> tuple[int, int, int]:
        serving, interference = self._signal_and_interference(layout)
        covered = np.count_nonzero((serving >= self.min_signal) & (serving >= interference * self.min_ratio), axis=1)
        return int(covered.min()), int(covered[1]), -self.layout_cost(layout)

    def describe(self, layout: tuple[int, ...]) -> dict:
        margins = self.margins(layout)
        sites = []
        for option in layout:
            site, settings = divmod(option, OPTIONS_PER_SITE)
            height, direction = divmod(settings, len(AZIMUTHS))
            idx = self.site_ids[site]
            sites.append({"building_index": idx, "mast_m": MASTS[height], "azimuth_deg": AZIMUTHS[direction],
                          "install_cost": self.costs[option]})
        return {
            "sites": sites,
            "install_cost": self.layout_cost(layout),
            "coverage": [int(np.count_nonzero(row >= 0)) for row in margins],
            # Keep rounding from turning a failed link into a passed one on the map.
            "margin_db": np.where((margins < 0) & (margins > -0.005), -0.01, margins).round(2).tolist(),
        }


def load_case(path: Path = CASE_DIR) -> dict:
    return json.loads((path / "case.json").read_text(encoding="utf-8"))
