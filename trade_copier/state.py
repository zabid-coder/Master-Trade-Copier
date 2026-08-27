from __future__ import annotations

from dataclasses import dataclass

from .models import SignalStatus


ALLOWED_TRANSITIONS: dict[SignalStatus, set[SignalStatus]] = {
    SignalStatus.RECEIVED: {SignalStatus.PARSED, SignalStatus.REJECTED},
    SignalStatus.PARSED: {SignalStatus.VALIDATED, SignalStatus.REJECTED},
    SignalStatus.VALIDATED: {SignalStatus.WAITING_ENTRY, SignalStatus.EXECUTABLE, SignalStatus.REJECTED},
    SignalStatus.WAITING_ENTRY: {SignalStatus.EXECUTABLE, SignalStatus.EXPIRED, SignalStatus.REJECTED},
    SignalStatus.EXECUTABLE: {SignalStatus.EXECUTING, SignalStatus.REJECTED},
    SignalStatus.EXECUTING: {SignalStatus.OPEN, SignalStatus.EXECUTION_FAILED},
    SignalStatus.OPEN: {SignalStatus.PARTIAL_TP, SignalStatus.BREAKEVEN, SignalStatus.CLOSED},
    SignalStatus.PARTIAL_TP: {SignalStatus.BREAKEVEN, SignalStatus.CLOSED},
    SignalStatus.BREAKEVEN: {SignalStatus.PARTIAL_TP, SignalStatus.CLOSED},
    SignalStatus.REJECTED: set(),
    SignalStatus.EXPIRED: set(),
    SignalStatus.EXECUTION_FAILED: set(),
    SignalStatus.CLOSED: set(),
}


@dataclass
class SignalStateMachine:
    status: SignalStatus = SignalStatus.RECEIVED

    def can_transition(self, new_status: SignalStatus) -> bool:
        return new_status in ALLOWED_TRANSITIONS[self.status]

    def transition(self, new_status: SignalStatus) -> None:
        if not self.can_transition(new_status):
            raise ValueError(f"Cannot transition signal from {self.status} to {new_status}.")
        self.status = new_status

