import os
import secrets
import servidor

servidor.inicializar()

servidor.app.secret_key = (
    os.environ.get("SECRET_KEY")
    or secrets.token_hex(32)
)

def application(environ, start_response):

    if environ.get("REQUEST_METHOD") not in ("GET", "HEAD"):
        contenido = (
            "MundoPatitas - Demostracion academica. "
            "Las operaciones con datos reales no estan habilitadas."
        ).encode("utf-8")

        start_response(
            "403 Forbidden",
            [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", str(len(contenido)))
            ]
        )

        return [contenido]

    return servidor.app(environ, start_response)
