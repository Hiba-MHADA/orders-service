import atexit
import json
import logging
import os
import ssl
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import List, Optional

import httpx
import psycopg2
from confluent_kafka import Producer
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

import inventory_client
from auth import check_owner, current_user, require_admin

log = logging.getLogger("orders")

CATALOG_URL = os.getenv("CATALOG_URL", "http://localhost:8082")
SHIPPING_URL = os.getenv("SHIPPING_URL", "http://localhost:8086")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://localhost:8085")
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://orders:orders123@localhost:5432/ordersdb"
)
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders.events")

app = FastAPI(title="Orders Service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------- Format d'erreur commun : {"error": "...", "message": "..."} ----------
ERROR_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    500: "internal_error",
    502: "bad_gateway",
    503: "service_unavailable",
}


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": ERROR_CODES.get(exc.status_code, "error"),
            "message": str(exc.detail),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    first = exc.errors()[0]
    where = ".".join(str(p) for p in first["loc"] if p not in ("body", "query"))
    return JSONResponse(
        status_code=400,
        content={
            "error": "bad_request",
            "message": f"{where}: {first['msg']}" if where else first["msg"],
        },
    )


# ---------- Base de données (PostgreSQL) ----------
@contextmanager
def db():
    """Ouvre une connexion, fournit un curseur, commit / rollback automatique."""
    conn = psycopg2.connect(DATABASE_URL)
    try:
        with conn:  # commit / rollback
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                yield cur
    finally:
        conn.close()


def init_db(retries: int = 30, delay: float = 2.0) -> None:
    """Crée la table au démarrage. Réessaie si PostgreSQL n'est pas encore prêt
    (cas fréquent dans Docker Compose ou Kubernetes)."""
    for attempt in range(retries):
        try:
            with db() as c:
                c.execute(
                    """CREATE TABLE IF NOT EXISTS orders (
                        id         TEXT PRIMARY KEY,
                        user_id    TEXT NOT NULL,
                        customer   JSONB NOT NULL,
                        items      JSONB NOT NULL,
                        total      NUMERIC(12, 2) NOT NULL,
                        status     TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )"""
                )
                c.execute(
                    "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id)"
                )
            return
        except psycopg2.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(delay)


init_db()


def as_json(value):
    return json.loads(value) if isinstance(value, str) else value


def to_dict(row):
    customer = as_json(row["customer"])
    return {
        "id": row["id"],
        "userId": row["user_id"],
        "customer": customer,
        "shippingAddress": f'{customer.get("address", "")}, {customer.get("city", "")}'.strip(", "),
        "items": as_json(row["items"]),
        "total": float(row["total"]),
        "status": row["status"],
        "createdAt": row["created_at"],
    }


def get_row(order_id: str):
    with db() as c:
        c.execute("SELECT * FROM orders WHERE id = %s", (order_id,))
        row = c.fetchone()
    if not row:
        raise HTTPException(404, "Order not found")
    return row


def set_status_if(order_id: str, expected: str, new: str) -> bool:
    """Changement de statut atomique : n'applique que si le statut est celui attendu."""
    with db() as c:
        c.execute(
            "UPDATE orders SET status = %s WHERE id = %s AND status = %s",
            (new, order_id, expected),
        )
        return c.rowcount == 1


# ---------- Événements Kafka (alimentent le Read Model du dashboard) ----------
_producer = None


def get_producer() -> Producer:
    global _producer
    if _producer is None:
        _producer = Producer(
            {
                "bootstrap.servers": KAFKA_BOOTSTRAP,
                "client.id": "orders-service",
                "message.timeout.ms": 5000,
            }
        )
    return _producer


def _delivery_report(err, msg):
    if err is not None:
        log.warning("Kafka: livraison échouée pour %s : %s", msg.key(), err)


def publish_event(event_type: str, order: dict, previous_status: Optional[str] = None) -> None:
    """Publie un événement une fois le changement validé en base.
    Best effort : si Kafka est indisponible, la commande n'est pas affectée."""
    try:
        event = {
            "eventType": event_type,
            "orderId": order["id"],
            "userId": order["userId"],
            "status": order["status"],
            "previousStatus": previous_status,
            "total": order["total"],
            "items": order["items"],
            "occurredAt": datetime.now(timezone.utc).isoformat(),
        }
        producer = get_producer()
        producer.produce(
            KAFKA_TOPIC,
            key=order["id"],
            value=json.dumps(event),
            callback=_delivery_report,
        )
        producer.poll(0)
    except Exception as exc:
        log.warning("Kafka: événement %s non publié : %s", event_type, exc)


