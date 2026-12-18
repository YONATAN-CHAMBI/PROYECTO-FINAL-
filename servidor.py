import os
import sqlite3
import secrets
import re
import sys
import hmac

from pathlib import Path
from datetime import date, time
from decimal import Decimal, InvalidOperation
from getpass import getpass
from functools import wraps

from flask import (
    Flask, request, session, redirect, g, flash,
    render_template_string, abort
)

from markupsafe import Markup
from werkzeug.security import generate_password_hash, check_password_hash


RAIZ = Path(__file__).resolve().parent
BASE = RAIZ / "veterinaria.db"

app = Flask(
    __name__,
    static_folder=str(RAIZ / "assets"),
    static_url_path="/assets"
)

app.config.update(
    SECRET_KEY=secrets.token_hex(32),
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax"
)


def conectar():
    if os.getenv("PGHOST"):
        from postgres_db import ConexionPG
        return ConexionPG()

    conexion = sqlite3.connect(BASE, timeout=10)
    conexion.row_factory = sqlite3.Row
    conexion.execute("PRAGMA foreign_keys = ON")
    return conexion


def inicializar():
    if os.getenv("PGHOST"):
        from postgres_db import inicializar_postgres
        inicializar_postgres()
        return

    conexion = conectar()

    try:
        with conexion:
            conexion.executescript(
                (RAIZ / "base_datos.sql").read_text(encoding="utf-8")
            )
    finally:
        conexion.close()


def db():
    if "db" not in g:
        g.db = conectar()
    return g.db


@app.teardown_appcontext
def cerrar_db(error=None):
    conexion = g.pop("db", None)

    if conexion is not None:
        conexion.close()


def consultar(sql, parametros=()):
    return db().execute(sql, parametros).fetchall()


def uno(sql, parametros=()):
    return db().execute(sql, parametros).fetchone()


def ejecutar(sql, parametros=()):
    with db():
        return db().execute(sql, parametros).lastrowid


def campo(nombre, maximo=200):
    valor = request.form.get(nombre, "").strip()

    if len(valor) > maximo:
        raise ValueError("El dato ingresado es demasiado largo.")

    return valor


def entero(nombre, minimo=1, maximo=1000000):
    try:
        valor = int(request.form.get(nombre, ""))
    except ValueError:
        raise ValueError("Ingresa una cantidad valida.")

    if not minimo <= valor <= maximo:
        raise ValueError("Cantidad fuera del limite permitido.")

    return valor


def precio():
    try:
        valor = Decimal(campo("precio", 20)) * 100

        if not valor.is_finite():
            raise ValueError()

        if valor != valor.to_integral_value() or not 0 <= valor <= 100000000:
            raise ValueError()

        return int(valor)

    except (InvalidOperation, ValueError):
        raise ValueError("Ingresa un precio valido en soles.")


def dinero(centimos):
    return f"S/ {centimos / 100:.2f}"


def csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(32)

    return Markup(
        f'<input type="hidden" name="csrf" value="{session["csrf"]}">'
    )


@app.before_request
def preparar_solicitud():

    if request.endpoint == "static":
        return

    codigo = session.get("usuario")

    g.usuario = uno(
        "SELECT id, nombre, correo, rol FROM usuarios WHERE id = ?",
        (codigo,)
    ) if codigo else None

    if request.method == "POST":

        token = session.get("csrf", "")

        if not token or not hmac.compare_digest(
            token, request.form.get("csrf", "")
        ):
            abort(403)


@app.after_request
def cabeceras(respuesta):
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    return respuesta


def acceso(roles=None):

    def decorador(funcion):

        @wraps(funcion)
        def protegida(*args, **kwargs):

            if not g.usuario:
                return redirect("/login.html")

            if roles and g.usuario["rol"] not in roles:
                abort(403)

            return funcion(*args, **kwargs)

        return protegida

    return decorador


def foto():

    archivo = request.files.get("foto")

    if not archivo or not archivo.filename:
        return ""

    datos = archivo.read(4 * 1024 * 1024 + 1)

    if len(datos) > 4 * 1024 * 1024:
        raise ValueError("La fotografia debe pesar menos de 4 MB.")

    if datos.startswith(b"\xff\xd8\xff"):
        extension = ".jpg"

    elif datos.startswith(b"\x89PNG\r\n\x1a\n"):
        extension = ".png"

    elif datos[:4] == b"RIFF" and datos[8:12] == b"WEBP":
        extension = ".webp"

    else:
        raise ValueError("Solo se permiten imagenes JPG, PNG o WEBP.")

    if os.getenv("PGHOST"):
        from postgres_db import guardar_foto
        return guardar_foto(datos, ejecutar, g.usuario)

    nombre = "foto_" + secrets.token_hex(16) + extension

    (RAIZ / "assets" / "img" / nombre).write_bytes(datos)

    return "assets/img/" + nombre


@app.get("/fotos/<codigo>")
def fotografia_guardada(codigo):
    from flask import Response

    if not os.getenv("PGHOST"):
        abort(404)

    if not re.fullmatch(r"[a-f0-9]{32}", codigo):
        abort(404)

    usuario = g.usuario
    uid = usuario["id"] if usuario else 0
    personal = bool(
        usuario and usuario["rol"] in (
            "administrador", "veterinario"
        )
    )

    archivo = uno(
        """SELECT contenido FROM archivos
           WHERE id=? AND (
               publica OR propietario=? OR ?
           )""",
        (codigo, uid, personal)
    )

    if not archivo:
        abort(404)

    return Response(
        bytes(archivo["contenido"]),
        mimetype="image/jpeg",
        headers={"Cache-Control": "private, no-store"}
    )


NAVEGACION = """
<div class="acciones">
    {% if g.usuario %}
        <a href="/cuenta.html" class="cuenta">Mi cuenta</a>
    {% else %}
        <a href="/login.html" class="cuenta">Ingresar</a>
    {% endif %}
    <a href="/carrito.html" class="carrito" aria-label="Carrito">
        <i class="fa-solid fa-cart-shopping"></i>
    </a>
</div>
"""

AVISOS = """
{% for mensaje in get_flashed_messages() %}
    <div class="acceso-exito">{{ mensaje }}</div>
{% endfor %}
"""


def pagina(titulo, contenido=None, archivo="nosotros.html", **datos):

    plantilla = (RAIZ / archivo).read_text(encoding="utf-8")

    plantilla = re.sub(
        r"<script\b[^>]*>.*?</script>",
        "",
        plantilla,
        flags=re.S | re.I
    )

    plantilla = re.sub(
        r'<div class="acciones">.*?</div>',
        "",
        plantilla,
        flags=re.S
    )

    plantilla = plantilla.replace(
        "</nav>",
        "</nav>" + NAVEGACION,
        1
    )

    plantilla = re.sub(
        r"<title>.*?</title>",
        lambda m: f"<title>{titulo} | MundoPatitas</title>",
        plantilla,
        count=1,
        flags=re.S
    )

    if contenido is not None:

        nuevo = (
            '<main class="contenedor seccion">'
            + AVISOS + contenido + "</main>"
        )

        plantilla = re.sub(
            r"<main\b[^>]*>.*?</main>",
            lambda m: nuevo,
            plantilla,
            count=1,
            flags=re.S
        )

    return render_template_string(
        plantilla,
        csrf=csrf,
        dinero=dinero,
        **datos
    )


@app.route("/")
def inicio():
    return redirect("/index.html")


@app.route("/index.html")
def portada():

    plantilla = (RAIZ / "index.html").read_text(encoding="utf-8")

    principal = re.search(
        r"<main\b[^>]*>(.*?)</main>",
        plantilla,
        re.S
    )

    contenido = principal.group(1) if principal else ""

    seccion = """
    <section class="contenedor seccion">
        <h2>Productos destacados</h2>
        <div class="productos-grid">
            {% for p in productos %}
                <article class="producto">
                    {% if p.foto %}
                        <img src="/{{ p.foto }}" alt="{{ p.nombre }}">
                    {% endif %}
                    <div class="producto-info">
                        <h3>{{ p.nombre }}</h3>
                        <strong>{{ dinero(p.precio) }}</strong>
                        <a href="/tienda.html" class="btn">Ver tienda</a>
                    </div>
                </article>
            {% else %}
                <p>Consulta nuestro catalogo cuando este disponible.</p>
            {% endfor %}
        </div>
    </section>
    """

    contenido = re.sub(
        r"<section\b[^>]*>.*?</section>",
        lambda m: seccion if "Productos destacados" in m.group() else m.group(),
        contenido,
        flags=re.S
    )


    servicios_html = '<section class="seccion mp-inicio-servicios">\n\n    <h2>Nuestros servicios veterinarios</h2>\n\n    <div class="mp-servicios-grid">\n\n        {% for s in servicios_inicio %}\n\n            <article class="mp-servicio">\n\n                <div class="mp-servicio-icono">\n\n                    <i class="fa-solid fa-stethoscope"></i>\n\n                </div>\n\n                <h3>{{ s.nombre }}</h3>\n\n                <strong>{{ dinero(s.precio) }}</strong>\n\n                <a href="/citas.html?servicio={{ s.id }}"\n                   class="btn">\n\n                    Solicitar cita\n\n                </a>\n\n            </article>\n\n        {% else %}\n\n            <p>Pronto tendremos nuevos servicios disponibles.</p>\n\n        {% endfor %}\n\n    </div>\n\n    <a href="/servicios.html" class="btn-secundario">\n\n        Ver todos los servicios\n\n    </a>\n\n</section>'

    def actualizar_servicios(seccion):

        texto = seccion.group(0)

        titulo = re.search(
            r'<h2[^>]*>(.*?)</h2>',
            texto,
            re.I | re.S
        )

        if titulo:
            nombre = re.sub(
                r'<[^>]+>', '', titulo.group(1)
            ).lower()

            if 'servicios' in nombre:
                return servicios_html

        return texto

    contenido = re.sub(
        r'<section[^>]*>.*?</section>',
        actualizar_servicios,
        contenido,
        flags=re.I | re.S
    )

    if 'mp-inicio-servicios' not in contenido:
        contenido += servicios_html

    return pagina(
        "Inicio", contenido, servicios_inicio=consultar("SELECT * FROM servicios ORDER BY nombre LIMIT 3"),
        productos=consultar(
            "SELECT * FROM productos WHERE activo=1 AND stock>0 LIMIT 4"
        )
    )


@app.route("/nosotros.html")
@app.route("/servicios.html")
@app.route("/consejos.html")
@app.route("/galeria.html")
def informativas():

    if request.path == "/servicios.html":
        return servicios_publicos()

    nombre = request.path[1:]

    return pagina(
        nombre.replace(".html", "").capitalize(),
        archivo=nombre
    )


