"""Idempotently migrate existing SchemaRegistry rows into 1-node DecisionGraphRecord pipelines."""

from __future__ import annotations

import os

from sqlmodel import Session, select

from decision_engine.db.models import DecisionGraphRecord, GraphStatus, SchemaRegistry
from decision_engine.db.session import create_db_engine


def main() -> None:
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://decision:decision@localhost:5433/decision_engine",
    )
    engine = create_db_engine(db_url)
    created = 0
    with Session(engine) as session:
        schemas = session.exec(select(SchemaRegistry)).all()
        for sc in schemas:
            existing = session.exec(
                select(DecisionGraphRecord).where(DecisionGraphRecord.name == sc.name)
            ).first()
            if existing is not None:
                continue
            spec = {
                "name": sc.name,
                "description": sc.description or f"1-node decision pipeline ({sc.name})",
                "nodes": [
                    {
                        "id": "decide",
                        "type": "decision",
                        "questions": sc.questions_schema,
                    }
                ],
                "edges": [],
            }
            rec = DecisionGraphRecord(
                name=sc.name,
                version=1,
                status=GraphStatus.ACTIVE.value,
                description=sc.description,
                spec_json=spec,
            )
            session.add(rec)
            created += 1
        session.commit()
    print(f"Seeded {created} 1-node pipeline(s) from schema_registry.")


if __name__ == "__main__":
    main()
