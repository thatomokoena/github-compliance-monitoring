"""Data contract loading and validation engine (pipeline-agnostic).

Contract *assets* (ODCS YAML, generated JSON Schema) live with each pipeline
under ``<pipeline>/contracts/``. This package holds the shared evaluation logic.
"""

from shared.data_contract.validator import ContractValidator, ContractViolation

__all__ = ["ContractValidator", "ContractViolation"]