@app.route("/registro.html", methods=["GET", "POST"])
def registro():

    datos_ocr = obtener_registro_ocr()

    if (
        request.method == "POST"
        and request.form.get("accion") == "leer_documento"
    ):

        try:

            limpiar_registro_ocr()
            datos_ocr = {}

            if request.form.get("autoriza_ocr") != "si":
                raise ValueError("Autoriza la lectura primero.")

            tipo = request.form.get("tipo_documento")

            if tipo not in ("DNI", "CE"):
                raise ValueError("Selecciona el documento.")

            datos_ocr = leer_documento_ocr(
                request.files.get("documento_foto"),
                tipo
            )

            if not (
                datos_ocr.get("documento")
                and datos_ocr.get("nombre_completo")
                and datos_ocr.get("fecha")
            ):
                limpiar_registro_ocr()
                datos_ocr = {}

                raise ValueError(
                    "Lectura incompleta. Intenta con una fotografia mas clara."
                )

            datos_ocr["completo"] = True
            guardar_registro_ocr(datos_ocr)


            flash("Lectura completada. Revisa y confirma los datos.")

        except ValueError as error:
            flash(str(error))

    elif request.method == "POST":

        try:

            if not obtener_registro_ocr():
                raise ValueError(
                    "Primero debes leer tu documento."
                )

            nombre = datos_ocr.get("nombre", "")
            correo = campo("correo", 150).lower()
            clave = request.form.get("clave", "")

            if not nombre or not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+", correo
            ):
                raise ValueError("Completa correctamente tus datos.")

            if not 8 <= len(clave) <= 128:
                raise ValueError("Usa una contrasena de al menos 8 caracteres.")



            from datetime import date

            tipo = datos_ocr.get("tipo", "")
            numero = datos_ocr.get("documento", "").strip().upper()

            fecha_texto = datos_ocr.get("fecha", "")

            if tipo == "DNI":

                if not re.fullmatch(r"[0-9]{8}", numero):
                    raise ValueError("El DNI debe tener 8 digitos.")

            elif tipo == "CE":

                if not re.fullmatch(r"[A-Z0-9]{6,20}", numero):
                    raise ValueError("Revisa el numero de documento.")

            else:
                raise ValueError("Selecciona el tipo de documento.")

            try:
                nacimiento = date.fromisoformat(fecha_texto)
            except ValueError:
                raise ValueError("Ingresa una fecha de nacimiento valida.")

            hoy = date.today()

            edad = (
                hoy.year - nacimiento.year -
                (
                    (hoy.month, hoy.day) <
                    (nacimiento.month, nacimiento.day)
                )
            )

            if not 0 <= edad <= 120:
                raise ValueError("Revisa la fecha de nacimiento.")

            consumir_registro_ocr()
            ejecutar(
                "INSERT INTO usuarios(nombre,correo,clave) VALUES(?,?,?)",
                (nombre, correo, generate_password_hash(clave))
            )

            flash("Cuenta registrada correctamente.")

            return redirect("/login.html")

        except sqlite3.IntegrityError:
            flash("El correo ya esta registrado.")

        except ValueError as error:
            flash(str(error))

    return pagina("Registro", """
<div class="mp-renovada mp-pagina-registro"><div class="mp-doble"><div class="mp-form-lado">
        <form class="acceso-formulario formulario-estatico" method="post" enctype="multipart/form-data">
            {{ csrf() }}
            <h1>Crear cuenta</h1>

<label>Tipo de documento</label>

<select name="tipo_documento" required>

    <option value="DNI"
        {% if datos_ocr.get('tipo', 'DNI') == 'DNI' %}
            selected
        {% endif %}>
        DNI peruano
    </option>

    <option value="CE"
        {% if datos_ocr.get('tipo') == 'CE' %}
            selected
        {% endif %}>
        Carne de extranjeria
    </option>

</select>

<div class="mp-ocr-documento">

    <label>Fotografia del documento</label>

    <input type="file"
           name="documento_foto" accept="image/*" capture="environment">

    <label>
        <input type="checkbox"
               name="autoriza_ocr"
               value="si">
        Autorizo la lectura de mi documento
        para completar el formulario.
    </label>

    <button name="accion"
            value="leer_documento"
            class="btn-secundario"
            formnovalidate style="color:#ffffff!important;font-weight:700!important;">&#128247; Leer documento</button>

    <small>
        Confirma siempre los datos reconocidos.
        La lectura OCR no verifica la autenticidad.
    </small>

</div>

<label>Numero de documento</label>

<input name="numero_documento" autocomplete="off"
       value="{{ datos_ocr.get('documento', '') }}"
       maxlength="20"
       required readonly>

<label>Fecha de nacimiento</label>

<input type="date"
       name="fecha_nacimiento"
       value="{{ datos_ocr.get('fecha', '') }}"
       required readonly>

{% if datos_ocr.get('edad') is not none %}

    <p class="mp-ocr-edad">
        Edad calculada: {{ datos_ocr.edad }} anios
    </p>

{% endif %}



            <label>Nombre completo</label>
            <input name="nombre" maxlength="100" required value="{{ datos_ocr.get('nombre', '') }}" readonly>

            <label>Correo electronico</label>
            <input name="correo" type="email" maxlength="150" required>

            <label>Contrasena</label>
            <input name="clave" type="password"
                   minlength="8" maxlength="128" required>

            
    {% if datos_ocr.get('completo') %}

        <p style="color:#078438;font-weight:600;">
            Datos del documento leidos correctamente.
        </p>

        <button class="btn">Registrarme</button>

    {% else %}

        <p style="color:#996b12;font-size:13px;">
            Primero debes completar la lectura del documento.
        </p>

        <button class="btn" disabled>
            Registrarme
        </button>

    {% endif %}
    

            <a href="/login.html">Ya tengo una cuenta</a>
        </form>
    </div><aside class="mp-acceso-visual"><div class="mp-acceso-foto"></div><div class="mp-acceso-texto"><i class="fa-solid fa-paw"></i><h2>Tu mascota, en buenas manos</h2><p>Gestiona tus mascotas, reserva citas y consulta tus pedidos desde tu cuenta.</p></div></aside></div></div>
""", datos_ocr=obtener_registro_ocr())


@app.route("/login.html", methods=["GET", "POST"])
@app.route("/acceso-personal.html", methods=["GET", "POST"])
def login():

    personal = request.path == "/acceso-personal.html"

    roles = (
        ("administrador", "veterinario")
        if personal else ("cliente",)
    )

    destinos = {
        "carrito": "/carrito.html",
        "citas": "/citas.html"
    }

    continuar = request.args.get("continuar")

    if not personal and continuar in destinos:
        session["destino_cliente"] = destinos[continuar]

    destino = session.get("destino_cliente", "/cuenta.html")

    if destino not in destinos.values():
        destino = "/cuenta.html"

    if g.usuario:

        if g.usuario["rol"] in ("administrador", "veterinario"):
            return redirect("/admin.html")

        session.pop("destino_cliente", None)
        return redirect(destino)

    if request.method == "POST":

        correo = request.form.get("correo", "").strip().lower()
        clave = request.form.get("clave", "")

        usuario = uno(
            "SELECT * FROM usuarios WHERE correo=?",
            (correo,)
        )

        if (
            usuario
            and usuario["rol"] in roles
            and len(clave) <= 128
            and check_password_hash(usuario["clave"], clave)
        ):

            carrito = session.get("carrito", {})
            session.clear()
            session["usuario"] = usuario["id"]

            if personal:
                return redirect("/admin.html")

            session["carrito"] = carrito
            return redirect(destino)

        flash("Credenciales incorrectas o acceso no autorizado.")

    return pagina("Iniciar sesion", """
        <div class="mp-acceso">

            <div class="mp-tipos-acceso">

                <a href="/login.html" class="mp-cliente">
                    <i class="fa-solid fa-paw"></i>
                    <h3>Acceso de clientes</h3>
                    <p>Mascotas, citas y compras</p>
                </a>

                <a href="/acceso-personal.html" class="mp-personal">
                    <i class="fa-solid fa-user-shield"></i>
                    <h3>Acceso administrativo</h3>
                    <p>Administradores y veterinarios</p>
                </a>

            </div>

            <form method="post"
                  class="acceso-formulario formulario-estatico mp-formulario">

                {{ csrf() }}

                {% if personal %}

                    <h1>Acceso administrativo</h1>
                    <p>Solo personal autorizado.</p>

                {% else %}

                    <h1>Bienvenido a MundoPatitas</h1>

                    {% if destino == '/carrito.html' %}
                        <p>Ingresa para continuar con tu pedido.</p>
                    {% elif destino == '/citas.html' %}
                        <p>Ingresa para solicitar una cita.</p>
                    {% else %}
                        <p>Ingresa a tu cuenta de cliente.</p>
                    {% endif %}

                {% endif %}

                <label for="correo">Correo electr&oacute;nico</label>

                <input id="correo"
                       name="correo"
                       type="email"
                       autocomplete="username"
                       maxlength="150"
                       required>

                <label for="clave">Contrase&ntilde;a</label>

                <input id="clave"
                       name="clave"
                       type="password"
                       autocomplete="current-password"
                       maxlength="128"
                       required>

                {% if personal %}

                    <button class="btn mp-btn-personal">
                        Ingresar al sistema
                    </button>

                {% else %}

                    <button class="btn">
                        Ingresar como cliente
                    </button>

                    <a href="/registro.html">Crear cuenta</a>

                {% endif %}

            </form>

        </div>
    """, personal=personal, destino=destino)


@app.before_request
def acceso_portal_personal():

    if (
        request.path == "/admin.html"
        and request.method in ("GET", "HEAD")
        and not g.get("usuario")
    ):
        return redirect("/acceso-personal.html")





@app.post("/logout")
def logout():
    session.clear()
    return redirect("/index.html")


