"""Named accounts used only by the isolated analyst workflow."""

import os
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Actor:
    username: str
    role: Literal["analyst", "lead"]


def workflow_enabled():
    return os.getenv("O3V2_ANALYST_WORKFLOW") == "1"


def configured_accounts():
    if not workflow_enabled():
        return {}
    analyst = os.getenv("O3V2_ANALYST_USER", "")
    lead = os.getenv("O3V2_LEAD_USER", "")
    analyst_password = os.getenv("O3V2_ANALYST_PASSWORD", "")
    lead_password = os.getenv("O3V2_LEAD_PASSWORD", "")
    if (
        any(not name or name.strip() != name or ":" in name for name in (analyst, lead))
        or analyst.casefold() == lead.casefold()
        or len(analyst_password) < 8
        or len(lead_password) < 8
        or analyst_password == lead_password
    ):
        raise RuntimeError(
            "Configure distinct O3V2_ANALYST_USER and O3V2_LEAD_USER values and distinct "
            "O3V2_ANALYST_PASSWORD and O3V2_LEAD_PASSWORD values of at least 8 characters"
        )
    return {
        Actor(analyst, "analyst"): analyst_password,
        Actor(lead, "lead"): lead_password,
    }


def configured_actors():
    return tuple(configured_accounts())
