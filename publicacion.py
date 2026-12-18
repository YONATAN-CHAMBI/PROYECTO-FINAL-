import os
import io
import re
import secrets
import servidor

from flask import request, send_file, abort
from PIL import Image, ImageDraw, ImageFont

servidor.inicializar()

app = servidor.app

app.secret_key = (
    os.environ.get("SECRET_KEY")
    or secrets.token_hex(32)
)

lector_original = servidor.leer_documento_ocr

def lector_demostracion(archivo, tipo):

    datos = lector_original(archivo, tipo)

    nombre = " ".join(
        datos.get("nombre", "").upper().split()
    )

    if not (
        datos.get("documento") == "00000000"
        and datos.get("fecha") == "1990-05-10"
        and nombre == "CARLOS PEREZ LOPEZ"
    ):
        raise ValueError(
            "Utiliza exclusivamente el documento ficticio de demostracion."
        )

    return datos

servidor.leer_documento_ocr = lector_demostracion

@app.get("/documento-demo.png")
def documento_demo():

    imagen = Image.new("RGB", (1600, 850), "white")
    dibujo = ImageDraw.Draw(imagen)

    fuente = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        48
    )

    textos = [
        "DOCUMENTO FICTICIO - SIN VALIDEZ",
        "DNI: 00000000",
        "APELLIDOS: PEREZ LOPEZ",
        "NOMBRES: CARLOS",
        "FECHA DE NACIMIENTO: 10/05/1990"
    ]

    for i, texto in enumerate(textos):
        dibujo.text(
            (60, 60 + i * 130),
            texto,
            font=fuente,
            fill="black"
        )

    memoria = io.BytesIO()

    imagen.save(memoria, format="PNG")
    memoria.seek(0)

    return send_file(
        memoria,
        mimetype="image/png"
    )

@app.before_request
def proteger_demostracion():

    if request.method == "POST" and request.path == "/registro.html":

        correo = request.form.get("correo", "").strip().lower()

        if correo and not correo.endswith("@example.com"):
            abort(
                400,
                description="Utiliza un correo ficticio terminado en @example.com"
            )

@app.after_request
def aviso_demostracion(respuesta):

    if (
        "text/html" in respuesta.content_type
        and not respuesta.direct_passthrough
    ):

        html = respuesta.get_data(as_text=True)

        aviso = """
        <div style="background:#eaf5ec;color:#14532d;
        padding:12px;text-align:center;font:14px Arial">
        Demostracion academica. Utiliza solamente datos ficticios.
        Los registros pueden perderse al reiniciar el servidor.
        <a href="/documento-demo.png">
        Descargar documento de prueba
        </a>
        </div>
        """

        html = re.sub(
            r"(?i)<body\b[^>]*>",
            lambda coincidencia: coincidencia.group(0) + aviso,
            html,
            count=1
        )

        respuesta.set_data(html)

    return respuesta

application = app
