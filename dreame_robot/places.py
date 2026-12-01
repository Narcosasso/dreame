"""I posti memorizzati: un file JSON con N slot (default 4).

Ogni posto ha un nome e le coordinate (mm) sulla mappa del robot.
Se il robot cambia mappa (nuova mappatura, reset) le coordinate vanno rifatte.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Place:
    name: str
    x: int | None = None
    y: int | None = None

    @property
    def is_set(self) -> bool:
        return self.x is not None and self.y is not None


class PlaceStore:
    def __init__(self, path: str | Path, slots: int = 4):
        self.path = Path(path)
        self.slots = slots
        self._lock = threading.Lock()
        self.places = [Place(f"Posto {i + 1}") for i in range(slots)]
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for i, item in enumerate(data.get("places", [])[:slots]):
                self.places[i] = Place(item.get("name") or f"Posto {i + 1}", item.get("x"), item.get("y"))

    def _check(self, index: int) -> None:
        if not 0 <= index < self.slots:
            raise IndexError(f"Il posto deve essere tra 1 e {self.slots}")

    def save(self) -> None:
        data = {"places": [asdict(p) for p in self.places]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, index: int) -> Place:
        self._check(index)
        return self.places[index]

    def update(self, index: int, name: str | None = None, x: int | None = None, y: int | None = None,
               clear: bool = False) -> Place:
        self._check(index)
        with self._lock:
            place = self.places[index]
            if name is not None:
                name = name.strip()[:40]
                place.name = name or f"Posto {index + 1}"
            if clear:
                place.x = place.y = None
            elif x is not None and y is not None:
                place.x, place.y = int(round(x)), int(round(y))
            self.save()
            return place

    def to_list(self) -> list[dict]:
        return [asdict(p) for p in self.places]
