"""What every route module gets. See docs/ARCHITECTURE.md."""
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .data import DataService
from .db import DB
from .research import Research
from .settings import Settings


@dataclass
class Ctx:
    db: DB
    data: DataService
    research: Research
    settings: Callable[[], Settings]  # loads the saved settings each call
    now: Callable[[], datetime]  # timezone-aware UTC