@atexit.register
def _flush_producer():
    if _producer is not None:
        _producer.flush(5)


# ---------- Modèles ----------
class Item(BaseModel):
    productId: int
    quantity: int = Field(gt=0)


class Customer(BaseModel):
    name: str = Field(min_length=1)
    address: str = Field(min_length=1)
    city: str = Field(min_length=1)


class OrderCreate(BaseModel):
    userId: str = Field(min_length=1)
    customer: Customer
    items: List[Item] = Field(min_length=1)


class StatusUpdate(BaseModel):
    status: str


# ---------- Règles métier ----------
TRANSITIONS = {
    "PENDING_PAYMENT": {"PAID", "CANCELLED"},
    "PAID": {"SHIPPED", "CANCELLED"},
    "SHIPPED": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}
STATUSES = set(TRANSITIONS)
CANCELLABLE = {"PENDING_PAYMENT", "PAID"}
SHIPMENT_CANCELLABLE = {"PREPARING", "CANCELLED"}


# ---------- Clients vers les autres services ----------
def fetch_product(product_id: int) -> dict:
    try:
        r = httpx.get(f"{CATALOG_URL}/products/{product_id}", timeout=5)
    except httpx.RequestError:
        raise HTTPException(503, "Catalog service unavailable")
    if r.status_code == 404:
        raise HTTPException(400, f"Product {product_id} does not exist")
    if r.status_code != 200:
        raise HTTPException(502, "Catalog service error")
    return r.json()


def extract_price(product: dict) -> float:
    """Accepte le prix v1 (nombre) comme le prix v2 ({"amount": ..., "currency": ...})."""
    price = product.get("price")
    if isinstance(price, dict):
        price = price.get("amount")
    try:
        value = float(price)
    except (TypeError, ValueError):
        raise HTTPException(502, "Catalog returned an invalid price")
    if value < 0:
        raise HTTPException(502, "Catalog returned an invalid price")
    return value


def inventory_call(action: str, items: list) -> bool:
    try:
        return inventory_client.call(action, items)
    except inventory_client.InventoryUnavailable:
        raise HTTPException(503, "Inventory service unavailable")
    except inventory_client.InventoryError:
        raise HTTPException(502, "Inventory service error")


def get_shipment_if_any(order_id: str, headers: dict) -> Optional[dict]:
    try:
        r = httpx.get(f"{SHIPPING_URL}/api/shipments/order/{order_id}", headers=headers, timeout=5)
    except httpx.RequestError:
        raise HTTPException(503, "Shipping service unavailable")
    if r.status_code == 404:
        return None
    if r.status_code != 200:
        raise HTTPException(502, "Shipping service error")
    return r.json()


def cancel_shipment_best_effort(shipment: dict, headers: dict) -> None:
    """Garde le suivi cohérent : si l'expédition est encore en préparation, on l'annule."""
    if not shipment or shipment.get("status") != "PREPARING":
        return
    try:
        httpx.patch(
            f"{SHIPPING_URL}/api/shipments/{shipment['id']}/status",
            json={"status": "CANCELLED"}, headers=headers,
            timeout=5,
        )
    except httpx.RequestError:
        pass


def payments_verify():
    if not PAYMENTS_URL.startswith('https'):
        return True
    try:
        ctx = ssl.create_default_context(cafile=os.getenv('MTLS_CA'))
        ctx.load_cert_chain(os.getenv('MTLS_CERT'), os.getenv('MTLS_KEY'))
    except (OSError, TypeError):
        raise HTTPException(503, 'Payments mTLS configuration error')
    return ctx


def refund_payment(order_id: str, headers: dict) -> None:
    """Compensation de la Saga : rembourse le paiement de la commande.
    L'endpoint de Payments est idempotent, on peut donc le rappeler sans risque."""
    try:
        r = httpx.post(f"{PAYMENTS_URL}/api/payments/order/{order_id}/refund", headers=headers, timeout=5, verify=payments_verify())
    except httpx.RequestError:
        raise HTTPException(503, "Payments service unavailable")
    if r.status_code != 200:
        raise HTTPException(502, "Payments service could not refund the order")


