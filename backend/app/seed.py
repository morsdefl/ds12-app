from .db import Base, SessionLocal, engine
from .models import ShiftEvent, ShiftOrder, StopItem


def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if not db.get(ShiftOrder, "ORD-101"):
            db.add_all([
                ShiftOrder(id="ORD-101", shift_code="ds12", amount_rub=2450, status="Сборка", courier="—", sla="18 мин", version=1),
                ShiftOrder(id="ORD-102", shift_code="ds12", amount_rub=4120, status="Опоздание", courier="Курьер #3", sla="-6 мин", version=1),
                ShiftOrder(id="ORD-103", shift_code="ds12", amount_rub=1890, status="В пути", courier="Курьер #1", sla="11 мин", version=1),
            ])
        if not db.get(StopItem, "SKU-MILK-1L"):
            db.add_all([
                StopItem(sku="SKU-MILK-1L", shift_code="ds12", name="Молоко фермерское 1 л", stopped=False, version=1),
                StopItem(sku="SKU-BREAD-04", shift_code="ds12", name="Хлеб на закваске", stopped=True, version=1),
            ])
        if db.query(ShiftEvent).filter(ShiftEvent.shift_code == "ds12").count() == 0:
            db.add(ShiftEvent(shift_code="ds12", actor="system", message="Смена ДС-12 инициализирована"))
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    seed()
