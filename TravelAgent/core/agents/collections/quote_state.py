"""Quote Intake State — the durable progress of analyzing an uploaded quote and agreeing
on payment terms with the architect.

Same seam as `onboarding_mentor/learning_state.py`: within a single conversation LangGraph's
MemorySaver keeps the chat window, but the architect may step away mid-conversation (e.g.
after answering "how do you want to be paid?" but before confirming the breakdown), so this
module persists the *cross-turn* intake progress: what was extracted from the uploaded quote,
what payment model was chosen, and the resulting payment schedule.

Storage now: a small JSON file per case. Production seam: swap `_Store` for MongoDB (the repo
already uses it for auth) without changing the callers.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

_STORE_DIR = Path(__file__).parent / "_cases"

# status values the intake loop moves through, in order
STATUS_ANALYZING = "analyzing"                    # quote uploaded, not yet parsed
STATUS_AWAITING_PAYMENT_CHOICE = "awaiting_payment_choice"   # asked "how do you want to be paid?"
STATUS_AWAITING_BREAKDOWN = "awaiting_breakdown"   # asked how to split amounts across stages
STATUS_AWAITING_CONFIRMATION = "awaiting_confirmation"       # showed the final schedule for approval
STATUS_CONFIRMED = "confirmed"                     # architect approved; case is ready to go live


@dataclass
class PaymentInstallment:
    label: str              # e.g. "מקדמה", "סקיצה וקונספט"
    amount: float | None = None
    percent: float | None = None
    due_date: str = ""      # ISO date string, or "" if not yet set
    status: str = "pending"  # pending | paid


@dataclass
class QuoteIntake:
    case_id: str
    architect_id: str = "default"
    client_name: str = ""
    total_fee: float | None = None
    hourly_rate_overage: float | None = None       # ₪ per extra hour beyond the quote
    detected_stages: list[str] = field(default_factory=list)
    existing_terms: str = ""                        # payment terms text found in the upload, if any
    payment_model: str = ""                          # upfront_plus_stages | stages_only | half_half | custom
    upfront_percent: float | None = None
    payment_schedule: list[PaymentInstallment] = field(default_factory=list)
    status: str = STATUS_ANALYZING

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "QuoteIntake":
        known = {f: data[f] for f in cls.__dataclass_fields__ if f in data}
        schedule = known.pop("payment_schedule", []) or []
        obj = cls(**known)
        obj.payment_schedule = [PaymentInstallment(**row) for row in schedule]
        return obj

    def summary(self) -> str:
        """A one-line status for resuming a case mid-intake."""
        if self.status == STATUS_ANALYZING and not self.detected_stages:
            return "טרם הועלתה הצעת מחיר לניתוח."
        stages = f"{len(self.detected_stages)} שלבים" if self.detected_stages else "ללא שלבים מזוהים"
        fee = f"₪{self.total_fee:,.0f}" if self.total_fee else "סכום לא ידוע"
        return f"לקוח: {self.client_name or '—'}. {fee}, {stages}. סטטוס: {self.status}."


def new_case_id(architect_id: str = "default") -> str:
    """Fresh id for a newly uploaded quote (one case per client engagement)."""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", architect_id) or "default"
    return f"{safe}-{uuid.uuid4().hex[:8]}"


class _Store:
    """JSON-file case store. Replace with a Mongo-backed store for production."""

    def __init__(self, base_dir: Path = _STORE_DIR):
        self.base_dir = base_dir

    def _path(self, case_id: str) -> Path:
        safe_id = re.sub(r"[^A-Za-z0-9_-]+", "-", case_id) or "case"
        return self.base_dir / f"{safe_id}.json"

    def load(self, case_id: str) -> QuoteIntake | None:
        path = self._path(case_id)
        if not path.is_file():
            return None
        try:
            return QuoteIntake.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            return None

    def save(self, state: QuoteIntake) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(state.case_id)
        path.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")


_STORE = _Store()


def load_case(case_id: str, architect_id: str = "default") -> QuoteIntake:
    return _STORE.load(case_id) or QuoteIntake(case_id=case_id, architect_id=architect_id)


def save_case(state: QuoteIntake) -> None:
    _STORE.save(state)