@app.route("/cuenta.html", methods=["GET", "POST"])
@acceso()
def cuenta():

    uid = g.usuario["id"]

    vista = request.args.get("vista", "inicio")

    if vista not in (
        "inicio", "mascotas", "citas",
        "pedidos", "historial", "perfil"
    ):
        vista = "inicio"

    if request.method == "POST":

        try:

            if request.form.get("accion") == "cancelar_pedido":

                if g.usuario["rol"] != "cliente":
                    abort(403)

                pedido_id = entero("id")

                try:

                    db().execute("BEGIN IMMEDIATE")

                    pedido = uno(
                        """SELECT * FROM ventas
                           WHERE id=? AND cliente=?""",
                        (pedido_id, uid)
                    )

                    if not pedido:
                        raise ValueError("Pedido no encontrado.")

                    if pedido["estado"] != "Pendiente":
                        raise ValueError(
                            "Solo puedes cancelar pedidos pendientes."
                        )

                    detalles = consultar(
                        """SELECT * FROM detalle_ventas
                           WHERE venta=?""",
                        (pedido_id,)
                    )

                    for detalle in detalles:

                        db().execute(
                            """UPDATE productos
                               SET stock=stock+?
                               WHERE id=?""",
                            (
                                detalle["cantidad"],
                                detalle["producto"]
                            )
                        )

                    db().execute(
                        """UPDATE ventas
                           SET estado='Cancelada'
                           WHERE id=? AND cliente=?""",
                        (pedido_id, uid)
                    )

                    db().commit()

                except ValueError:

                    db().rollback()
                    raise

                except sqlite3.Error:

                    db().rollback()

                    raise ValueError(
                        "No fue posible cancelar el pedido."
                    )

                flash("Pedido cancelado correctamente.")

                return redirect("/cuenta.html?vista=pedidos")


            if request.form.get("accion") == "editar_mascota":

                mascota_id = entero("id")

                mascota = uno(
                    "SELECT * FROM mascotas WHERE id=? AND cliente=?",
                    (mascota_id, uid)
                )

                if not mascota:
                    abort(403)

                nombre = campo("nombre", 100)
                especie = campo("especie", 30)
                raza = campo("raza", 100)

                if not nombre or especie not in ("Perro", "Gato", "Otro"):
                    raise ValueError("Completa los datos de tu mascota.")

                imagen = mascota["foto"]
                subida = request.files.get("foto")

                if subida and subida.filename:
                    imagen = foto()

                ejecutar(
                    """UPDATE mascotas
                       SET nombre=?,especie=?,raza=?,foto=?
                       WHERE id=? AND cliente=?""",
                    (nombre, especie, raza, imagen, mascota_id, uid)
                )

                flash("Mascota actualizada correctamente.")

                return redirect("/cuenta.html?vista=mascotas")


            if request.form.get("accion") == "cancelar_cita":

                resultado = db().execute(
                    """UPDATE citas SET estado='Cancelada'
                       WHERE id=?
                       AND estado IN ('Pendiente','Confirmada')
                       AND mascota IN (
                           SELECT id FROM mascotas WHERE cliente=?
                       )""",
                    (entero("id"), uid)
                )

                db().commit()

                if resultado.rowcount == 1:
                    flash("Cita cancelada correctamente.")
                else:
                    flash("No se pudo cancelar esta cita.")

                return redirect("/cuenta.html?vista=citas")


            if request.form.get("accion") == "perfil":

                nombre = campo("nombre", 100)

                if not nombre:
                    raise ValueError("Ingresa tu nombre completo.")

                ejecutar(
                    "UPDATE usuarios SET nombre=? WHERE id=?",
                    (nombre, uid)
                )

                flash("Perfil actualizado correctamente.")

                return redirect("/cuenta.html?vista=perfil")

            nombre = campo("nombre", 100)
            especie = campo("especie", 30)
            raza = campo("raza", 100)

            if not nombre or especie not in ("Perro", "Gato", "Otro"):
                raise ValueError("Completa los datos de tu mascota.")

            ejecutar(
                """INSERT INTO mascotas(cliente,nombre,especie,raza,foto)
                   VALUES(?,?,?,?,?)""",
                (uid, nombre, especie, raza, foto())
            )

            flash("Mascota registrada.")

        except ValueError as error:
            flash(str(error))

        return redirect("/cuenta.html?vista=" + (vista if vista != "inicio" else "mascotas"))

    return pagina("Mi cuenta", """
<div class="mp-cuenta-shell">

    <aside class="mp-cuenta-sidebar">

        <div class="mp-cuenta-identidad">
            <i class="fa-solid fa-circle-user"></i>
            <strong>{{ g.usuario.nombre }}</strong>
            <small>Mi cuenta</small>
        </div>

        <nav aria-label="Menu de mi cuenta">

            {% for clave, nombre, icono in [
                ('inicio', 'Resumen', 'fa-house'),
                ('mascotas', 'Mis mascotas', 'fa-paw'),
                ('citas', 'Mis citas', 'fa-calendar-days'),
                ('pedidos', 'Mis pedidos', 'fa-bag-shopping'),
                ('historial', 'Historial clinico', 'fa-file-medical'),
                ('perfil', 'Mi perfil', 'fa-user')
            ] %}

                <a href="/cuenta.html?vista={{ clave }}"
                   class="{{ 'activo' if vista == clave else '' }}">

                    <i class="fa-solid {{ icono }}"></i>
                    {{ nombre }}

                </a>

            {% endfor %}

            {% if g.usuario.rol == 'cliente' %}
                <a href="/notificaciones.html">
                    <i class="fa-solid fa-bell"></i>
                    Notificaciones
                </a>
            {% else %}
                <a href="/admin.html">
                    <i class="fa-solid fa-shield"></i>
                    Administracion
                </a>
            {% endif %}

            <a href="/seguridad.html">
                <i class="fa-solid fa-lock"></i>
                Seguridad
            </a>

            <a href="/contacto.html">
                <i class="fa-solid fa-headset"></i>
                Ayuda
            </a>

        </nav>

        <div class="mp-cuenta-salida">

            <a href="/tienda.html">
                <i class="fa-solid fa-store"></i>
                Volver a la tienda
            </a>

            <form method="post" action="/logout">
                {{ csrf() }}
                <button>
                    <i class="fa-solid fa-right-from-bracket"></i>
                    Cerrar sesi&oacute;n
                </button>
            </form>

        </div>

    </aside>

    <div class="mp-cuenta-contenido">

        <div class="mp-cuenta-cabecera">
            <strong>Mi cuenta</strong>
            <div>

                {% if g.usuario.rol == 'cliente' %}
                    <a href="/notificaciones.html"
                       aria-label="Notificaciones">
                        <i class="fa-solid fa-bell"></i>
                    </a>
                {% endif %}

                <a href="/cuenta.html?vista=perfil"
                   aria-label="Mi perfil">
                    <i class="fa-solid fa-circle-user"></i>
                </a>

            </div>
        </div>

        {% if vista == 'inicio' %}

            <section class="mp-cuenta-hero">

                <div>
                    <h1>Hola, {{ g.usuario.nombre }}</h1>
                    <p>Gestiona tus mascotas, citas y pedidos
                    desde tu espacio personal.</p>

                    <a href="/cuenta.html?vista=mascotas"
                       class="btn">
                        Ver mis mascotas
                    </a>
                </div>

            </section>

            <div class="mp-cuenta-indicadores">

                <a href="/cuenta.html?vista=mascotas">
                    <i class="fa-solid fa-paw"></i>
                    <strong>{{ mascotas|length }}</strong>
                    <span>Mis mascotas</span>
                </a>

                <a href="/cuenta.html?vista=citas">
                    <i class="fa-solid fa-calendar-days"></i>
                    <strong>{{ citas|length }}</strong>
                    <span>Mis citas</span>
                </a>

                <a href="/cuenta.html?vista=pedidos">
                    <i class="fa-solid fa-bag-shopping"></i>
                    <strong>{{ ventas|length }}</strong>
                    <span>Mis pedidos</span>
                </a>

            </div>

            <section class="mp-cuenta-acciones">

                <h2>Que deseas hacer hoy?</h2>

                <div>

                    <a href="/cuenta.html?vista=mascotas">
                        <i class="fa-solid fa-paw"></i>
                        Registrar mascota
                    </a>

                    <a href="/citas.html">
                        <i class="fa-solid fa-calendar-plus"></i>
                        Solicitar cita
                    </a>

                    <a href="/tienda.html">
                        <i class="fa-solid fa-cart-shopping"></i>
                        Explorar tienda
                    </a>

                </div>

            </section>

        {% endif %}

{% if vista == 'mascotas' %}
<section id="mascotas" class="seccion">
            <h2>Mis mascotas</h2>

            
    {% if not mascotas %}
        <div class="mp-cuenta-vacio">
            <i class="fa-solid fa-paw"></i>
            <h3>Registra tu primera mascota</h3>
            <p>Completa sus datos para solicitar citas
            y consultar su historial.</p>
        </div>
    {% endif %}
    <div class="productos-grid">
    
                {% for m in mascotas %}
                    <article class="producto">
                        {% if m.foto %}
                            <img src="/{{ m.foto }}" alt="{{ m.nombre }}">
                        {% endif %}
                        <div class="producto-info">
                            <h3>{{ m.nombre }}</h3>
                            <p>{{ m.especie }} - {{ m.raza or '' }}</p>

                            <a class="btn"
                               href="/citas.html?mascota={{ m.id }}">
                                Reservar cita
                            </a>

                            <details class="mp-mascota-detalle">

                                <summary>Editar mascota</summary>

                                <form method="post"
                                      enctype="multipart/form-data">

                                    {{ csrf() }}

                                    <input type="hidden" name="id"
                                           value="{{ m.id }}">

                                    <label>Nombre</label>

                                    <input name="nombre"
                                           value="{{ m.nombre }}"
                                           maxlength="100" required>

                                    <label>Especie</label>

                                    <select name="especie">

                                        {% for especie in ['Perro','Gato','Otro'] %}

                                            <option
                                            {% if m.especie == especie %}
                                                selected
                                            {% endif %}>
                                                {{ especie }}
                                            </option>

                                        {% endfor %}

                                    </select>

                                    <label>Raza</label>

                                    <input name="raza"
                                           value="{{ m.raza or '' }}"
                                           maxlength="100">

                                    <label>Cambiar fotograf&iacute;a</label>

                                    <input type="file" name="foto"
                                           accept="image/jpeg,image/png,image/webp">

                                    <button class="btn"
                                            name="accion"
                                            value="editar_mascota">
                                        Guardar cambios
                                    </button>

                                </form>

                            </details>

                            <details class="mp-mascota-detalle">

                                <summary>Historial veterinario</summary>

                                {% for h in historial if h.mascota == m.id %}

                                    <div class="mp-registro">

                                        <strong>{{ h.tipo }}</strong>
                                        <p>{{ h.descripcion }}</p>
                                        <small>{{ h.fecha }}</small>

                                    </div>

                                {% else %}
                                    <p>No hay registros veterinarios.</p>
                                {% endfor %}

                            </details>

                            <details class="mp-mascota-detalle">

                                <summary>Citas de mi mascota</summary>

                                {% for c in citas if c.mascota == m.id %}

                                    <div class="mp-registro">

                                        <strong>{{ c.fecha }} - {{ c.hora }}</strong>

                                        <p>{{ c.motivo }}</p>
                                        <p>Estado: {{ c.estado }}</p>

                                    </div>

                                {% else %}

                                    <p>No hay citas registradas.</p>

                                {% endfor %}

                            </details>

                        </div>
                    </article>
                {% endfor %}
            </div>

            <form method="post" enctype="multipart/form-data"
                  class="acceso-formulario formulario-estatico">

                {{ csrf() }}

                <h2>Registrar mascota</h2>

                <label>Nombre</label>
                <input name="nombre" required maxlength="100">

                <label>Especie</label>
                <select name="especie">
                    <option>Perro</option>
                    <option>Gato</option>
                    <option>Otro</option>
                </select>

                <label>Raza</label>
                <input name="raza" maxlength="100">

                <label>Fotografia</label>
                <input type="file" name="foto"
                       accept="image/jpeg,image/png,image/webp">

                <button class="btn">Guardar mascota</button>
            </form>
        </section>
{% endif %}

{% if vista == 'citas' %}
<section id="citas" class="seccion">
            <h2>Mis citas</h2>
            {% for c in citas %}
                <article class="info-tarjeta">
                    <h3>{{ c.nombre }}</h3>

                    <p>Servicio: {{ c.servicio_nombre }}</p>
                    <p>Fecha: {{ c.fecha }}</p>
                    <p>Hora: {{ c.hora }}</p>
                    <p>Motivo: {{ c.motivo }}</p>

                    <strong>Estado: {{ c.estado }}</strong>

                    {% if c.estado in ('Pendiente','Confirmada') %}

                        <form method="post">

                            {{ csrf() }}

                            <input type="hidden" name="id"
                                   value="{{ c.id }}">

                            <button class="btn-secundario"
                                    name="accion"
                                    value="cancelar_cita">
                                Cancelar cita
                            </button>

                        </form>

                    {% endif %}
                </article>
            {% else %}
                <p>No tienes citas registradas.</p>
            {% endfor %}
            <a href="/citas.html" class="btn">Solicitar cita</a>
        </section>
{% endif %}

{% if vista == 'pedidos' %}
<section id="pedidos" class="seccion">
            <h2>Mis pedidos</h2>
            {% for v in ventas %}
                <article class="info-tarjeta">
                    <h3>Pedido N. {{ v.id }}</h3>
<a href="/pedido/{{ v.id }}.html" class="btn-secundario">
    <i class="fa-solid fa-file-invoice"></i>
    Ver constancia
</a>


                    <p>Estado: <strong>{{ v.estado }}</strong></p>

                    {% for d in detalles if d.venta == v.id %}
                        <p>
                            {{ d.nombre }} x {{ d.cantidad }}
                            - {{ dinero(d.precio * d.cantidad) }}
                        </p>
                    {% endfor %}

                    <strong>Total: {{ dinero(v.total) }}</strong>
{% if g.usuario.rol == 'cliente' and v.estado == 'Pendiente' %}

    <details class="mp-mascota-detalle">

        <summary>Cancelar pedido</summary>

        <form method="post">

            {{ csrf() }}

            <input type="hidden" name="id"
                   value="{{ v.id }}">

            <p>Esta operaci&oacute;n cancelar&aacute; tu pedido.</p>

            <button class="btn-secundario"
                    name="accion"
                    value="cancelar_pedido">

                Confirmar cancelaci&oacute;n

            </button>

        </form>

    </details>

{% endif %}


                </article>

            {% else %}
                <p>A&uacute;n no tienes pedidos registrados.</p>
                <a href="/tienda.html" class="btn">Explorar tienda</a>
            {% endfor %}
        </section>
{% endif %}

{% if vista == 'historial' %}
<section id="historial" class="seccion">
            <h2>Historial veterinario</h2>
            {% for h in historial %}
                <article class="info-tarjeta">
                    <h3>{{ h.nombre }} - {{ h.tipo }}</h3>
                    <p>{{ h.descripcion }}</p>
                    <small>{{ h.fecha }}</small>
                </article>
            
    {% else %}
        <div class="mp-cuenta-vacio">
            <i class="fa-solid fa-file-medical"></i>
            <h3>Sin registros veterinarios</h3>
            <p>Aqui podras consultar las atenciones
            registradas por el personal veterinario.</p>
        </div>
    {% endfor %}
    
        </section>
{% endif %}

{% if vista == 'perfil' %}
<section id="perfil" class="seccion">

            <form method="post" class="acceso-formulario formulario-estatico">

                {{ csrf() }}

                <h2>Mi perfil</h2>
<a href="/seguridad.html" class="btn-secundario">
    <i class="fa-solid fa-lock"></i>
    Cambiar contrase&ntilde;a
</a>


                <label>Nombre completo</label>

                <input name="nombre"
                       value="{{ g.usuario.nombre }}"
                       maxlength="100" required>

                <label>Correo registrado</label>

                <input type="email"
                       value="{{ g.usuario.correo }}"
                       readonly>

                <button class="btn" name="accion" value="perfil">
                    Guardar cambios
                </button>

            </form>

        </section>
{% endif %}

    </div>
</div>
""", vista=vista,
        mascotas=consultar(
            "SELECT * FROM mascotas WHERE cliente=?", (uid,)
        ),
        citas=consultar(
            """SELECT c.*,m.nombre,s.nombre AS servicio_nombre
               FROM citas c
               JOIN mascotas m ON c.mascota=m.id
               JOIN servicios s ON c.servicio=s.id
               WHERE m.cliente=?
               ORDER BY c.fecha DESC,c.hora DESC""", (uid,)
        ),
        ventas=consultar(
            "SELECT * FROM ventas WHERE cliente=? ORDER BY id DESC", (uid,)
        ),
        detalles=consultar(
            """SELECT d.*,p.nombre FROM detalle_ventas d
               JOIN ventas v ON d.venta=v.id
               JOIN productos p ON d.producto=p.id
               WHERE v.cliente=?""", (uid,)
        ),
        historial=consultar(
            """SELECT h.*,m.nombre FROM historial h JOIN mascotas m
               ON h.mascota=m.id WHERE m.cliente=?""", (uid,)
        )
    )


