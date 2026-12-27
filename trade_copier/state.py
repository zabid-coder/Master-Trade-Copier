from __future__ import annotations

from dataclasses import dataclass

from .models import PositionStatus, SignalStatus


ALLOWED_TRANSITIONS: dict[SignalStatus, set[SignalStatus]] = {
    SignalStatus.RECEIVED: {SignalStatus.PARSED, SignalStatus.REJECTED},
    SignalStatus.PARSED: {SignalStatus.VALIDATED, SignalStatus.REJECTED},
    SignalStatus.VALIDATED: {SignalStatus.WAITING_ENTRY, SignalStatus.EXECUTABLE, SignalStatus.REJECTED},
    SignalStatus.WAITING_ENTRY: {
        SignalStatus.EXECUTABLE,
        SignalStatus.EXPIRED,
        SignalStatus.REJECTED,
        SignalStatus.CANCELLED,
    },
    SignalStatus.EXECUTABLE: {SignalStatus.EXECUTING, SignalStatus.REJECTED, SignalStatus.CANCELLED},
    SignalStatus.EXECUTING: {SignalStatus.OPEN, SignalStatus.EXECUTION_FAILED},
    SignalStatus.OPEN: {SignalStatus.PARTIAL_TP, SignalStatus.BREAKEVEN, SignalStatus.CLOSED},
    SignalStatus.PARTIAL_TP: {SignalStatus.BREAKEVEN, SignalStatus.CLOSED},
    SignalStatus.BREAKEVEN: {SignalStatus.PARTIAL_TP, SignalStatus.CLOSED},
    SignalStatus.REJECTED: set(),
    SignalStatus.EXPIRED: set(),
    SignalStatus.CANCELLED: set(),
    SignalStatus.EXECUTION_FAILED: set(),
    SignalStatus.CLOSED: set(),
}


ALLOWED_POSITION_TRANSITIONS: dict[PositionStatus, set[PositionStatus]] = {
    PositionStatus.OPEN: {PositionStatus.PARTIAL_TP, PositionStatus.BREAKEVEN, PositionStatus.CLOSED},
    PositionStatus.PARTIAL_TP: {PositionStatus.PARTIAL_TP, PositionStatus.BREAKEVEN, PositionStatus.CLOSED},
    PositionStatus.BREAKEVEN: {PositionStatus.PARTIAL_TP, PositionStatus.CLOSED},
    PositionStatus.CLOSED: set(),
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


@dataclass
class PositionStateMachine:
    status: PositionStatus = PositionStatus.OPEN

    def can_transition(self, new_status: PositionStatus) -> bool:
        return new_status in ALLOWED_POSITION_TRANSITIONS[self.status]

    def transition(self, new_status: PositionStatus) -> None:
        if not self.can_transition(new_status):
            raise ValueError(f"Cannot transition position from {self.status} to {new_status}.")
        self.status = new_status
