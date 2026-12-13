"""What the engine records: decisions with reasons (the journal) and events for notifications."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Decision:
    """One decision of the bot, including a refusal. `reason` is for the bot owner, in words."""

    action: str
    reason: str
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Event:
    """Something the owner should hear about. The admin panel turns events into notifications."""

    type: str
    message: str
    details: dict[str, str] = field(default_factory=dict)
