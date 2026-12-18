import os
import io
import re
import sqlite3
import secrets

from pathlib import Path

import psycopg
from psycopg import ClientCursor
from psycopg.rows import dict_row


TABLAS = (
    "usuarios, mascotas, productos, servicios, "
    "citas, historial, ventas, detalle_ventas, "
    "mensajes, notificaciones, archivos"
)


class Resultado:

    def __init__(self, cursor, lastrowid=None):
        self.cursor = cursor
        self.lastrowid = lastrowid
        self.rowcount = cursor.rowcount

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()


class ConexionPG:

    def __init__(self):
        self.conexion = psycopg.connect(
            host=os.environ["PGHOST"],
            port=os.environ.get("PGPORT", "5432"),
            dbname=os.environ["PGDATABASE"],
            user=os.environ["PGUSER"],
            password=os.environ["PGPASSWORD"],
            sslmode=os.environ.get("PGSSLMODE", "require"),
            connect_timeout=15,
            autocommit=True,
            row_factory=dict_row,
            cursor_factory=ClientCursor
        )

        self.conexion.execute(
            "SET search_path TO mundopatitas, pg_catalog"
        )

        self.contextos = []

    def execute(self, sql, parametros=()):
        sql = sql.strip()

        try:

            if sql.upper() == "BEGIN IMMEDIATE":

                self.conexion.execute("BEGIN")

                return Resultado(
                    self.conexion.execute(
                        "LOCK TABLE " + TABLAS +
                        " IN SHARE ROW EXCLUSIVE MODE"
                    )
                )

            sql = sql.replace(
                "datetime(fecha,'localtime')",
                "fecha"
            )

            sql = re.sub(
                r"\bLIKE\b", "ILIKE", sql,
                flags=re.I
            )

            sql = sql.replace("?", "%s")

            insercion = sql.upper().startswith(
                "INSERT INTO"
            )

            if insercion and "RETURNING" not in sql.upper():
                sql = sql.rstrip(";") + " RETURNING id"

            cursor = self.conexion.execute(
                sql, parametros or None
            )

            if insercion:
                fila = cursor.fetchone()
                return Resultado(
                    cursor,
                    fila["id"] if fila else None
                )

            return Resultado(cursor)

        except psycopg.IntegrityError:
            raise sqlite3.IntegrityError(
                "Operacion no permitida por la base de datos."
            ) from None

        except psycopg.Error:
            raise sqlite3.Error(
                "No se pudo ejecutar la operacion."
            ) from None

    def commit(self):
        self.conexion.execute("COMMIT")

    def rollback(self):
        self.conexion.execute("ROLLBACK")

    def close(self):
        self.conexion.close()

    def __enter__(self):
        contexto = self.conexion.transaction()
        contexto.__enter__()
        self.contextos.append(contexto)
        return self

    def __exit__(self, tipo, valor, traza):
        return self.contextos.pop().__exit__(
            tipo, valor, traza
        )


def inicializar_postgres():

    db = ConexionPG()

    try:
        archivo = Path(__file__).with_name(
            "base_postgres.sql"
        )

        with db.conexion.transaction():

            db.conexion.execute(
                "SELECT pg_advisory_xact_lock(826104)"
            )

            db.conexion.execute(
                archivo.read_text(encoding="utf-8-sig"),
                prepare=False
            )

        print("[CORRECTO] PostgreSQL inicializado.")

    finally:
        db.close()


def guardar_foto(datos, ejecutar, usuario):

    from PIL import Image, ImageOps

    if not usuario:
        raise ValueError("Debes iniciar sesion.")

    try:
        with Image.open(io.BytesIO(datos)) as original:

            if original.width * original.height > 16000000:
                raise ValueError("Imagen demasiado grande.")

            imagen = ImageOps.exif_transpose(original)
            imagen.thumbnail((1200, 1200))
            imagen = imagen.convert("RGB")

            memoria = io.BytesIO()

            imagen.save(
                memoria,
                format="JPEG",
                quality=83,
                optimize=True
            )

    except Exception:
        raise ValueError("Imagen no valida.")

    codigo = secrets.token_hex(16)

    ejecutar(
        """INSERT INTO archivos
           (id, contenido, propietario, publica)
           VALUES (?, ?, ?, ?)""",
        (
            codigo,
            memoria.getvalue(),
            usuario["id"],
            usuario["rol"] == "administrador"
        )
    )

    return "fotos/" + codigo
