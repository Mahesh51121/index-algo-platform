"""R-multiple targets: R = |entry - initial SL|; target = entry +/- R x RR. Research levels only."""
from pydantic import BaseModel, model_validator


class TargetConfig(BaseModel):
    rr: list[float] = [1.0, 2.0, 3.0]
    exit_fractions: list[float] = [0.5, 0.25, 0.25]

    @model_validator(mode="after")
    def _check(self):
        if not self.rr or any(r <= 0 for r in self.rr) or self.rr != sorted(set(self.rr)):
            raise ValueError("rr must be positive and strictly increasing")
        if len(self.exit_fractions) != len(self.rr):
            raise ValueError("one exit fraction per target")
        if any(not 0 < f <= 1 for f in self.exit_fractions) or sum(self.exit_fractions) > 1 + 1e-9:
            raise ValueError("exit fractions must be in (0, 1] and sum to at most 1")
        return self


def compute_targets(direction: int, entry: float, stop: float, cfg: TargetConfig) -> list[float]:
    risk = abs(entry - stop)
    if risk <= 0:
        raise ValueError("zero risk")
    return [entry + direction * risk * rr for rr in cfg.rr]
