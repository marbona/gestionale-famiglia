from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from . import models, schemas
from .database import get_db

router = APIRouter(prefix="/api/extra-events")
Database = Annotated[Session, Depends(get_db)]


def get_event(db: Session, event_id: int) -> models.ExtraEvent:
    event = db.scalar(
        select(models.ExtraEvent)
        .where(models.ExtraEvent.id == event_id)
        .options(selectinload(models.ExtraEvent.expenses))
    )
    if event is None:
        raise HTTPException(404, "Evento non trovato.")
    return event


def update_event_row(db: Session, event_id: int, *, expected_status: bool | None = None, **values):
    # Acquire the write lock on the event before changing any of its expenses.
    statement = update(models.ExtraEvent).where(models.ExtraEvent.id == event_id)
    if expected_status is not None:
        statement = statement.where(models.ExtraEvent.archived == expected_status)
    result = db.execute(statement.values(updated_at=datetime.now(timezone.utc), **values))
    if not result.rowcount:
        get_event(db, event_id)
        detail = "Riattiva l’evento per modificarlo." if expected_status is False else "Archivia l’evento per eliminarlo."
        raise HTTPException(409, detail)


def get_expense(db: Session, event_id: int, expense_id: int) -> models.ExtraEventExpense:
    expense = db.scalar(select(models.ExtraEventExpense).where(
        models.ExtraEventExpense.id == expense_id,
        models.ExtraEventExpense.event_id == event_id,
    ))
    if expense is None:
        raise HTTPException(404, "Spesa non trovata.")
    return expense


@router.get("/", response_model=list[schemas.ExtraEventSummary])
def list_events(db: Database):
    return db.scalars(select(models.ExtraEvent).order_by(
        models.ExtraEvent.updated_at.desc(), models.ExtraEvent.id.desc()
    )).all()


@router.post("/", response_model=schemas.ExtraEventSummary, status_code=201)
def create_event(data: schemas.ExtraEventInput, db: Database):
    event = models.ExtraEvent(**data.model_dump(), archived=False, updated_at=datetime.now(timezone.utc))
    db.add(event)
    db.flush()
    response = schemas.ExtraEventSummary.model_validate(event)
    db.commit()
    return response


@router.get("/{event_id}", response_model=schemas.ExtraEventDetail)
def read_event(event_id: int, db: Database):
    return get_event(db, event_id)


@router.put("/{event_id}", status_code=204)
def edit_event(event_id: int, data: schemas.ExtraEventInput, db: Database):
    update_event_row(db, event_id, expected_status=False, **data.model_dump())
    db.commit()
    return Response(status_code=204)


@router.put("/{event_id}/budget", status_code=204)
def edit_budget(event_id: int, data: schemas.ExtraEventBudget, db: Database):
    update_event_row(db, event_id, expected_status=False, budget_cents=data.budget_cents)
    db.commit()
    return Response(status_code=204)


@router.put("/{event_id}/status", status_code=204)
def change_status(event_id: int, data: schemas.ExtraEventStatus, db: Database):
    update_event_row(db, event_id, archived=data.archived)
    db.commit()
    return Response(status_code=204)


@router.delete("/{event_id}", status_code=204)
def delete_event(event_id: int, db: Database):
    update_event_row(db, event_id, expected_status=True)
    db.delete(get_event(db, event_id))
    db.commit()
    return Response(status_code=204)


@router.post("/{event_id}/expenses", status_code=204)
def add_expense(event_id: int, data: schemas.ExtraEventExpenseInput, db: Database):
    update_event_row(db, event_id, expected_status=False)
    db.add(models.ExtraEventExpense(event_id=event_id, **data.model_dump()))
    db.commit()
    return Response(status_code=204)


@router.put("/{event_id}/expenses/{expense_id}", status_code=204)
def edit_expense(event_id: int, expense_id: int, data: schemas.ExtraEventExpenseInput, db: Database):
    update_event_row(db, event_id, expected_status=False)
    expense = get_expense(db, event_id, expense_id)
    for key, value in data.model_dump().items():
        setattr(expense, key, value)
    db.commit()
    return Response(status_code=204)


@router.delete("/{event_id}/expenses/{expense_id}", status_code=204)
def delete_expense(event_id: int, expense_id: int, db: Database):
    update_event_row(db, event_id, expected_status=False)
    db.delete(get_expense(db, event_id, expense_id))
    db.commit()
    return Response(status_code=204)
