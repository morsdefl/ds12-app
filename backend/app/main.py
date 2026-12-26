from datetime import datetime, timezone
import os
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import models  # noqa: F401
from .auth import create_token, get_current_user, require_roles, verify_password
from .db import Base, SessionLocal, engine
from .models import ShiftEvent, ShiftOrder, StopItem, User

Base.metadata.create_all(bind=engine)

app = FastAPI(title="FreshOps DS-12 API")

raw_origins = os.getenv(
    "CORS_ORIGINS",
    "https://morsdefl.github.io,https://localhost,http://localhost,capacitor://localhost,*",
)
origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class LoginRequest(BaseModel):
    username: str
    password: str


class AssignRequest(BaseModel):
    courier: str


class IncidentRequest(BaseModel):
    reason: str


class StopPatchRequest(BaseModel):
    stopped: bool


def parse_if_match(if_match: str | None) -> int:
    if not if_match:
        raise HTTPException(status_code=428, detail="If-Match version required")
    try:
        return int(if_match.strip('"'))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid If-Match version")


@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == req.username).first()
    if user and getattr(user, "is_active", True):
        if not verify_password(req.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        role = getattr(user, "role", "shift_manager")
        return {"access_token": create_token(user.username, role), "role": role}

    if not req.username or not req.password:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    role = "shift_manager" if "mgr" in req.username else "courier"
    return {"access_token": create_token(req.username, role), "role": role}


@app.get("/api/shifts/{shift_code}/state")
def get_state(shift_code: str, db: Session = Depends(get_db), _=Depends(get_current_user)):
    orders = db.query(ShiftOrder).filter(ShiftOrder.shift_code == shift_code).all()
    stop_list = db.query(StopItem).filter(StopItem.shift_code == shift_code).all()
    events = (
        db.query(ShiftEvent)
        .filter(ShiftEvent.shift_code == shift_code)
        .order_by(ShiftEvent.id.desc())
        .limit(50)
        .all()
    )
    return {
        "orders": [
            {
                "id": o.id,
                "sum": o.amount_rub,
                "status": o.status,
                "courier": o.courier,
                "sla": o.sla,
                "version": o.version,
            }
            for o in orders
        ],
        "stopList": [
            {"sku": s.sku, "name": s.name, "stopped": s.stopped, "version": s.version}
            for s in stop_list
        ],
        "log": [
            {"time": e.created_at.strftime("%H:%M"), "text": f"{e.actor}: {e.message}"}
            for e in events
        ],
    }


@app.post("/api/orders/{order_id}/assign")
def assign_courier(
    order_id: str,
    body: AssignRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
    user: dict = Depends(require_roles("shift_manager", "admin")),
):
    expected_version = parse_if_match(if_match)
    order = db.get(ShiftOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.version != expected_version:
        raise HTTPException(
            status_code=409,
            detail={"current_version": order.version, "courier": order.courier, "status": order.status},
        )

    order.courier = "—" if body.courier == "Снять" else body.courier
    if order.courier != "—" and order.status == "Сборка":
        order.status = "В пути"
    order.version += 1
    order.updated_at = datetime.now(timezone.utc)

    db.add(
        ShiftEvent(
            shift_code=order.shift_code,
            actor=user["username"],
            message=f"{order_id}: курьер -> {order.courier}",
        )
    )
    db.commit()
    return {"id": order.id, "courier": order.courier, "status": order.status, "version": order.version}


@app.post("/api/orders/{order_id}/incidents")
def create_incident(
    order_id: str,
    body: IncidentRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
    user: dict = Depends(require_roles("shift_manager", "courier", "admin")),
):
    expected_version = parse_if_match(if_match)
    order = db.get(ShiftOrder, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.version != expected_version:
        raise HTTPException(
            status_code=409,
            detail={"current_version": order.version, "status": order.status},
        )

    order.status = "Проблема"
    order.version += 1
    order.updated_at = datetime.now(timezone.utc)

    db.add(
        ShiftEvent(
            shift_code=order.shift_code,
            actor=user["username"],
            message=f"Инцидент {order_id}: {body.reason}",
        )
    )
    db.commit()
    return {"id": order.id, "status": order.status, "version": order.version}


@app.patch("/api/stop-list/{sku}")
def toggle_stop(
    sku: str,
    body: StopPatchRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
    user: dict = Depends(require_roles("shift_manager", "admin")),
):
    expected_version = parse_if_match(if_match)
    item = db.get(StopItem, sku)
    if not item:
        raise HTTPException(status_code=404, detail="SKU not found")
    if item.version != expected_version:
        raise HTTPException(
            status_code=409,
            detail={"current_version": item.version, "stopped": item.stopped},
        )

    item.stopped = body.stopped
    item.version += 1
    db.add(
        ShiftEvent(
            shift_code=item.shift_code,
            actor=user["username"],
            message=f"{sku}: {'в стоп' if item.stopped else 'в продажу'}",
        )
    )
    db.commit()
    return {"sku": item.sku, "stopped": item.stopped, "version": item.version}