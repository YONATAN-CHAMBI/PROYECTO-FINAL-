import os

import servidor

from flask import request, abort

application = servidor.app

if not os.environ.get("PGHOST"):
    raise RuntimeError("Falta configurar PostgreSQL.")

application.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    DEBUG=False
)

servidor.inicializar()


@application.get("/salud-db")
def salud_db():

    servidor.uno("SELECT 1 AS estado")

    return {
        "sistema": "MundoPatitas",
        "base_datos": "PostgreSQL",
        "estado": "conectado"
    }


@application.before_request
def proteger_publicacion():

    if request.path.startswith("/identidad-dni"):
        abort(404)

    if os.getenv("MODO_PRODUCCION") != "1":

        if request.method == "POST":

            if request.path not in (
                "/acceso-personal.html",
                "/admin.html",
                "/logout"
            ):
                abort(503)
