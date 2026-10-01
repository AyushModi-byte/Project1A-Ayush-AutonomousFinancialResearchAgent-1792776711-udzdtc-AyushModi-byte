"""Shared Pydantic configuration for every ARA-1 domain model.

Two base classes, and the choice between them is deliberate:

* :class:`AraModel` is **frozen**. Evidence, provenance, a verification verdict and a calculation
  record are statements about what was observed or derived; once created they must not be edited in
  place, because a later mutation would invalidate the citation that points at them. Frozen models
  are also hashable, which the dedupe reducers in :mod:`ara.models.state` rely on.
* :class:`MutableAraModel` is for the few objects that genuinely evolve during a run — a plan being
  revised, a budget being spent down.

Both forbid unknown fields. A tool or an LLM that returns an unexpected key is a signal worth
failing on, not something to absorb silently: silent absorption is how a renamed provider field
becomes a missing number in a report.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

__all__ = ["AraModel", "MutableAraModel"]


class AraModel(BaseModel):
    """Immutable, strictly-validated base for records of fact."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        validate_default=True,
        # Keep validation errors free of the offending value: a bad payload may carry a secret.
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )


class MutableAraModel(BaseModel):
    """Base for the few models that are updated in place during a run."""

    model_config = ConfigDict(
        frozen=False,
        validate_assignment=True,
        extra="forbid",
        validate_default=True,
        hide_input_in_errors=True,
        str_strip_whitespace=True,
    )
