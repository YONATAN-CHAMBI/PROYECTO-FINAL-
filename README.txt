MUNDOPATITAS
Veterinaria y tienda de mascotas

PROYECTO INTEGRADOR FINAL
Fundamentos de Desarrollo Web
Instituto de Educacion Superior Publico Juli
Estudiante: Yonatan Jose Chambi Chucuya

1. DESCRIPCION

Sistema web para consultar servicios veterinarios,
registrar mascotas, solicitar citas, comprar productos
y administrar clientes, pedidos e inventario.

2. TECNOLOGIAS

HTML5: estructura de las paginas.
CSS3: diseno y adaptacion a diferentes pantallas.
Flexbox y Grid: distribucion de componentes.
Python y Flask: funcionamiento del servidor.
SQLite: almacenamiento de registros.

El proyecto no utiliza PHP ni JavaScript.

3. ARCHIVOS PRINCIPALES

index.html: pagina principal.
servicios.html: servicios veterinarios.
tienda.html: catalogo de productos.
citas.html: citas veterinarias.
carrito.html: interfaz del carrito.
registro.html: pagina de registro.
login.html: pagina de inicio de sesion.
contacto.html: pagina de contacto.
galeria.html: galeria de imagenes.
consejos.html: consejos para mascotas.
nosotros.html: informacion de la veterinaria.
logout.html: pagina de cierre de sesion.

servidor.py: rutas, formularios dinamicos, sesiones,
validaciones y operaciones de la base de datos.

base_datos.sql: estructura SQL.
veterinaria.db: almacenamiento SQLite local.
assets/css/estilos.css: diseno visual.
assets/img: recursos fotograficos.

4. TIPOS DE USUARIO

Visitante:
Consulta paginas, servicios y productos.

Cliente registrado:
Gestiona mascotas, citas, compras y notificaciones.

Administrador:
Gestiona clientes, productos, servicios, inventario,
pedidos, citas y mensajes.

Veterinario:
Gestiona las operaciones clinicas autorizadas.

5. EJECUCION LOCAL

Instalar Python y Flask.

Comando para instalar Flask:

py -m pip install flask

Comando para iniciar el servidor:

py -m flask --app servidor:app run --host 127.0.0.1 --port 8002 --reload

Pagina principal:

http://127.0.0.1:8002/

Acceso de clientes:

http://127.0.0.1:8002/login.html

Acceso administrativo:

http://127.0.0.1:8002/acceso-personal.html

6. BASE DE DATOS

El sistema utiliza tablas relacionadas para usuarios,
mascotas, citas, servicios, productos, ventas,
detalle de ventas, mensajes, historial y notificaciones.

7. CONSIDERACIONES

El proyecto funciona mediante un servidor local.
Los precios iniciales son referenciales.
Los pagos se confirman administrativamente.
No deben publicarse contrasenas ni datos personales.
El servidor de desarrollo no esta destinado a produccion.