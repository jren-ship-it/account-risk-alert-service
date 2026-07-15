from datetime import date

from pydantic import BaseModel, field_validator


class RunRequest(BaseModel):
    source_uri: str
    month: date
    dry_run: bool = False

    @field_validator("month")
    @classmethod
    def month_must_start_on_first_day(cls, value: date) -> date:
        if value.day != 1:
            raise ValueError("month must be the first day of a month")
        return value