@app.route("/tienda.html")
def tienda():

    buscar = request.args.get("buscar", "")[:100]

    categoria = request.args.get("categoria", "")[:100]

    productos = consultar(
        """SELECT * FROM productos
           WHERE activo=1
           AND nombre LIKE ?
           AND (?='' OR categoria=?)
           ORDER BY id DESC""",
        ("%" + buscar + "%", categoria, categoria)
    )

    categorias = consultar(
        """SELECT DISTINCT categoria FROM productos
           WHERE activo=1 ORDER BY categoria"""
    )

    return pagina("Tienda", """
<div class="mp-renovada mp-pagina-tienda">
        <h1>Todo para tu mascota</h1>

        <form class="tienda-filtros" method="get">
            <input type="search" name="buscar"
                   value="{{ buscar }}" placeholder="Buscar productos">
            <select name="categoria" aria-label="Categoria">
            <option value="">Todas las categor&iacute;as</option>

            {% for c in categorias %}
                <option value="{{ c.categoria }}"
                    {% if categoria == c.categoria %}selected{% endif %}>
                    {{ c.categoria }}
                </option>
            {% endfor %}
        </select>

        <button class="btn">Buscar</button>

        <a href="/tienda.html" class="btn-secundario">
            Limpiar filtros
        </a>
        </form>

        <div class="productos-grid">
            {% for p in productos %}
                <article class="producto">

                    {% if p.foto %}
                        <img src="/{{ p.foto }}" alt="{{ p.nombre }}">
                    {% else %}
                        <div class="producto-imagen">
                            <i class="fa-solid fa-paw"></i>
                        </div>
                    {% endif %}

                    <div class="producto-info">
                        <h3>{{ p.nombre }}</h3>
                        <p>{{ p.categoria }}</p>
                        <strong>{{ dinero(p.precio) }}</strong>
                        <p class="mp-stock">
            {% if p.stock > 0 %}
                Disponible: {{ p.stock }} unidades
            {% else %}
                Producto agotado
            {% endif %}
        </p>

                        {% if p.stock > 0 %}
                            <form method="post" action="/carrito.html">
                                {{ csrf() }}
                                <input type="hidden" name="id" value="{{ p.id }}">
                                <label class="mp-cantidad">

                                    Cantidad:

                                    <input type="number"
                                           name="cantidad"
                                           value="1"
                                           min="1"
                                           max="{{ [p.stock,99]|min }}"
                                           required>

                                </label>

                                <button class="btn" name="accion" value="agregar">
                                    Agregar al carrito
                                </button>
                            </form>
                        {% else %}
                            <p>Agotado</p>
                        {% endif %}
                    </div>
                </article>
            {% else %}
                <p>No hay productos registrados.</p>
            {% endfor %}
        </div>
    </div>
""",
        productos=productos,
        buscar=buscar,
        categorias=categorias,
        categoria=categoria
    )


@app.route("/carrito.html", methods=["GET", "POST"])
def carrito():

    cesta = session.get("carrito", {})

    if request.method == "POST":

        accion = request.form.get("accion")

        try:

            if accion == "comprar":

                if not g.usuario:
                    return redirect("/login.html?continuar=carrito")

                db().execute("BEGIN IMMEDIATE")

                detalles = []
                total = 0

                for codigo, cantidad in cesta.items():

                    p = uno(
                        "SELECT * FROM productos WHERE id=? AND activo=1",
                        (codigo,)
                    )

                    if not p or not 1 <= cantidad <= p["stock"]:
                        raise ValueError("Revisa el stock de tus productos.")

                    total += p["precio"] * cantidad
                    detalles.append((p, cantidad))

                if not detalles:
                    raise ValueError("Tu carrito esta vacio.")

                venta = db().execute(
                    "INSERT INTO ventas(cliente,total) VALUES(?,?)",
                    (g.usuario["id"], total)
                ).lastrowid

                for p, cantidad in detalles:

                    db().execute(
                        """INSERT INTO detalle_ventas
                           (venta,producto,cantidad,precio) VALUES(?,?,?,?)""",
                        (venta, p["id"], cantidad, p["precio"])
                    )

                    db().execute(
                        "UPDATE productos SET stock=stock-? WHERE id=?",
                        (cantidad, p["id"])
                    )

                db().commit()

                session.pop("carrito", None)

                flash("Pedido registrado. Pago pendiente en el establecimiento.")

                return redirect("/cuenta.html")

            codigo = str(entero("id"))

            if accion == "eliminar":

                cesta.pop(codigo, None)

            elif accion in ("agregar", "actualizar"):

                cantidad = (
                    cesta.get(codigo, 0) + (
                        entero("cantidad", 1, 99)
                        if "cantidad" in request.form else 1
                    )
                    if accion == "agregar"
                    else entero("cantidad", 1, 99)
                )

                p = uno(
                    "SELECT * FROM productos WHERE id=? AND activo=1",
                    (codigo,)
                )

                if not p or cantidad > min(p["stock"], 99):
                    raise ValueError("Cantidad no disponible.")

                cesta[codigo] = cantidad

            session["carrito"] = cesta

        except (ValueError, sqlite3.Error) as error:

            db().rollback()

            flash(
                str(error) if isinstance(error, ValueError)
                else "No se pudo completar la operacion."
            )

        return redirect("/carrito.html")

    lista = []
    total = 0

    for codigo, cantidad in cesta.items():

        p = uno("SELECT * FROM productos WHERE id=?", (codigo,))

        if p:
            lista.append({
                "id": p["id"],
                "nombre": p["nombre"],
                "foto": p["foto"],
                "precio": p["precio"],
                "stock": p["stock"],
                "activo": p["activo"],
                "disponible": bool(
                    p["activo"] and cantidad <= p["stock"]
                ),
                "cantidad": cantidad,
                "subtotal": cantidad * p["precio"]
            })

            total += cantidad * p["precio"]

    return pagina("Carrito", """
<div class="mp-renovada mp-pagina-carrito">{% if lista %}
        <h1>Mi carrito</h1>

        {% for p in lista %}
            <article class="carrito-item">
                <div class="mp-carrito-producto">

            {% if p.foto %}

                <img src="/{{ p.foto }}" alt="{{ p.nombre }}">

            {% endif %}

            <div>
                <h3>{{ p.nombre }}</h3>
                <p>Precio unitario: {{ dinero(p.precio) }}</p>

                {% if not p.disponible %}
                    <p class="mp-no-disponible">
                        Cantidad no disponible. Revisa tu carrito.
                    </p>
                {% endif %}

            </div>

        </div>

                <form method="post" class="carrito-formulario">
                    {{ csrf() }}

                    <input type="hidden" name="id" value="{{ p.id }}">

                    <input type="number" name="cantidad"
                           value="{{ p.cantidad }}" min="1" max="99">

                    {% if p.activo and p.stock > 0 %}

                        <button name="accion" value="actualizar">
                            Actualizar
                        </button>

                    {% endif %}

                    <button name="accion" value="eliminar" formnovalidate>
                        Eliminar
                    </button>
                </form>

                <strong>{{ dinero(p.subtotal) }}</strong>
            </article>
        {% else %}
            <p>El carrito esta vacio.</p>
        {% endfor %}

        <div class="carrito-resumen">
            <h2>Total: {{ dinero(total) }}</h2>

            {% if lista and not disponible %}

                <p class="mp-no-disponible">
                    Revisa la disponibilidad de tus productos
                    antes de confirmar el pedido.
                </p>

            {% endif %}

            {% if disponible %}
                <form method="post">
                    {{ csrf() }}
                    <button class="btn" name="accion" value="comprar">
                        {% if g.usuario %}
                            Confirmar pedido
                        {% else %}
                            Iniciar sesi&oacute;n para comprar
                        {% endif %}
                    </button>
                </form>
                <p>Pago en el establecimiento.</p>

        {% if not g.usuario %}
            <p>Tu carrito se conservar&aacute; al iniciar sesi&oacute;n.</p>
        {% endif %}
            {% endif %}

            <a href="/tienda.html">Seguir comprando</a>
        </div>
    
                    {% else %}
                    <div class="mp-carrito-vacio">
                        <i class="fa-solid fa-cart-shopping"></i>
                        <h1>Tu carrito est&aacute; vac&iacute;o</h1>
                        <p>Encuentra productos para consentir
                        y cuidar a tu mascota.</p>
                        <a href="/tienda.html" class="btn">
                            Explorar tienda
                        </a>
                    </div>
                    {% endif %}
                    </div>
                
""",
        lista=lista,
        total=total,
        disponible=bool(lista) and len(lista) == len(cesta)
                   and all(p["disponible"] for p in lista)
    )


@app.route("/citas.html", methods=["GET", "POST"])
def citas():

    if not g.usuario:

        if request.method == "POST":
            return redirect("/login.html?continuar=citas")

        return pagina("Citas veterinarias", """
            <h1>Citas veterinarias</h1>

            <p>Encuentra el servicio que necesita tu mascota.</p>

            <div class="info-grid">
                {% for s in servicios %}
                    <article class="info-tarjeta">
                        <h3>{{ s.nombre }}</h3>
                        <strong>{{ dinero(s.precio) }}</strong>
                    </article>
                {% else %}
                    <p>No hay servicios disponibles.</p>
                {% endfor %}
            </div>

            <section class="mp-bienvenida">
                <h2>Reserva una cita</h2>

                <p>Crea una cuenta para registrar a tu mascota
                   y consultar el estado de sus citas.</p>

                <a href="/login.html?continuar=citas" class="btn">
                    Iniciar sesi&oacute;n
                </a>

                <a href="/registro.html" class="btn-secundario">
                    Crear cuenta
                </a>
            </section>
        """, servicios=consultar("SELECT * FROM servicios"))

    uid = g.usuario["id"]

    if request.method == "POST":

        try:

            mascota = entero("mascota")
            servicio = entero("servicio")

            if not uno(
                "SELECT id FROM mascotas WHERE id=? AND cliente=?",
                (mascota, uid)
            ):
                abort(403)

            fecha = date.fromisoformat(campo("fecha", 10))
            hora = time.fromisoformat(campo("hora", 12))
            motivo = campo("motivo", 1000)

            from datetime import datetime

            momento = datetime.combine(fecha, hora)

            if momento <= datetime.now() or not motivo:
                raise ValueError("Selecciona una fecha y hora futura.")

            db().execute("BEGIN IMMEDIATE")

            duplicada = uno(
                """SELECT id FROM citas
                   WHERE mascota=? AND fecha=? AND hora=?
                   AND estado IN ('Pendiente','Confirmada')""",
                (mascota, fecha.isoformat(), hora.strftime("%H:%M"))
            )

            if duplicada:
                raise ValueError(
                    "Tu mascota ya tiene una cita en ese horario."
                )

            db().execute(
                """INSERT INTO citas(mascota,servicio,fecha,hora,motivo)
                   VALUES(?,?,?,?,?)""",
                (mascota, servicio, fecha.isoformat(),
                 hora.strftime("%H:%M"), motivo)
            )

            db().commit()

            flash("Solicitud guardada. Esta pendiente de confirmacion.")

            return redirect("/cuenta.html")

        except (ValueError, sqlite3.Error) as error:
            db().rollback()

            flash(
                str(error) if isinstance(error, ValueError)
                else "No fue posible registrar la cita."
            )

    return pagina("Reservar cita", """
<div class="mp-renovada mp-pagina-citas">
        <form method="post" class="acceso-formulario formulario-estatico">

            {{ csrf() }}

            <h1>Solicitar cita veterinaria</h1>

            <label>Mascota</label>
            <select name="mascota" required>
                {% for m in mascotas %}
                    <option value="{{ m.id }}"
            {% if m.id == seleccionada %}selected{% endif %}>
                {{ m.nombre }}
        </option>
                {% endfor %}
            </select>

            <a href="/cuenta.html">Registrar una mascota</a>

            <label>Servicio</label>
            <select name="servicio" required>
                {% for s in servicios %}
                    <option value="{{ s.id }}"
    {% if s.id == servicio_seleccionado %}selected{% endif %}>
                        {{ s.nombre }} - {{ dinero(s.precio) }}
                    </option>
                {% endfor %}
            </select>

            <label>Fecha</label>
            <input type="date" name="fecha" min="{{ hoy }}" required>

            <label>Hora</label>
            <input type="time" name="hora" required>

            <label>Motivo de consulta</label>
            <textarea name="motivo" maxlength="1000" required></textarea>

            {% if mascotas and servicios %}
                <button class="btn">Solicitar cita</button>
            {% else %}
                <p>Necesitas una mascota y un servicio disponible.</p>
            {% endif %}
        </form>
    </div>
""",
        mascotas=consultar(
            "SELECT * FROM mascotas WHERE cliente=?", (uid,)
        ),
        servicios=consultar("SELECT * FROM servicios"),
        seleccionada=request.args.get("mascota", type=int),
        servicio_seleccionado=request.args.get("servicio", type=int),
        hoy=date.today().isoformat()
    )


