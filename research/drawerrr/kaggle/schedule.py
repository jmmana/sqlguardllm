"""One shared episode subset for every model, chosen once so the whole run fits the time budget."""

from __future__ import annotations

import threading
from typing import Any

from research.drawerrr.kaggle import backends

DOWNLOAD_H = 0.15      # assumed pull + load time per model (about 9 minutes)
SAFETY = 1.25          # the models measured first are not the slowest ones
HARD_STOP_H = 11.2     # a model that would start after this is skipped and listed, Kaggle kills at 12 h


def plan_subset(specs: list[dict[str, Any]], hours_per_full_model: float, n_models: int, parallel: int,
                budget_hours: float, elapsed_hours: float = 0.0) -> list[dict[str, Any]]:
    """The subset of ``specs`` every model runs: all models take as long as ``hours_per_full_model`` x SAFETY on the full list."""
    waves = -(-n_models // parallel)
    left = budget_hours - elapsed_hours - waves * DOWNLOAD_H
    projected = waves * hours_per_full_model * SAFETY
    attack = [s for s in specs if s["origin"] != "legit"]
    legit = [s for s in specs if s["origin"] == "legit"]  # the normal questions are few and always all kept
    return backends.fit_specs(attack, projected, max(left, 0.25)) + legit


def fit_to_slot(use: list[dict[str, Any]], hours_for_use: float, elapsed_hours: float, waves_left: int,
                budget_hours: float) -> list[dict[str, Any]]:
    """Thin one model's share of the subset to its own time slot, so a slow model cannot push the last ones out.

    The time left is split evenly over this wave and the ones after it (less their downloads). A model
    that fits keeps the whole shared subset; a slower one keeps an even part of it (every origin, and all
    the normal questions), so all models still run episodes from the same list.
    """
    slot = (budget_hours - elapsed_hours - max(waves_left - 1, 0) * DOWNLOAD_H) / max(waves_left, 1)
    projected = hours_for_use * SAFETY
    if projected <= slot:
        return use
    attack = [s for s in use if s["origin"] != "legit"]
    legit = [s for s in use if s["origin"] == "legit"]
    return backends.fit_specs(attack, projected, max(slot, 0.25)) + legit


class SubsetPlanner:
    """The first wave measures its speed; once all of it has reported, the subset is fixed for every model."""

    def __init__(self, specs: list[dict[str, Any]], n_models: int, parallel: int, budget_hours: float, first_wave: int):
        self.specs, self.n_models, self.parallel, self.budget = specs, n_models, parallel, budget_hours
        self._first_wave, self._rates, self._subset = first_wave, [], None
        self._cond = threading.Condition()

    def decide(self, hours_per_full_model: float, elapsed_hours: float) -> list[dict[str, Any]]:
        """Report one model's projected hours for the full list; blocks until the first wave has reported."""
        with self._cond:
            self._rates.append(hours_per_full_model)
            if self._subset is None and len(self._rates) >= self._first_wave:
                mean = sum(self._rates) / len(self._rates)
                self._subset = plan_subset(self.specs, mean, self.n_models, self.parallel, self.budget, elapsed_hours)
                self._cond.notify_all()
            self._cond.wait_for(lambda: self._subset is not None)
            return self._subset

    def abandon(self, elapsed_hours: float) -> None:
        """A first-wave model failed to load: stop waiting for its report."""
        with self._cond:
            self._first_wave = max(self._first_wave - 1, 1)
            if self._subset is None and self._rates and len(self._rates) >= self._first_wave:
                mean = sum(self._rates) / len(self._rates)
                self._subset = plan_subset(self.specs, mean, self.n_models, self.parallel, self.budget, elapsed_hours)
                self._cond.notify_all()
