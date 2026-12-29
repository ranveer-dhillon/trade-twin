import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_ACCOUNT = 10_000_000_000


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    account_currency: Literal["CAD", "USD"] = "CAD"
    # No default: position sizing must not run on an invented balance.
    account_size: float | None = Field(None, gt=0)
    risk_per_trade_pct: float = Field(1.0, gt=0, le=10)
    # How long a swing trade is expected to last, in trading sessions: used to warn about earnings.
    holding_sessions: int = Field(20, ge=1, le=250)
    markets: list[Literal["US", "TSX"]] = Field(["US", "TSX"], min_length=1)
    setups: list[Literal["pullback", "breakout"]] = ["pullback", "breakout"]
    breakout_volume_multiple: float = Field(1.5, ge=1, le=10)
    price_provider: Literal["yfinance", "yahoo_chart"] = "yfinance"
    use_fallback_provider: bool = True
    history_years: int = Field(5, ge=2, le=20)

    @field_validator("account_size")
    @classmethod
    def _plausible(cls, v):
        if v is not None and v > MAX_ACCOUNT:
            raise ValueError(f"Account size must be {MAX_ACCOUNT:,} or less.")
        return v


def load(db) -> Settings:
    with db.connect() as con:
        row = con.execute("SELECT value FROM settings WHERE key='settings'").fetchone()
    if not row:
        return Settings()
    stored = json.loads(row["value"])
    if (stored.get("account_size") or 0) > MAX_ACCOUNT:  # saved before there was a limit
        stored["account_size"] = None
    return Settings(**stored)


def save(db, settings: Settings):
    with db.connect() as con:
        con.execute("INSERT OR REPLACE INTO settings VALUES ('settings', ?)",
                    (settings.model_dump_json(),))