# ---------- Annulation (logique unique, utilisée par /cancel et par PATCH CANCELLED) ----------
def do_cancel(order_id: str, user: dict) -> dict:
    row = get_row(order_id)
    previous = row["status"]
    check_owner(user, row["user_id"])
    if previous not in CANCELLABLE:
        raise HTTPException(409, f"Order in status {previous} cannot be cancelled")

    # Une commande payée peut déjà avoir une expédition : on refuse si elle est partie.
    shipment = None
    if previous == "PAID":
        shipment = get_shipment_if_any(order_id, user["headers"])
        if shipment and shipment.get("status") not in SHIPMENT_CANCELLABLE:
            raise HTTPException(409, "Cannot cancel an order that has already been shipped")

    # On "réserve" l'annulation de façon atomique : deux annulations simultanées
    # ne peuvent pas libérer le stock deux fois.
    if not set_status_if(order_id, previous, "CANCELLED"):
        raise HTTPException(409, "Order status changed, please retry")

    # Saga : une commande déjà payée doit être remboursée avant de libérer le stock.
    if previous == "PAID":
        try:
            refund_payment(order_id, user["headers"])
        except HTTPException:
            set_status_if(order_id, "CANCELLED", previous)
            raise

    items = [
        {"productId": i["productId"], "quantity": i["quantity"]}
        for i in as_json(row["items"])
    ]
    try:
        released = inventory_call("release", items)
    except HTTPException:
        set_status_if(order_id, "CANCELLED", previous)
        raise
    if not released:
        set_status_if(order_id, "CANCELLED", previous)
        raise HTTPException(502, "Could not release stock, order not cancelled")

    cancel_shipment_best_effort(shipment, user["headers"])
    order = to_dict(get_row(order_id))
    publish_event("ORDER_CANCELLED", order, previous_status=previous)
    return order


# ---------- Endpoints ----------
@app.get("/health")
def health():
    return {"status": "UP", "service": "orders"}


@app.get("/api/orders")
def list_orders(userId: str = Query(..., min_length=1), user: dict = Depends(current_user)):
    check_owner(user, userId)
    with db() as c:
        c.execute(
            "SELECT * FROM orders WHERE user_id = %s ORDER BY created_at DESC",
            (userId,),
        )
        rows = c.fetchall()
    return [to_dict(r) for r in rows]


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, user: dict = Depends(current_user)):
    row = get_row(order_id)
    check_owner(user, row["user_id"])
    return to_dict(row)


@app.post("/api/orders", status_code=201)
def create_order(body: OrderCreate, user: dict = Depends(current_user)):
    check_owner(user, body.userId)
    # 0. Regrouper les lignes qui portent sur le même produit
    #    (sinon Inventory vérifie chaque ligne séparément et peut sur-réserver)
    merged = {}
    for it in body.items:
        merged[it.productId] = merged.get(it.productId, 0) + it.quantity

    # 1. Les prix et noms viennent de Catalog, jamais du frontend
    items, total = [], 0.0
    for product_id, quantity in merged.items():
        product = fetch_product(product_id)
        price = extract_price(product)
        total += price * quantity
        items.append({
            "productId": product_id,
            "name": product.get("name", ""),
            "quantity": quantity,
            "price": price,
        })

    # 2. Réservation atomique du stock
    stock_items = [{"productId": i["productId"], "quantity": i["quantity"]} for i in items]
    if not inventory_call("reserve", stock_items):
        raise HTTPException(409, "Insufficient stock")

    # 3. Enregistrement (compensation : on libère le stock si l'insertion échoue)
    order_id = f"order-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    try:
        with db() as c:
            c.execute(
                """INSERT INTO orders
                   (id, user_id, customer, items, total, status, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (order_id, body.userId, Json(body.customer.model_dump()),
                 Json(items), round(total, 2), "PENDING_PAYMENT", now),
            )
    except Exception:
        try:
            inventory_call("release", stock_items)
        except HTTPException:
            pass
        raise HTTPException(500, "Could not save order")

    order = to_dict(get_row(order_id))
    publish_event("ORDER_CREATED", order)
    return order


@app.patch("/api/orders/{order_id}/status")
def update_status(order_id: str, body: StatusUpdate, user: dict = Depends(require_admin)):
    new = body.status.strip().upper()
    if new not in STATUSES:
        raise HTTPException(400, f"Unknown status {body.status}")

    # Passer à CANCELLED par PATCH doit aussi libérer le stock : même logique que /cancel
    if new == "CANCELLED":
        return do_cancel(order_id, user)

    row = get_row(order_id)
    previous = row["status"]
    if new not in TRANSITIONS.get(previous, set()):
        raise HTTPException(409, f"Transition {previous} -> {new} not allowed")
    if not set_status_if(order_id, previous, new):
        raise HTTPException(409, "Order status changed, please retry")

    order = to_dict(get_row(order_id))
    publish_event("ORDER_STATUS_CHANGED", order, previous_status=previous)
    return order


@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: dict = Depends(current_user)):
    return do_cancel(order_id, user)