@app.route("/contacto.html", methods=["GET", "POST"])
def contacto():

    if request.method == "POST":

        try:

            nombre = campo("nombre", 100)
            correo = campo("correo", 150)
            mensaje = campo("mensaje", 1000)

            if not nombre or not mensaje or not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+", correo
            ):
                raise ValueError("Completa correctamente tus datos.")

            ejecutar(
                "INSERT INTO mensajes(nombre,correo,mensaje) VALUES(?,?,?)",
                (nombre, correo, mensaje)
            )

            flash("Tu mensaje fue guardado correctamente.")

            return redirect("/contacto.html")

        except ValueError as error:
            flash(str(error))

    return pagina("Contacto", """
<div class="mp-renovada mp-pagina-contacto"><div class="mp-doble"><div class="mp-form-lado">
        <form method="post" class="acceso-formulario formulario-estatico">
            {{ csrf() }}

            <h1>Contactanos</h1>

            <label>Nombre completo</label>
            <input name="nombre" maxlength="100" required>

            <label>Correo electronico</label>
            <input type="email" name="correo" maxlength="150" required>

            <label>Mensaje</label>
            <textarea name="mensaje" maxlength="1000" required></textarea>

            <button class="btn">Enviar mensaje</button>

            <a href="/citas.html">Solicitar cita veterinaria</a>
        </form>
    </div><aside class="mp-acceso-visual"><div class="mp-acceso-foto"></div><div class="mp-acceso-texto"><i class="fa-solid fa-paw"></i><h2>Estamos para ayudarte</h2><p>Envianos tus consultas sobre nuestros servicios, productos y citas veterinarias.</p></div></aside></div></div>
""")


@app.route("/admin.html", methods=["GET", "POST"])
@acceso(["administrador", "veterinario"])
def admin():

    administrador = g.usuario["rol"] == "administrador"

    modulos = [
        ("inicio", "Resumen", "fa-chart-line")
    ]

    if administrador:
        modulos.extend([
            ("clientes", "Clientes", "fa-users"),
            ("inventario", "Inventario", "fa-boxes-stacked"),
            ("pedidos", "Pedidos y ventas", "fa-cart-shopping"),
            ("servicios", "Productos y servicios", "fa-stethoscope"),
            ("mensajes", "Mensajes", "fa-envelope")
        ])

    modulos.extend([
        ("citas", "Citas veterinarias", "fa-calendar-days"),
        ("historial", "Historial clinico", "fa-file-medical")
    ])

    titulos = {clave: nombre for clave, nombre, icono in modulos}

    vista = request.args.get("vista", "inicio")

    if vista not in titulos:
        vista = "inicio"

    titulo_vista = titulos[vista]

    if request.method == "POST":

        accion = request.form.get("accion", "")

        try:

            if accion not in ("cita", "historial") and not administrador:
                abort(403)

            if accion == "producto":

                nombre = campo("nombre", 150)
                categoria = campo("categoria", 100)

                if not nombre or not categoria:
                    raise ValueError("Completa el producto.")

                ejecutar(
                    """INSERT INTO productos(nombre,categoria,precio,stock,foto)
                       VALUES(?,?,?,?,?)""",
                    (nombre, categoria, precio(),
                     entero("stock", 0), foto())
                )

            elif accion == "inventario":

                producto_id = entero("id")

                db().execute("BEGIN IMMEDIATE")

                producto = uno(
                    "SELECT * FROM productos WHERE id=?",
                    (producto_id,)
                )

                if not producto:
                    raise ValueError("Producto no encontrado.")

                if "stock_original" in request.form:

                    if entero("stock_original", 0) != producto["stock"]:
                        raise ValueError(
                            "El stock ha cambiado. Revisa el inventario."
                        )

                nombre = (
                    campo("nombre", 150)
                    if "nombre" in request.form else producto["nombre"]
                )

                categoria = (
                    campo("categoria", 100)
                    if "categoria" in request.form else producto["categoria"]
                )

                if not nombre or not categoria:
                    raise ValueError("Completa los datos del producto.")

                imagen = producto["foto"]
                subida = request.files.get("foto")

                if subida and subida.filename:
                    imagen = foto()

                db().execute(
                    """UPDATE productos
                       SET nombre=?,categoria=?,stock=?,
                           precio=?,activo=?,foto=?
                       WHERE id=?""",
                    (
                        nombre, categoria,
                        entero("stock", 0),
                        precio(),
                        entero("activo", 0, 1),
                        imagen,
                        producto_id
                    )
                )

                db().commit()

            elif accion == "servicio":

                nombre = campo("nombre", 150)

                if not nombre:
                    raise ValueError("Ingresa el servicio.")

                ejecutar(
                    "INSERT INTO servicios(nombre,precio) VALUES(?,?)",
                    (nombre, precio())
                )

            elif accion == "editar_servicio":

                servicio_id = entero("id")
                nombre = campo("nombre", 150)

                if not nombre:
                    raise ValueError("Ingresa el nombre del servicio.")

                servicio = uno(
                    "SELECT id FROM servicios WHERE id=?",
                    (servicio_id,)
                )

                if not servicio:
                    raise ValueError("Servicio no encontrado.")

                ejecutar(
                    """UPDATE servicios
                       SET nombre=?,precio=?
                       WHERE id=?""",
                    (nombre, precio(), servicio_id)
                )

            elif accion == "cita":

                estado = campo("estado", 20)

                if estado not in (
                    "Pendiente", "Confirmada", "Atendida", "Cancelada"
                ):
                    raise ValueError("Estado incorrecto.")

                codigo_cita = entero("id")

                db().execute("BEGIN IMMEDIATE")

                cita = uno(
                    "SELECT * FROM citas WHERE id=?",
                    (codigo_cita,)
                )

                permitidos = {
                    "Pendiente": ("Confirmada", "Cancelada"),
                    "Confirmada": ("Atendida", "Cancelada")
                }

                if not cita or estado not in permitidos.get(
                    cita["estado"], ()
                ):
                    raise ValueError("Cambio de estado no permitido.")

                db().execute(
                    "UPDATE citas SET estado=? WHERE id=?",
                    (estado, codigo_cita)
                )

                db().commit()

            elif accion == "historial":

                descripcion = campo("descripcion", 2000)
                tipo = campo("tipo", 30)

                if not descripcion or tipo not in ("Consulta", "Vacuna"):
                    raise ValueError("Completa el registro clinico.")

                ejecutar(
                    """INSERT INTO historial(mascota,profesional,tipo,descripcion)
                       VALUES(?,?,?,?)""",
                    (entero("mascota"), g.usuario["id"], tipo, descripcion)
                )

            elif accion == "venta":

                codigo = entero("id")
                estado = campo("estado", 20)

                db().execute("BEGIN IMMEDIATE")

                v = uno("SELECT * FROM ventas WHERE id=?", (codigo,))

                transiciones = {
                    "Pendiente": ("Pagada", "Cancelada"),
                    "Pagada": ("Entregada",)
                }

                if not v or estado not in transiciones.get(v["estado"], ()):
                    raise ValueError("No se permite ese cambio de estado.")

                if estado == "Cancelada":

                    for d in consultar(
                        "SELECT * FROM detalle_ventas WHERE venta=?", (codigo,)
                    ):

                        db().execute(
                            "UPDATE productos SET stock=stock+? WHERE id=?",
                            (d["cantidad"], d["producto"])
                        )

                db().execute(
                    "UPDATE ventas SET estado=? WHERE id=?",
                    (estado, codigo)
                )

                db().commit()

            elif accion == "mensaje":

                ejecutar(
                    "UPDATE mensajes SET estado='Respondido' WHERE id=?",
                    (entero("id"),)
                )

            else:
                raise ValueError("Operacion incorrecta.")

            flash("Cambios guardados correctamente.")

        except (ValueError, sqlite3.Error) as error:

            db().rollback()

            flash(
                str(error) if isinstance(error, ValueError)
                else "No se pudo guardar el registro."
            )

        return redirect("/admin.html?vista=" + vista)

    return pagina("Administracion", """

        <div class="mp-admin-shell">

    <aside class="mp-admin-sidebar">

        <div class="mp-admin-marca">
            <i class="fa-solid fa-paw"></i>
            <strong>MundoPatitas</strong>
        </div>

        <p class="mp-admin-rol">
            {{ g.usuario.rol|capitalize }}
        </p>

        <nav aria-label="Menu administrativo">

            {% for clave, nombre, icono in modulos %}

                <a href="/admin.html?vista={{ clave }}"
                   class="{% if vista == clave %}activo{% endif %}">

                    <i class="fa-solid {{ icono }}"></i>
                    {{ nombre }}

                </a>

            {% endfor %}

        </nav>

        <div class="mp-admin-salida">
<a href="/seguridad.html" class="btn-secundario">
    <i class="fa-solid fa-lock"></i>
    Cambiar contrase&ntilde;a
</a>


            <a href="/index.html">
                <i class="fa-solid fa-house"></i>
                Ver tienda
            </a>

            <form method="post" action="/logout">
                {{ csrf() }}
                <button>
                    <i class="fa-solid fa-right-from-bracket"></i>
                    Cerrar sesi&oacute;n
                </button>
            </form>

        </div>

    </aside>

    <div class="mp-admin-contenido">

        <div class="mp-admin-cabecera">

            <div>
                <h1>{{ titulo_vista }}</h1>
                <p>{{ g.usuario.nombre }}</p>
            </div>

            <i class="fa-solid fa-user-shield"></i>

        </div>

        {% if vista == 'inicio' %}

            <div class="mp-admin-resumen">

                <article>
                    <i class="fa-solid fa-calendar-days"></i>
                    <span>Citas registradas</span>
                    <strong>{{ citas|length }}</strong>
                </article>

                <article>
                    <i class="fa-solid fa-paw"></i>
                    <span>Mascotas registradas</span>
                    <strong>{{ mascotas|length }}</strong>
                </article>

            </div>

        {% endif %}


        {% if administrador %}

        {% if vista == 'inicio' %}
<section class="info-grid">

            <article class="info-tarjeta">
                <h3>Clientes registrados</h3>
                <strong>{{ clientes }}</strong>
            </article>

            <article class="info-tarjeta">
                <h3>Productos</h3>
                <strong>{{ productos|length }}</strong>
            </article>

            <article class="info-tarjeta">
                <h3>Ventas pagadas</h3>
                <strong>{{ dinero(ingresos) }}</strong>
            </article>

        </section>
{% endif %}

        {% if vista == 'clientes' %}
<section id="clientes" class="seccion">

            <h2>Clientes registrados</h2>

            <div class="mp-clientes">

                {% for cliente in clientes_lista %}

                    <article class="info-tarjeta">

                        <h3>{{ cliente.nombre }}</h3>

                        <p>{{ cliente.correo }}</p>

                        <p>Mascotas: {{ cliente.total_mascotas }}</p>

                    </article>

                {% else %}

                    <p>No hay clientes registrados.</p>

                {% endfor %}

            </div>

        </section>
{% endif %}

        {% if vista == 'servicios' %}
<section id="servicios" class="contacto-grid seccion">

            <form method="post" enctype="multipart/form-data"
                  class="acceso-formulario">

                {{ csrf() }}

                <h2>Registrar producto</h2>

                <label>Nombre</label>
                <input name="nombre" maxlength="150" required>

                <label>Categoria</label>
                <input name="categoria" maxlength="100" required>

                <label>Precio en soles</label>
                <input name="precio" type="number" step="0.01" min="0" required>

                <label>Stock</label>
                <input name="stock" type="number" min="0" required>

                <label>Fotografia</label>
                <input type="file" name="foto" accept="image/*">

                <button name="accion" value="producto" class="btn">
                    Guardar producto
                </button>
            </form>

            <form method="post" class="acceso-formulario">

                {{ csrf() }}

                <h2>Registrar servicio</h2>

                <label>Nombre del servicio</label>
                <input name="nombre" maxlength="150" required>

                <label>Precio</label>
                <input type="number" name="precio" min="0" step="0.01" required>

                <button name="accion" value="servicio" class="btn">
                    Guardar servicio
                </button>

            </form>

<div class="mp-servicios-admin">

    <h2>Gestionar servicios existentes</h2>

    {% for s in servicios_admin %}

        <form method="post" class="mp-admin-servicio">

            {{ csrf() }}

            <input type="hidden" name="id"
                   value="{{ s.id }}">

            <div>

                <label>Nombre del servicio</label>

                <input name="nombre"
                       value="{{ s.nombre }}"
                       maxlength="150"
                       required>

            </div>

            <div>

                <label>Precio en soles</label>

                <input name="precio"
                       type="number"
                       value="{{ '%.2f'|format(s.precio/100) }}"
                       min="0"
                       step="0.01"
                       required>

            </div>

            <button name="accion"
                    value="editar_servicio"
                    class="btn">

                Actualizar servicio

            </button>

        </form>

    {% else %}

        <p>No hay servicios registrados.</p>

    {% endfor %}

</div>



        </section>
{% endif %}

        {% if vista == 'inventario' %}
<section class="seccion">
            <h2 id="inventario">Control de inventario</h2>

    <p>Gestiona los productos disponibles en la tienda.</p>

            {% for p in productos %}

                <form class="mp-admin-producto"
             method="post"
             enctype="multipart/form-data">

                    {{ csrf() }}

                    <input type="hidden" name="id" value="{{ p.id }}">

                    <div class="mp-admin-imagen">

        {% if p.foto %}
            <img src="/{{ p.foto }}" alt="{{ p.nombre }}">
        {% endif %}

    </div>

    <input type="hidden"
           name="stock_original"
           value="{{ p.stock }}">

    <label>
        Nombre
        <input name="nombre"
               value="{{ p.nombre }}"
               maxlength="150" required>
    </label>

    <label>
        Categor&iacute;a
        <input name="categoria"
               value="{{ p.categoria }}"
               maxlength="100" required>
    </label>

    <label>
        Cambiar fotograf&iacute;a
        <input type="file" name="foto"
               accept="image/jpeg,image/png,image/webp">
    </label>

                    <label>
                        Stock
                        <input type="number" name="stock" value="{{ p.stock }}" min="0" required>
                    </label>

                    <label>
                        Precio
                        <input name="precio" type="number"
                               value="{{ '%.2f'|format(p.precio/100) }}"
                               step="0.01" min="0" required>
                    </label>

                    <select name="activo">
                        <option value="1" {% if p.activo %}selected{% endif %}>Activo</option>
                        <option value="0" {% if not p.activo %}selected{% endif %}>Inactivo</option>
                    </select>

                    <button name="accion" value="inventario" class="btn">
                        Actualizar
                    </button>
                </form>

            
        {% else %}
            <div class="mp-admin-vacio">
                <i class="fa-solid fa-boxes-stacked"></i>
                <p>No hay productos registrados.</p>
            </div>
        {% endfor %}
    
        </section>
{% endif %}

        {% if vista == 'pedidos' %}
<section class="seccion">

            <h2 id="pedidos">Pedidos y ventas</h2>

            {% for v in ventas %}
                <form method="post" class="carrito-item">
                    {{ csrf() }}
                    <input type="hidden" name="id" value="{{ v.id }}">

                    <strong>Pedido {{ v.id }} - {{ v.nombre }}</strong>
<a href="/pedido/{{ v.id }}.html" class="btn-secundario">
    <i class="fa-solid fa-file-invoice"></i>
    Ver constancia
</a>


                    <div>

        <p>Total: {{ dinero(v.total) }}</p>
        <p>Estado: {{ v.estado }}</p>

        <details class="mp-mascota-detalle">

            <summary>Ver detalle del pedido</summary>

            {% for d in detalles_pedidos if d.venta == v.id %}

                <p class="mp-registro">
                    {{ d.nombre }} x {{ d.cantidad }}
                    - {{ dinero(d.precio * d.cantidad) }}
                </p>

            {% endfor %}

        </details>

    </div>

                    <select name="estado">
                        {% if v.estado == 'Pendiente' %}
                            <option>Pagada</option>
                            <option>Cancelada</option>
                        {% elif v.estado == 'Pagada' %}
                            <option>Entregada</option>
                        {% else %}
                            <option>{{ v.estado }}</option>
                        {% endif %}
                    </select>

                    {% if v.estado in ('Pendiente','Pagada') %}
                        <button name="accion" value="venta" class="btn">
                            Actualizar
                        </button>
                    {% endif %}
                </form>
            
        {% else %}
            <div class="mp-admin-vacio">
                <i class="fa-solid fa-cart-shopping"></i>
                <p>Todavia no hay pedidos registrados.</p>
            </div>
        {% endfor %}
    

        </section>
{% endif %}

        {% if vista == 'mensajes' %}
<section class="seccion">

            <h2 id="mensajes">Mensajes recibidos</h2>

            {% for m in mensajes %}
                <article class="info-tarjeta">
                    <h3>{{ m.nombre }}</h3>
                    <p>{{ m.correo }}</p>
                    <p>{{ m.mensaje }}</p>
                    <small>{{ m.estado }}</small>

                    <form method="post">
                        {{ csrf() }}
                        <input type="hidden" name="id" value="{{ m.id }}">
                        <button name="accion" value="mensaje" class="btn">
                            Marcar atendido
                        </button>
                    </form>
                </article>
            
        {% else %}
            <div class="mp-admin-vacio">
                <i class="fa-solid fa-envelope"></i>
                <p>No hay mensajes registrados.</p>
            </div>
        {% endfor %}
    

        </section>
{% endif %}

        {% endif %}

        {% if vista == 'citas' %}
<section class="seccion">

            <h2 id="citas">Citas veterinarias</h2>

            {% for c in citas %}
                <form method="post" class="info-tarjeta">
                    {{ csrf() }}

                    <input type="hidden" name="id" value="{{ c.id }}">

                    <h3>{{ c.nombre }}</h3>

                    <p>{{ c.fecha }} - {{ c.hora }}</p>
                    <p>{{ c.motivo }}</p>

                    <p><strong>Estado: {{ c.estado }}</strong></p>

                    {% if c.estado in ('Pendiente','Confirmada') %}

                        <select name="estado">

                            {% if c.estado == 'Pendiente' %}
                                <option>Confirmada</option>
                            {% else %}
                                <option>Atendida</option>
                            {% endif %}

                            <option>Cancelada</option>

                        </select>

                        <button name="accion" value="cita" class="btn">
                            Actualizar estado
                        </button>

                    {% endif %}
                </form>
            
        {% else %}
            <div class="mp-admin-vacio">
                <i class="fa-solid fa-calendar-days"></i>
                <p>No hay citas registradas.</p>
            </div>
        {% endfor %}
    

        </section>
{% endif %}

        {% if vista == 'historial' %}
<form method="post" class="acceso-formulario formulario-estatico">

            {{ csrf() }}

            <h2 id="historial">Registrar historial cl&iacute;nico</h2>

            <label>Mascota</label>

            <select name="mascota" required>
                {% for m in mascotas %}
                    <option value="{{ m.id }}">
                        {{ m.nombre }} - {{ m.propietario }}
                    </option>
                {% endfor %}
            </select>

            <label>Tipo de registro</label>

            <select name="tipo">
                <option>Consulta</option>
                <option>Vacuna</option>
            </select>

            <label>Descripcion profesional</label>

            <textarea name="descripcion" maxlength="2000" required></textarea>

            <button name="accion" value="historial" class="btn">
                Guardar historial
            </button>

        </form>
{% endif %}

        </div>
        </div>
    """,
        vista=vista,
        modulos=modulos,
        titulo_vista=titulo_vista,
        administrador=administrador,
        clientes=uno(
            "SELECT COUNT(*) AS n FROM usuarios WHERE rol='cliente'"
        )["n"],
        ingresos=uno(
            """SELECT COALESCE(SUM(total),0) AS n FROM ventas
               WHERE estado IN ('Pagada','Entregada')"""
        )["n"],
        clientes_lista=consultar(
            """SELECT u.id,u.nombre,u.correo,
                      COUNT(m.id) AS total_mascotas
               FROM usuarios u
               LEFT JOIN mascotas m ON m.cliente=u.id
               WHERE u.rol='cliente'
               GROUP BY u.id,u.nombre,u.correo
               ORDER BY u.nombre"""
        ) if administrador else [],

        detalles_pedidos=consultar(
            """SELECT d.*,p.nombre
               FROM detalle_ventas d
               JOIN productos p ON d.producto=p.id"""
        ) if administrador else [],

        servicios_admin=consultar(
            "SELECT * FROM servicios ORDER BY nombre"
        ) if administrador else [],

        productos=consultar("SELECT * FROM productos"),
        ventas=consultar(
            """SELECT v.*,u.nombre FROM ventas v JOIN usuarios u
               ON v.cliente=u.id ORDER BY v.id DESC"""
        ),
        citas=consultar(
            """SELECT c.*,m.nombre FROM citas c JOIN mascotas m
               ON c.mascota=m.id ORDER BY c.fecha,c.hora"""
        ),
        mascotas=consultar(
            """SELECT m.*,u.nombre AS propietario FROM mascotas m
               JOIN usuarios u ON m.cliente=u.id"""
        ),
        mensajes=consultar("SELECT * FROM mensajes ORDER BY id DESC")
    )


