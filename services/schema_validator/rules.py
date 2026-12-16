from pydantic import Field

from shared.contracts import StrictModel
from shared.database import connect


class Rules(StrictModel):
    max_value: int = Field(default=1_000_000, ge=0, le=1_000_000, strict=True)
    txt_max_lines: int = Field(default=1000, ge=1, le=1000, strict=True)


def initialize():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS validation_rules (
            singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK(singleton),
            version INTEGER NOT NULL, max_value INTEGER NOT NULL, txt_max_lines INTEGER NOT NULL)""")
        db.execute("""INSERT INTO validation_rules(singleton, version, max_value, txt_max_lines)
            VALUES (true, 1, 1000000, 1000) ON CONFLICT DO NOTHING""")


def current():
    with connect() as db:
        return db.execute("SELECT version, max_value, txt_max_lines FROM validation_rules WHERE singleton").fetchone()
