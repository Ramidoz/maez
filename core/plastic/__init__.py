"""Maez Plastic Body-Brain: real PyTorch non-LLM neural organs that learn from lived hardware."""

from core.plastic.bridge import LivePlasticOrgan, get_live_plastic_organ
from core.plastic.motor import STRATEGIES, WORKLOADS, execute_workload, run_autonomous_step
from core.plastic.senses import BODY_DIM, BodySnapshot, sense_body
from core.plastic.world_model import (
    ActionChoice,
    ConsolidationReport,
    LearnStep,
    PhysiologyState,
    PlasticBodyBrain,
    Prediction,
)

__all__ = [
    "ActionChoice",
    "BODY_DIM",
    "BodySnapshot",
    "ConsolidationReport",
    "LearnStep",
    "LivePlasticOrgan",
    "PhysiologyState",
    "PlasticBodyBrain",
    "Prediction",
    "STRATEGIES",
    "WORKLOADS",
    "execute_workload",
    "get_live_plastic_organ",
    "run_autonomous_step",
    "sense_body",
]
