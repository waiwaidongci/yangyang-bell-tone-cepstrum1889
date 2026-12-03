from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ListeningVerdict(StrEnum):
    NORMAL = "normal"
    OFF_TUNE = "off_tune"
    RE_RECORD = "re_record"


class ListeningOrderKind(StrEnum):
    NEW_PAIR = "new_pair"
    MAKEUP = "makeup"
