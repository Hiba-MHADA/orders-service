import sqlite3

import psycopg2
from psycopg2.extras import Json

SQLITE_PATH = "orders.db"
PG_DSN = "host=localhost port=5432 dbname=ordersdb user=orders password=orders123"

# 1. Lire les commandes dans SQLite
sl = sqlite3.connect(SQLITE_PATH)
sl.row_factory = sqlite3.Row
rows = sl.execute("SELECT * FROM orders").fetchall()
print(f"{len(rows)} commande(s) trouvée(s) dans SQLite")

# 2. Créer la table dans PostgreSQL et insérer les données
pg = psycopg2.connect(PG_DSN)
with pg, pg.cursor() as cur:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id         TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL,
            customer   JSONB NOT NULL,
            items      JSONB NOT NULL,
            total      NUMERIC(12, 2) NOT NULL,
            status     TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_orders_user ON orders (user_id)")

    import json

    for r in rows:
        cur.execute(
            """
            INSERT INTO orders (id, user_id, customer, items, total, status, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            """,
            (
                r["id"],
                r["user_id"],
                Json(json.loads(r["customer"])),
                Json(json.loads(r["items"])),
                r["total"],
                r["status"],
                r["created_at"],
            ),
        )

    cur.execute("SELECT count(*) FROM orders")
    print(f"{cur.fetchone()[0]} commande(s) dans PostgreSQL après migration")

pg.close()
sl.close()