"""The weekly review: what closed and opened that week, and three notes to fill in."""
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import journal

NOTES = ("went_well", "went_wrong", "next_week")


class Notes(BaseModel):
    model_config = ConfigDict(extra="forbid")
    went_well: str = Field("", max_length=4000)
    went_wrong: str = Field("", max_length=4000)
    next_week: str = Field("", max_length=4000)


def router(ctx):
    api = APIRouter()

    def monday(text) -> date:
        try:
            day = date.fromisoformat(text)
        except ValueError:
            raise HTTPException(422, "The week must be given as its Monday, YYYY-MM-DD")
        if day.weekday() != 0 or day.year < 1990 or day > ctx.now().date() + timedelta(days=7):
            raise HTTPException(422, "The week must be given as its Monday, not in the future")
        return day

    def load():
        with ctx.db.connect() as con:
            built, _, plans = journal.load(con)
            trades = journal.attach(built["trades"], journal.entries(con), plans)[0]
            saved = {r["week_start"]: dict(r) for r in con.execute("SELECT * FROM weekly_reviews")}
        return trades, saved

    def view(trades, saved, start: date):
        notes = saved.get(start.isoformat(), {})
        return journal.week(trades, start) | {k: notes.get(k, "") for k in NOTES} | {"updated_at": notes.get("updated_at")}

    @api.get("/api/reviews")
    def listing():
        trades, saved = load()
        weeks = {journal.monday_of(ctx.now().date())} | {date.fromisoformat(w) for w in saved} | \
            {journal.monday_of(date.fromisoformat(day)) for t in trades
             for day in (t["opened"], *(x["date"] for x in t["exits"]))}
        return [view(trades, saved, w) for w in sorted(weeks, reverse=True)[:104]]

    @api.get("/api/reviews/{week}")
    def one(week: str):
        return view(*load(), monday(week))

    @api.put("/api/reviews/{week}")
    def save(week: str, notes: Notes):
        start, now = monday(week).isoformat(), ctx.now().isoformat(timespec="seconds")
        with ctx.db.connect() as con:
            con.execute("INSERT INTO weekly_reviews VALUES (?,?,?,?,?,?) ON CONFLICT(week_start) DO UPDATE SET"
                        " went_well=excluded.went_well, went_wrong=excluded.went_wrong, next_week=excluded.next_week,"
                        " updated_at=excluded.updated_at", (start, notes.went_well, notes.went_wrong, notes.next_week, now, now))
        return view(*load(), date.fromisoformat(start))

    return api