def crear_personal(rol):

    nombre = input("Nombre completo: ").strip()
    correo = input("Correo: ").strip().lower()

    clave = getpass("Contrasena de al menos 12 caracteres: ")

    if not nombre or not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+", correo
    ) or not 12 <= len(clave) <= 128:

        print("Datos incorrectos.")
        return

    try:

        with conectar() as conexion:

            conexion.execute(
                """INSERT INTO usuarios(nombre,correo,clave,rol)
                   VALUES(?,?,?,?)""",
                (nombre, correo, generate_password_hash(clave), rol)
            )

        print("Cuenta creada correctamente.")

    except sqlite3.IntegrityError:
        print("Ese correo ya existe.")


@app.route("/seguridad.html", methods=["GET", "POST"])
@acceso()
def seguridad():

    personal = g.usuario["rol"] in ("administrador", "veterinario")

    regreso = "/admin.html" if personal else "/cuenta.html"

    if request.method == "POST":

        actual = request.form.get("actual", "")
        nueva = request.form.get("nueva", "")
        confirmar = request.form.get("confirmar", "")

        usuario = uno(
            "SELECT * FROM usuarios WHERE id=?",
            (g.usuario["id"],)
        )

        valida = (
            nueva.isascii()
            and nueva.isdigit()
            and 8 <= len(nueva) <= 10
        ) if personal else 8 <= len(nueva) <= 128

        if (
            not usuario
            or len(actual) > 128
            or not check_password_hash(usuario["clave"], actual)
        ):

            flash("La contrasena actual es incorrecta.")

        elif not valida:

            flash(
                "La nueva contrasena no cumple los requisitos."
            )

        elif nueva != confirmar:

            flash("Las contrasenas no coinciden.")

        elif nueva == actual:

            flash("La nueva contrasena debe ser diferente.")

        else:

            resultado = db().execute(
                """UPDATE usuarios SET clave=?
                   WHERE id=? AND clave=?""",
                (
                    generate_password_hash(nueva),
                    usuario["id"],
                    usuario["clave"]
                )
            )

            db().commit()

            if resultado.rowcount != 1:

                flash("No se pudo actualizar la contrasena.")

                return redirect("/seguridad.html")

            carrito = session.get("carrito", {})

            session.clear()

            if not personal:
                session["carrito"] = carrito

            flash("Contrasena actualizada. Inicia sesion nuevamente.")

            return redirect(
                "/acceso-personal.html"
                if personal else "/login.html"
            )

    return pagina("Seguridad de mi cuenta", """

        <form method="post"
              class="acceso-formulario formulario-estatico">

            {{ csrf() }}

            <h1>Seguridad de mi cuenta</h1>

            <label>Contrase&ntilde;a actual</label>

            <input type="password"
                   name="actual"
                   maxlength="128"
                   autocomplete="current-password"
                   required>

            <label>Nueva contrase&ntilde;a</label>

            {% if personal %}

                <input type="password"
                       name="nueva"
                       minlength="8"
                       maxlength="10"
                       inputmode="numeric"
                       pattern="[0-9]{8,10}"
                       autocomplete="new-password"
                       required>

                <small>Entre 8 y 10 d&iacute;gitos num&eacute;ricos.</small>

            {% else %}

                <input type="password"
                       name="nueva"
                       minlength="8"
                       maxlength="128"
                       autocomplete="new-password"
                       required>

                <small>M&iacute;nimo 8 caracteres.</small>

            {% endif %}

            <label>Confirmar nueva contrase&ntilde;a</label>

            <input type="password"
                   name="confirmar"
                   maxlength="128"
                   autocomplete="new-password"
                   required>

            <button class="btn">
                Actualizar contrase&ntilde;a
            </button>

            <a href="{{ regreso }}" class="btn-secundario">
                Volver a mi cuenta
            </a>

        </form>

    """, personal=personal, regreso=regreso)



