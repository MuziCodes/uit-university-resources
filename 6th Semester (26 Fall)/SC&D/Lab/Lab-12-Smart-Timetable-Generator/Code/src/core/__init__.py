"""Public Application Layer exports (Validator, Schedulers, Service Facade)."""

from __future__ import annotations

from .scheduler import (
    CSPBacktrackingStrategy,
    GenerationResult,
    GreedyHeuristicStrategy,
    SchedulingStrategy,
    SimulatedAnnealingOptimizer,
)
from .service import (
    AddEntryCommand,
    EditEntryCommand,
    RemoveEntryCommand,
    ReplaceTimetableCommand,
    SchedulerService,
    TimetableObserver,
)
from .validator import (
    ConstraintRule,
    ConstraintValidator,
    DuplicateEntryRule,
    InstructorAvailabilityRule,
    InstructorOverlapRule,
    ReferentialIntegrityRule,
    RoomCapacityRule,
    RoomOverlapRule,
    RoomTypeRule,
    SectionOverlapRule,
)

__all__ = [
    "AddEntryCommand",
    "CSPBacktrackingStrategy",
    "ConstraintRule",
    "ConstraintValidator",
    "DuplicateEntryRule",
    "EditEntryCommand",
    "GenerationResult",
    "GreedyHeuristicStrategy",
    "InstructorAvailabilityRule",
    "InstructorOverlapRule",
    "ReferentialIntegrityRule",
    "RemoveEntryCommand",
    "ReplaceTimetableCommand",
    "RoomCapacityRule",
    "RoomOverlapRule",
    "RoomTypeRule",
    "SchedulerService",
    "SchedulingStrategy",
    "SectionOverlapRule",
    "SimulatedAnnealingOptimizer",
    "TimetableObserver",
]
