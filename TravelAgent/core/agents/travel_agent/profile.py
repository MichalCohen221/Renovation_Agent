"""Customer profile — built and edited by the customer (UI "My profile" screen or CLI).

The profile holds only NAMES and TYPES of the customer's memberships, loyalty programs and
credit cards, plus a few travel preferences. It never stores card numbers, IDs or
passwords: a validator rejects any value that looks like a card/ID number.

Storage: one local JSON file per machine (single local user), under TRAVEL_AGENT_HOME or
~/.travel_agent/. The same folder keeps the last search session (the options the customer
chooses from on the next turn).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

_DIR = Path(__file__).parent
_LONG_DIGITS = re.compile(r"\d[\d\s-]{6,}\d")   # 8+ digits, possibly spaced/dashed


def _no_sensitive_numbers(value: str) -> str:
    if value and _LONG_DIGITS.search(value):
        raise ValueError("אין להזין מספרי כרטיס או מספרי זיהוי — רק שם/סוג.")
    return value.strip() if isinstance(value, str) else value


class Membership(BaseModel):
    name: str                       # e.g. "חבר", "הייטק זון"
    notes: str = ""                 # e.g. "ועד עובדי משרד X"

    _v = field_validator("name", "notes")(_no_sensitive_numbers)


class LoyaltyProgram(BaseModel):
    name: str                       # e.g. "מתמיד (אל על)", "Marriott Bonvoy"
    tier: str = ""                  # e.g. "Gold"
    points_balance: int | None = None
    notes: str = ""

    _v = field_validator("name", "tier", "notes")(_no_sensitive_numbers)


class CreditCard(BaseModel):
    issuer: str                     # e.g. "ישראכרט"
    card_name: str = ""             # e.g. "FLY CARD", "כרטיס הייטק זון"
    notes: str = ""

    _v = field_validator("issuer", "card_name", "notes")(_no_sensitive_numbers)


class TravelPreferences(BaseModel):
    home_airport: str = "TLV"
    default_travelers: int = 2
    notes: str = ""                 # e.g. "מעדיפים טיסות ישירות"


class CustomerProfile(BaseModel):
    display_name: str = ""
    memberships: list[Membership] = Field(default_factory=list)
    loyalty_programs: list[LoyaltyProgram] = Field(default_factory=list)
    credit_cards: list[CreditCard] = Field(default_factory=list)
    preferences: TravelPreferences = Field(default_factory=TravelPreferences)
    updated_at: str = ""

    _v = field_validator("display_name")(_no_sensitive_numbers)

    def is_empty(self) -> bool:
        return not (self.memberships or self.loyalty_programs or self.credit_cards)

    def benefit_items(self) -> list[str]:
        """Flat list of the customer's benefit sources, as the agent refers to them."""
        items = [f"מועדון: {m.name}" for m in self.memberships]
        items += [f"תוכנית נאמנות: {p.name}" + (f" ({p.tier})" if p.tier else "")
                  for p in self.loyalty_programs]
        items += [f"כרטיס אשראי: {c.issuer}" + (f" {c.card_name}" if c.card_name else "")
                  for c in self.credit_cards]
        return items

    def search_terms(self) -> list[str]:
        """Names only — what may be sent to a web search (no personal details)."""
        terms = [m.name for m in self.memberships]
        terms += [p.name for p in self.loyalty_programs]
        terms += [c.card_name or c.issuer for c in self.credit_cards]
        return [t for t in terms if t and t != "אחר"]

    def summary(self) -> str:
        if self.is_empty():
            return "(הפרופיל ריק — הלקוח עדיין לא הזין מועדונים, כרטיסים או תוכניות נאמנות.)"
        lines = ["הטבות שבידי הלקוח:"] + [f"- {i}" for i in self.benefit_items()]
        p = self.preferences
        lines.append(f"העדפות: יציאה מ-{p.home_airport}, {p.default_travelers} נוסעים"
                     + (f", {p.notes}" if p.notes else ""))
        return "\n".join(lines)


# --- storage -----------------------------------------------------------------

def data_dir() -> Path:
    base = os.environ.get("TRAVEL_AGENT_HOME") or str(Path.home() / ".travel_agent")
    return Path(base).expanduser()


def profile_path() -> Path:
    return data_dir() / "profile.json"


def load_profile(path: str | Path | None = None) -> CustomerProfile:
    p = Path(path) if path else profile_path()
    if not p.is_file():
        return CustomerProfile()
    try:
        return CustomerProfile.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return CustomerProfile()


def save_profile(profile: CustomerProfile, path: str | Path | None = None) -> Path:
    p = Path(path) if path else profile_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    profile.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    p.write_text(json.dumps(profile.model_dump(), ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p


def load_catalog() -> dict:
    """Dropdown suggestions for the profile screen."""
    return yaml.safe_load((_DIR / "catalog.yaml").read_text(encoding="utf-8")) or {}


# --- last search session (options the customer will choose from) ------------

def _session_path() -> Path:
    return data_dir() / "last_search.json"


def save_session(data: dict) -> None:
    p = _session_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_session() -> dict:
    p = _session_path()
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
