"""Agrega clientes.permite_credito y clientes.limite_credito. Idempotente."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402

from app import app  # noqa: E402
from config import db  # noqa: E402

SENTENCIAS = [
    "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS permite_credito BOOLEAN NOT NULL DEFAULT false",
    "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS limite_credito NUMERIC(12,2) NULL",
]


def main():
    with app.app_context():
        with db.engine.begin() as conn:
            for sql in SENTENCIAS:
                conn.execute(text(sql))
                print(f"OK: {sql}")
    print("Migración de crédito de clientes completada.")


if __name__ == "__main__":
    main()
