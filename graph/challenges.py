"""``config/challenges.yaml``: the eight challenge queries and their default fault profiles.

P37 runner; the challenge prompts P42-P49 run them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["Challenge", "load_challenge", "load_challenges"]

CHALLENGES_FILE: Final[str] = "challenges.yaml"


class Challenge(AraModel):
    """One challenge: its number, title, query and default failure-injection profile."""

    number: int = Field(ge=1)
    title: str = Field(min_length=1)
    query: str = Field(min_length=10)
    faults: str = "off"


def load_challenges(config_dir: Path | None = None) -> dict[int, Challenge]:
    """Load every challenge, keyed by number.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / CHALLENGES_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return {
            int(number): Challenge(number=int(number), **entry)
            for number, entry in raw["challenges"].items()
        }
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": CHALLENGES_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": CHALLENGES_FILE}
        ) from exc


def load_challenge(number: int, config_dir: Path | None = None) -> Challenge:
    """Return challenge ``number``.

    Raises:
        ara.errors.ConfigError: There is no such challenge.
    """
    found = load_challenges(config_dir)
    if number not in found:
        raise ConfigError(
            f"there is no challenge {number}; known: {', '.join(str(n) for n in sorted(found))}",
            context={"challenge": str(number)},
        )
    return found[number]
