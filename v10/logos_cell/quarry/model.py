import json
from pathlib import Path
from tempfile import NamedTemporaryFile

CASE_DIR = Path(__file__).resolve().parent / "case"
SCENARIOS = (("favorable", -1), ("central", 0), ("conservative", 1))
MAX_BLOCKS = 4
DEFAULT_ROCK_BUDGET_M3 = 64_000_000
DEFAULT_EVALUATIONS = 700

Score = tuple[int, int, int]
Cluster = tuple[int, ...]


class QuarryModel:
    def __init__(self, case: dict):
        self.case = case
        self.candidates = {block["id"]: block for block in case["blocks"] if not block["exclusions"]}
        cells = {(block["row"], block["col"]): uid for uid, block in self.candidates.items()}
        self.neighbors = {}
        for (row, col), uid in cells.items():
            nearby = [(row + 1, col), (row - 1, col), (row, col + 1), (row, col - 1)]
            self.neighbors[uid] = {cells[cell] for cell in nearby if cell in cells}
        self.coal = {uid: tuple(item["coal_t"] for item in block["scenarios"])
                     for uid, block in self.candidates.items()}
        self.rock = {uid: tuple(item["rock_m3"] for item in block["scenarios"])
                     for uid, block in self.candidates.items()}

    def available(self, rock_budget_m3: int) -> list[int]:
        return [uid for uid, rock in self.rock.items() if max(rock) <= rock_budget_m3]

    def frontier(self, cluster: Cluster) -> set[int]:
        return set().union(*(self.neighbors[uid] for uid in cluster)).difference(cluster)

    def connected(self, cluster: Cluster) -> bool:
        remaining = set(cluster)
        visited = [remaining.pop()]
        while visited:
            adjacent = self.neighbors[visited.pop()] & remaining
            remaining.difference_update(adjacent)
            visited.extend(adjacent)
        return not remaining

    def volumes(self, cluster: Cluster) -> tuple[tuple[int, ...], tuple[int, ...]]:
        coal = tuple(sum(self.coal[uid][scenario] for uid in cluster) for scenario in range(len(SCENARIOS)))
        rock = tuple(sum(self.rock[uid][scenario] for uid in cluster) for scenario in range(len(SCENARIOS)))
        return coal, rock

    def score(self, cluster: Cluster) -> Score:
        coal, rock = self.volumes(cluster)
        return min(coal), coal[1], -max(rock)

    def describe(self, cluster: Cluster) -> dict:
        coal, rock = self.volumes(cluster)
        return {"blocks": list(cluster), "coal_t": list(coal), "rock_m3": list(rock)}


def load_case(directory: Path = CASE_DIR) -> dict:
    return json.loads((directory / "case.json").read_text(encoding="utf-8"))


def write_snapshot_file(path: Path, data: bytes) -> None:
    staging = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            staging = Path(temporary.name)
            temporary.write(data)
        staging.replace(path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
