"""ABB PanelSight Phase 3 Common Inspection Engine (perception only).

AI for perception. Mathematics and programming for deterministic processing.
Humans for ambiguity resolution. This package never outputs PASS or FAIL.

Importing this package never requires an API key, Django or network access.
"""
from .config import EngineConfig, config_from_django_settings, config_from_panelsight
from .contracts import (
    AcquisitionMetadata,
    EngineInput,
    InferenceOptions,
    acquisition_from_output,
    engine_input_from_acquisition,
    validate_engine_input,
)
from .engine import InspectionEngine
from .exceptions import (
    ConfigError,
    EngineError,
    InputValidationError,
    ProviderError,
)
from .orchestration import RequestBudget
from .presence import PresenceRegion
from .schemas import (
    ENGINE_VERSION,
    SCHEMA_VERSION,
    Agreement,
    ObservationStatus,
    PerceptionResult,
    PresenceState,
    ProcessingStatus,
    RowState,
    perception_json_schema,
)

__version__ = ENGINE_VERSION

__all__ = [
    "InspectionEngine", "EngineConfig", "config_from_panelsight", "config_from_django_settings",
    "EngineInput", "InferenceOptions", "AcquisitionMetadata", "acquisition_from_output",
    "engine_input_from_acquisition", "validate_engine_input", "PerceptionResult", "ProcessingStatus",
    "ObservationStatus", "RowState", "PresenceState", "Agreement", "PresenceRegion", "RequestBudget",
    "SCHEMA_VERSION", "ENGINE_VERSION", "perception_json_schema", "EngineError", "ConfigError",
    "InputValidationError", "ProviderError", "__version__",
]