@app.route("/pedido/<int:pedido_id>.html")
@acceso()
def comprobante_pedido(pedido_id):

    administrador = g.usuario["rol"] == "administrador"

    pedido = uno(
        """SELECT v.*,u.nombre AS cliente_nombre,
                  u.correo AS cliente_correo
           FROM ventas v
           JOIN usuarios u ON v.cliente=u.id
           WHERE v.id=?""",
        (pedido_id,)
    )

    if not pedido:
        abort(404)

    if not administrador:

        if (
            g.usuario["rol"] != "cliente"
            or pedido["cliente"] != g.usuario["id"]
        ):
            abort(403)

    detalles = consultar(
        """SELECT d.*,p.nombre
           FROM detalle_ventas d
           JOIN productos p ON d.producto=p.id
           WHERE d.venta=?""",
        (pedido_id,)
    )

    return pagina("Constancia de pedido", """

        <div class="mp-comprobante">

            <div class="mp-comprobante-cabecera">

                <i class="fa-solid fa-paw"></i>

                <h1>MundoPatitas</h1>

                <p>Veterinaria &amp; Pet Shop</p>

                <h2>Constancia de pedido</h2>

                <strong>N. {{ "%06d"|format(pedido.id) }}</strong>

            </div>

            <div class="mp-comprobante-datos">

                <p><strong>Cliente:</strong>
                    {{ pedido.cliente_nombre }}</p>

                <p><strong>Correo:</strong>
                    {{ pedido.cliente_correo }}</p>

                <p><strong>Fecha:</strong>
                    {{ pedido.fecha }}</p>

                <p><strong>Estado:</strong>
                    {{ pedido.estado }}</p>

            </div>

            <div class="mp-comprobante-tabla">

                <table>

                    <thead>
                        <tr>
                            <th>Producto</th>
                            <th>Cant.</th>
                            <th>Precio</th>
                            <th>Subtotal</th>
                        </tr>
                    </thead>

                    <tbody>

                        {% for d in detalles %}

                            <tr>

                                <td>{{ d.nombre }}</td>

                                <td>{{ d.cantidad }}</td>

                                <td>{{ dinero(d.precio) }}</td>

                                <td>{{ dinero(d.precio * d.cantidad) }}</td>

                            </tr>

                        {% endfor %}

                    </tbody>

                </table>

            </div>

            <div class="mp-comprobante-total">

                <strong>TOTAL</strong>

                <strong>{{ dinero(pedido.total) }}</strong>

            </div>

            {% if pedido.estado == 'Pendiente' %}

                <p>Pago pendiente en el establecimiento.</p>

            {% elif pedido.estado == 'Cancelada' %}

                <p>Este pedido ha sido cancelado.</p>

            {% endif %}

            <div class="mp-comprobante-final">

                <p>Gracias por confiar en MundoPatitas.</p>

                <small>Constancia interna de pedido.</small>

            </div>

            <div class="mp-no-imprimir">

                <p>Presiona Ctrl + P para imprimir o guardar como PDF.</p>

                <a href="{{ regreso }}" class="btn">
                    Volver
                </a>

            </div>

        </div>

    """,
        pedido=pedido,
        detalles=detalles,
        regreso="/admin.html?vista=pedidos"
                if administrador else "/cuenta.html"
    )



@app.route("/notificaciones.html", methods=["GET", "POST"])
@acceso(["cliente"])
def notificaciones():

    uid = g.usuario["id"]

    if request.method == "POST":

        accion = request.form.get("accion")

        if accion == "todas":

            ejecutar(
                """UPDATE notificaciones
                   SET leida=1 WHERE cliente=?""",
                (uid,)
            )

        elif accion == "leer":

            ejecutar(
                """UPDATE notificaciones SET leida=1
                   WHERE id=? AND cliente=?""",
                (entero("id"), uid)
            )

        return redirect("/notificaciones.html")

    avisos = consultar(
        """SELECT *,
                  datetime(fecha,'localtime') AS fecha_local
           FROM notificaciones
           WHERE cliente=?
           ORDER BY id DESC LIMIT 100""",
        (uid,)
    )

    pendientes = uno(
        """SELECT COUNT(*) AS total
           FROM notificaciones
           WHERE cliente=? AND leida=0""",
        (uid,)
    )["total"]

    return pagina("Notificaciones", """

        <section class="mp-avisos">

            <h1>Mis notificaciones</h1>

            <p>{{ pendientes }} notificaciones pendientes</p>

            {% if pendientes %}

                <form method="post">

                    {{ csrf() }}

                    <button class="btn-secundario"
                            name="accion" value="todas">
                        Marcar todas como le&iacute;das
                    </button>

                </form>

            {% endif %}

            {% for aviso in avisos %}

                <article class="mp-aviso
                    {% if not aviso.leida %}mp-aviso-nuevo{% endif %}">

                    <div class="mp-aviso-icono">

                        {% if aviso.tipo == 'Cita' %}

                            <i class="fa-solid fa-calendar-check"></i>

                        {% else %}

                            <i class="fa-solid fa-bag-shopping"></i>

                        {% endif %}

                    </div>

                    <div class="mp-aviso-contenido">

                        <h3>{{ aviso.tipo }}</h3>

                        <p>{{ aviso.mensaje }}</p>

                        <small>{{ aviso.fecha_local }}</small>

                        <a href="{{ aviso.enlace }}">
                            Ver detalles
                        </a>

                        {% if not aviso.leida %}

                            <form method="post">

                                {{ csrf() }}

                                <input type="hidden" name="id"
                                       value="{{ aviso.id }}">

                                <button class="btn-secundario"
                                        name="accion"
                                        value="leer">
                                    Marcar como le&iacute;da
                                </button>

                            </form>

                        {% endif %}

                    </div>

                </article>

            {% else %}

                <article class="info-tarjeta">
                    <p>No tienes notificaciones por el momento.</p>
                </article>

            {% endfor %}

            <a href="/cuenta.html">Volver a mi cuenta</a>

        </section>

    """, avisos=avisos, pendientes=pendientes)



def servicios_publicos():

    servicios = consultar(
        "SELECT id,nombre,precio FROM servicios ORDER BY nombre"
    )

    imagen = next(
        (
            nombre for nombre in [
                "veterinaria.jpg",
                "golden.jpg",
                "portada.jpg"
            ]
            if (RAIZ / "assets" / "img" / nombre).is_file()
        ),
        None
    )

    return pagina("Servicios veterinarios", """

        <section class="mp-servicios-portada">

            <div>

                <h1>Cuidamos a quienes m&aacute;s quieres</h1>

                <p>Conoce nuestros servicios veterinarios
                   y solicita una cita para tu mascota.</p>

                <a href="/citas.html" class="btn">
                    Solicitar cita veterinaria
                </a>

            </div>

            {% if imagen %}

                <img src="/assets/img/{{ imagen }}"
                     alt="Atencion y cuidado de mascotas">

            {% endif %}

        </section>

        <h2>Nuestros servicios</h2>

        <div class="mp-servicios-grid">

            {% for servicio in servicios %}

                <article class="mp-servicio">

                    <div class="mp-servicio-icono">

                        <i class="fa-solid fa-stethoscope"></i>

                    </div>

                    <h3>{{ servicio.nombre }}</h3>

                    <strong>{{ dinero(servicio.precio) }}</strong>

                    <a href="/citas.html?servicio={{ servicio.id }}"
                       class="btn">

                        <i class="fa-solid fa-calendar-days"></i>
                        Solicitar cita

                    </a>

                </article>

            {% else %}

                <p>No hay servicios registrados actualmente.</p>

            {% endfor %}

        </div>

    """, servicios=servicios, imagen=imagen)





# Integracion de prueba RENIEC

import re
import json as reniec_json
import base64 as reniec_base64
import secrets as reniec_secrets
import time as reniec_time
import io as reniec_io
import qrcode

from urllib.request import Request as ReniecRequest
from urllib.request import urlopen as reniec_urlopen
from urllib.parse import urlencode as reniec_urlencode
from urllib.parse import urlsplit as reniec_urlsplit
from flask import Response, make_response

RENIEC_BASE = "https://verify.inji-reniec.com/v1/verify"
RENIEC_CLIENTE = "did:web:verify.inji-reniec.com:v1:verify"
RENIEC_PERFIL = "b2c3d4e5-f6a7-8901-bcde-f12345678901"

RENIEC_PRUEBAS = {}


def reniec_peticion(ruta, datos=None, credencial=None):

    contenido = None
    metodo = "GET"
    cabeceras = {"Accept": "application/json"}

    if datos is not None:
        contenido = reniec_json.dumps(datos).encode("utf-8")
        metodo = "POST"
        cabeceras["Content-Type"] = "application/json"

    if credencial is not None:
        contenido = credencial.encode("utf-8")
        metodo = "POST"
        cabeceras["Content-Type"] = "application/vc+sd-jwt"

    solicitud = ReniecRequest(
        RENIEC_BASE + ruta,
        data=contenido,
        headers=cabeceras,
        method=metodo
    )

    with reniec_urlopen(solicitud, timeout=65) as respuesta:

        if reniec_urlsplit(respuesta.geturl()).hostname != "verify.inji-reniec.com":
            raise ValueError("Destino inesperado.")

        return reniec_json.loads(
            respuesta.read(2 * 1024 * 1024)
        )


def reniec_campos(credencial):

    campos = set()

    for segmento in credencial.split("~")[1:]:

        if not segmento or "." in segmento:
            continue

        try:
            relleno = "=" * (-len(segmento) % 4)

            datos = reniec_json.loads(
                reniec_base64.urlsafe_b64decode(
                    segmento + relleno
                )
            )

            if (
                isinstance(datos, list)
                and len(datos) == 3
                and isinstance(datos[1], str)
            ):
                campos.add(datos[1])

        except (ValueError, TypeError):
            continue

    return sorted(campos)


@app.route("/identidad-dni.html", methods=["GET", "POST"])
def identidad_dni():

    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(403)

    ahora = reniec_time.time()

    for clave in list(RENIEC_PRUEBAS):

        if RENIEC_PRUEBAS.get(clave, {}).get("vence", 0) <= ahora:
            RENIEC_PRUEBAS.pop(clave, None)

    token = session.get("reniec_prueba")
    prueba = RENIEC_PRUEBAS.get(token)

    mensaje = ""
    campos = []
    exito = False

    if request.method == "POST":

        accion = request.form.get("accion")

        try:

            if accion == "iniciar":

                if request.form.get("autorizacion") != "si":
                    raise ValueError("Debes autorizar la prueba.")

                if len(RENIEC_PRUEBAS) >= 50:
                    raise ValueError("Demasiadas pruebas activas.")

                datos = reniec_peticion(
                    "/vp-request",
                    {
                        "clientId": RENIEC_CLIENTE,
                        "presentationDefinitionId": RENIEC_PERFIL
                    }
                )

                solicitud = datos["requestId"]
                transaccion = datos["transactionId"]
                uri = datos["requestUri"]

                if not re.fullmatch(r"req_[A-Za-z0-9-]+", solicitud):
                    raise ValueError("Solicitud invalida.")

                if not re.fullmatch(r"txn_[A-Za-z0-9-]+", transaccion):
                    raise ValueError("Transaccion invalida.")

                if uri != RENIEC_BASE + "/vp-request/" + solicitud:
                    raise ValueError("Enlace inesperado.")

                vence = float(datos["expiresAt"]) / 1000

                if vence <= ahora:
                    raise ValueError("Solicitud vencida.")

                enlace = (
                    "openid4vp://authorize?" +
                    reniec_urlencode({
                        "client_id": RENIEC_CLIENTE,
                        "request_uri": uri
                    })
                )

                RENIEC_PRUEBAS.pop(token, None)

                token = reniec_secrets.token_urlsafe(32)

                prueba = {
                    "solicitud": solicitud,
                    "transaccion": transaccion,
                    "enlace": enlace,
                    "vence": min(vence, ahora + 300)
                }

                RENIEC_PRUEBAS[token] = prueba
                session["reniec_prueba"] = token

                mensaje = "Escanea el codigo QR con Peru Pass."

            elif accion == "consultar":

                if not prueba:
                    raise ValueError(
                        "Genera un nuevo codigo QR."
                    )

                estado = reniec_peticion(
                    "/vp-request/" +
                    prueba["solicitud"] +
                    "/status"
                )

                if estado.get("status") == "ACTIVE":

                    mensaje = "Esperando autorizacion."

                elif estado.get("status") == "VP_SUBMITTED":

                    resultado = reniec_peticion(
                        "/vp-result/" +
                        prueba["transaccion"]
                    )

                    if resultado.get("transactionId") != prueba["transaccion"]:
                        raise ValueError("Transaccion incorrecta.")

                    if resultado.get("vpResultStatus") != "SUCCESS":
                        raise ValueError("Verificacion no aprobada.")

                    credenciales = resultado.get("vcResults", [])

                    if not credenciales:
                        raise ValueError("Credencial no recibida.")

                    encontrados = set()

                    for credencial in credenciales:

                        if credencial.get("verificationStatus") != "SUCCESS":
                            raise ValueError("Credencial no aprobada.")

                        contenido = credencial.get("vc")

                        if not isinstance(contenido, str):
                            raise ValueError("Credencial invalida.")

                        validacion = reniec_peticion(
                            "/vc-verification",
                            credencial=contenido
                        )

                        if validacion.get("verificationStatus") != "SUCCESS":
                            raise ValueError("No se pudo revalidar.")

                        encontrados.update(
                            reniec_campos(contenido)
                        )

                    campos = sorted(encontrados)
                    exito = True

                    RENIEC_PRUEBAS.pop(token, None)
                    session.pop("reniec_prueba", None)
                    prueba = None

                else:

                    mensaje = "Solicitud vencida. Genera otro QR."

                    RENIEC_PRUEBAS.pop(token, None)
                    session.pop("reniec_prueba", None)
                    prueba = None

        except ValueError as error:
            mensaje = str(error)

        except Exception:
            mensaje = "No se pudo completar la consulta con RENIEC."

    pagina_html = pagina("Verificacion DNI", """

        <div class="acceso-formulario formulario-estatico"
             style="max-width:620px;margin:35px auto;text-align:center;">

            <i class="fa-solid fa-user-shield"
               style="font-size:45px;color:#078438"></i>

            <h1>Verificaci&oacute;n de identidad</h1>

            <p>Integraci&oacute;n de prueba RENIEC</p>

            {% if mensaje %}
                <p>{{ mensaje }}</p>
            {% endif %}

            {% if exito %}

                <h2>Resultado satisfactorio</h2>

                <p>Campos recibidos de la credencial:</p>

                {% for campo in campos %}
                    <p>{{ campo }}</p>
                {% else %}
                    <p>No se recibieron atributos compartidos.</p>
                {% endfor %}

                <p>No se guardaron datos personales.</p>

            {% elif prueba %}

                <img src="/identidad-dni-qr"
                     width="280"
                     height="280"
                     style="max-width:100%;height:auto;"
                     alt="Codigo QR RENIEC">

                <p>Escanea el codigo con Per&uacute; Pass.</p>

                <form method="post">

                    {{ csrf() }}

                    <button name="accion"
                            value="consultar"
                            class="btn">
                        Comprobar verificaci&oacute;n
                    </button>

                </form>

                <a href="{{ prueba.enlace }}">
                    Abrir Per&uacute; Pass
                </a>

            {% else %}

                <form method="post">

                    {{ csrf() }}

                    <label>
                        <input type="checkbox"
                               name="autorizacion"
                               value="si"
                               required>
                        Autorizo esta prueba con mi propia identidad
                        o una credencial de pruebas.
                    </label>

                    <button name="accion"
                            value="iniciar"
                            class="btn">
                        Generar c&oacute;digo QR
                    </button>

                </form>

            {% endif %}

        </div>

    """,
        mensaje=mensaje,
        prueba=prueba,
        exito=exito,
        campos=campos
    )

    respuesta = make_response(pagina_html)
    respuesta.headers["Cache-Control"] = "no-store"

    return respuesta


