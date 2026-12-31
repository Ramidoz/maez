"""Load the plastic organs only on demand. Offline readers need no tensor runtime."""

from importlib import import_module

_EXPORTS = {
    "bridge": ("LivePlasticOrgan", "get_live_plastic_organ"),
    "motor": ("STRATEGIES", "WORKLOADS", "execute_workload", "run_autonomous_step"),
    "senses": ("BODY_DIM", "BodySnapshot", "sense_body"),
    "world_model": (
        "ActionChoice",
        "ConsolidationReport",
        "LearnStep",
        "PhysiologyState",
        "PlasticBodyBrain",
        "Prediction",
    ),
}
__all__ = sorted(name for names in _EXPORTS.values() for name in names)


def __getattr__(name):
    for module, names in _EXPORTS.items():
        if name in names:
            value = getattr(import_module(f"{__name__}.{module}"), name)
            globals()[name] = value
            return value
    raise AttributeError(name)