@app.route("/identidad-dni-qr")
def identidad_dni_qr():

    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(403)

    prueba = RENIEC_PRUEBAS.get(
        session.get("reniec_prueba")
    )

    if not prueba or prueba["vence"] <= reniec_time.time():
        abort(404)

    imagen = qrcode.make(prueba["enlace"])

    memoria = reniec_io.BytesIO()
    imagen.save(memoria, format="PNG")

    return Response(
        memoria.getvalue(),
        mimetype="image/png",
        headers={"Cache-Control": "no-store"}
    )





def leer_documento_ocr(archivo, tipo):
    import os
    import io
    import re
    import unicodedata

    from datetime import date
    from pathlib import Path
    from PIL import Image, ImageOps, ImageFilter
    import pytesseract

    if not archivo or not archivo.filename:
        raise ValueError("Selecciona una fotografia del documento.")

    datos = archivo.read(5 * 1024 * 1024 + 1)

    if len(datos) > 5 * 1024 * 1024:
        raise ValueError("La fotografia debe pesar menos de 5 MB.")

    if os.name == "nt":
        pytesseract.pytesseract.tesseract_cmd = (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        )
    
        os.environ["TESSDATA_PREFIX"] = str(
            Path(os.environ["LOCALAPPDATA"]) /
            "Tesseract-OCR" / "tessdata"
        )
    else:
        pytesseract.pytesseract.tesseract_cmd = "/usr/bin/tesseract"

    try:
        with Image.open(io.BytesIO(datos)) as original:

            if original.format not in ("JPEG", "PNG", "WEBP"):
                raise ValueError("Utiliza una imagen JPG, PNG o WEBP.")

            if original.width * original.height > 16000000:
                raise ValueError("La fotografia es demasiado grande.")

            imagen = ImageOps.exif_transpose(original)
            imagen.thumbnail((2400, 2400))
            imagen = imagen.convert("L")
            imagen = ImageOps.autocontrast(imagen)

    except ValueError:
        raise

    except Exception:
        raise ValueError("No se pudo abrir la fotografia.")

    def normalizar(valor):
        return "".join(
            c for c in unicodedata.normalize("NFD", valor)
            if not unicodedata.combining(c)
        ).upper()

    etiquetas = (
        r"\b(?:APELLIDOS?|PRENOMBRES?|NOMBRES?|"
        r"PRIMER APELLIDO|SEGUNDO APELLIDO|"
        r"FECHA|NACIMIENTO|NACIONALIDAD|SEXO|"
        r"ESTADO CIVIL|DOCUMENTO|DNI|CUI|"
        r"CADUCIDAD|EMISION|VENCIMIENTO|"
        r"INSCRIPCION|DOMICILIO)\b"
    )

    def analizar(texto):

        lineas = [
            linea.strip()
            for linea in texto.splitlines()
            if linea.strip()
        ]

        def obtener(patron, validar):

            for i, linea in enumerate(lineas):

                coincidencia = re.search(
                    patron, normalizar(linea)
                )

                if not coincidencia:
                    continue

                resto = linea[coincidencia.end():]
                resto = resto.strip(" :.-|")

                corte = re.search(
                    etiquetas, normalizar(resto)
                )

                if corte:
                    resto = resto[:corte.start()].strip()

                resultado = validar(resto)

                if resultado:
                    return resultado

                if i + 1 < len(lineas):

                    siguiente = lineas[i + 1]

                    if not re.search(
                        etiquetas, normalizar(siguiente)
                    ):
                        resultado = validar(siguiente)

                        if resultado:
                            return resultado

            return ""

        def nombre_valido(valor):

            valor = " ".join(valor.strip().split())

            if len(valor) < 2 or len(valor) > 100:
                return ""

            if not all(
                c.isalpha() or c in " '-"
                for c in valor
            ):
                return ""

            if re.search(etiquetas, normalizar(valor)):
                return ""

            if normalizar(valor) in (
                "PERU", "REPUBLICA DEL PERU",
                "RENIEC", "MIGRACIONES"
            ):
                return ""

            return valor

        paterno = obtener(
            r"\b(?:APELLIDO PATERNO|PRIMER APELLIDO)\b",
            nombre_valido
        )

        materno = obtener(
            r"\b(?:APELLIDO MATERNO|SEGUNDO APELLIDO)\b",
            nombre_valido
        )

        apellidos = obtener(
            r"\bAPELLIDOS\b(?!\s+Y\s+NOMBRES)",
            nombre_valido
        )

        nombres = obtener(
            r"\b(?:PRENOMBRES?|NOMBRES?)\b",
            nombre_valido
        )

        if not apellidos:
            apellidos = " ".join(
                valor for valor in (paterno, materno)
                if valor
            )

        nombre_completo = " ".join(
            valor for valor in (nombres, apellidos)
            if valor
        )

        def validar_dni(valor):

            numeros = set(
                re.findall(
                    r"(?<!\d)\d{8}(?!\d)",
                    valor
                )
            )

            return next(iter(numeros)) if len(numeros) == 1 else ""

        def validar_ce(valor):

            valor = re.sub(
                r"^(?:NRO|NUMERO|N)[.:\s?]*",
                "",
                normalizar(valor)
            )

            valor = re.sub(r"\s+", "", valor)

            if (
                re.fullmatch(r"[A-Z0-9]{6,20}", valor)
                and any(c.isdigit() for c in valor)
            ):
                return valor

            return ""

        if tipo == "DNI":

            documento = obtener(
                r"\b(?:DNI|CUI|NUMERO DE DOCUMENTO|"
                r"CODIGO UNICO DE IDENTIFICACION)\b",
                validar_dni
            )

            if not documento:
                documento = validar_dni(texto)

        else:

            documento = obtener(
                r"\b(?:NUMERO DE CARNE|NRO\.?\s*DE CARNE|"
                r"CARNE NRO|DOCUMENTO|NUMERO DE DOCUMENTO)\b",
                validar_ce
            )

        def validar_fecha(valor):

            valor = normalizar(valor)

            coincidencia = re.search(
                r"\b(\d{1,2})\s*[/.\-\s]\s*"
                r"(\d{1,2})\s*[/.\-\s]\s*"
                r"(\d{4})\b",
                valor
            )

            if not coincidencia:
                return ""

            dia, mes, anio = coincidencia.groups()

            try:
                nacimiento = date(
                    int(anio), int(mes), int(dia)
                )

                hoy = date.today()

                edad = hoy.year - nacimiento.year - (
                    (hoy.month, hoy.day) <
                    (nacimiento.month, nacimiento.day)
                )

                if 0 <= edad <= 120:
                    return nacimiento.isoformat()

            except ValueError:
                pass

            return ""

        fecha = obtener(
            r"\b(?:FECHA DE NACIMIENTO|"
            r"FECHA NACIMIENTO|NACIMIENTO)\b",
            validar_fecha
        )

        edad = None

        if fecha:
            nacimiento = date.fromisoformat(fecha)
            hoy = date.today()

            edad = hoy.year - nacimiento.year - (
                (hoy.month, hoy.day) <
                (nacimiento.month, nacimiento.day)
            )

        return {
            "tipo": tipo,
            "documento": documento,
            "nombre": nombre_completo[:100],
            "nombre_completo": bool(nombres and apellidos),
            "fecha": fecha,
            "edad": edad
        }

    intentos = [
        (imagen, 6),
        (imagen.filter(ImageFilter.SHARPEN), 11),
        (imagen, 3)
    ]

    resultados = []

    for fotografia, modo in intentos:

        try:
            texto = pytesseract.image_to_string(
                fotografia,
                lang="spa",
                config=f"--oem 1 --psm {modo}",
                timeout=10
            )

        except Exception:
            continue

        datos = analizar(texto)
        resultados.append(datos)

        if (
            datos["documento"]
            and datos["nombre_completo"]
            and datos["fecha"]
        ):
            return datos

    if not resultados:
        raise ValueError("No se pudo reconocer la fotografia.")

    return max(
        resultados,
        key=lambda datos: sum((
            bool(datos["documento"]),
            bool(datos["nombre_completo"]),
            bool(datos["fecha"])
        ))
    )






import time as ocr_time
import secrets as ocr_secrets
import threading as ocr_threading

REGISTRO_OCR_TEMPORAL = {}
REGISTRO_OCR_LOCK = ocr_threading.Lock()


def limpiar_registro_ocr():

    token = session.pop("registro_ocr", None)

    with REGISTRO_OCR_LOCK:
        REGISTRO_OCR_TEMPORAL.pop(token, None)


def guardar_registro_ocr(datos):

    limpiar_registro_ocr()

    token = ocr_secrets.token_urlsafe(32)

    ahora = ocr_time.time()

    with REGISTRO_OCR_LOCK:

        for clave in list(REGISTRO_OCR_TEMPORAL):

            if REGISTRO_OCR_TEMPORAL[clave]["vence"] <= ahora:
                REGISTRO_OCR_TEMPORAL.pop(clave, None)

        if len(REGISTRO_OCR_TEMPORAL) >= 50:
            raise ValueError("Intenta nuevamente en unos minutos.")

        REGISTRO_OCR_TEMPORAL[token] = {
            "datos": dict(datos),
            "vence": ahora + 600
        }

    session["registro_ocr"] = token


def obtener_registro_ocr():

    token = session.get("registro_ocr")

    with REGISTRO_OCR_LOCK:

        registro = REGISTRO_OCR_TEMPORAL.get(token)

        if not registro:
            return {}

        if registro["vence"] <= ocr_time.time():
            REGISTRO_OCR_TEMPORAL.pop(token, None)
            return {}

        return dict(registro["datos"])


def consumir_registro_ocr():

    token = session.pop("registro_ocr", None)

    with REGISTRO_OCR_LOCK:

        registro = REGISTRO_OCR_TEMPORAL.pop(token, None)

        if not registro or registro["vence"] <= ocr_time.time():
            raise ValueError("La lectura vencio. Lee el documento nuevamente.")



if __name__ == "__main__":

    inicializar()

    if "--admin" in sys.argv:

        crear_personal("administrador")

    elif "--veterinario" in sys.argv:

        crear_personal("veterinario")

    else:

        print("MundoPatitas funcionando en http://localhost:8000")

        app.run(host="127.0.0.1", port=8000, debug=False)