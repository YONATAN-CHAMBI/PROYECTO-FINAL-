PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    correo TEXT NOT NULL UNIQUE COLLATE NOCASE,
    clave TEXT NOT NULL,
    rol TEXT NOT NULL DEFAULT 'cliente'
        CHECK (rol IN ('cliente','administrador','veterinario'))
);

CREATE TABLE IF NOT EXISTS mascotas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente INTEGER NOT NULL REFERENCES usuarios(id),
    nombre TEXT NOT NULL,
    especie TEXT NOT NULL,
    raza TEXT,
    foto TEXT
);

CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    categoria TEXT NOT NULL,
    precio INTEGER NOT NULL CHECK (precio >= 0),
    stock INTEGER NOT NULL CHECK (stock >= 0),
    foto TEXT,
    activo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS servicios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL UNIQUE,
    precio INTEGER NOT NULL CHECK (precio >= 0)
);

CREATE TABLE IF NOT EXISTS citas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mascota INTEGER NOT NULL REFERENCES mascotas(id),
    servicio INTEGER NOT NULL REFERENCES servicios(id),
    fecha TEXT NOT NULL,
    hora TEXT NOT NULL,
    motivo TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'Pendiente'
        CHECK (estado IN ('Pendiente','Confirmada','Atendida','Cancelada'))
);

CREATE TABLE IF NOT EXISTS historial (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mascota INTEGER NOT NULL REFERENCES mascotas(id),
    profesional INTEGER NOT NULL REFERENCES usuarios(id),
    tipo TEXT NOT NULL,
    descripcion TEXT NOT NULL,
    fecha TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ventas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente INTEGER NOT NULL REFERENCES usuarios(id),
    total INTEGER NOT NULL CHECK (total >= 0),
    estado TEXT NOT NULL DEFAULT 'Pendiente'
        CHECK (estado IN ('Pendiente','Pagada','Entregada','Cancelada')),
    fecha TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS detalle_ventas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    venta INTEGER NOT NULL REFERENCES ventas(id),
    producto INTEGER NOT NULL REFERENCES productos(id),
    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
    precio INTEGER NOT NULL CHECK (precio >= 0)
);

CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    correo TEXT NOT NULL,
    mensaje TEXT NOT NULL,
    estado TEXT DEFAULT 'Pendiente',
    fecha TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_mascotas_cliente ON mascotas(cliente);
CREATE INDEX IF NOT EXISTS idx_citas_fecha ON citas(fecha);
CREATE INDEX IF NOT EXISTS idx_ventas_cliente ON ventas(cliente);

CREATE TABLE IF NOT EXISTS notificaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    mensaje TEXT NOT NULL,
    enlace TEXT NOT NULL,
    leida INTEGER NOT NULL DEFAULT 0 CHECK(leida IN (0,1)),
    fecha TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(cliente) REFERENCES usuarios(id)
);

CREATE INDEX IF NOT EXISTS idx_notificaciones_cliente
ON notificaciones(cliente, leida, id);

CREATE TRIGGER IF NOT EXISTS aviso_cita_nueva
AFTER INSERT ON citas
BEGIN

    INSERT INTO notificaciones(cliente,tipo,mensaje,enlace)

    SELECT cliente,
           'Cita',
           'Tu solicitud de cita fue registrada correctamente.',
           '/cuenta.html#citas'

    FROM mascotas
    WHERE id=NEW.mascota;

END;


CREATE TRIGGER IF NOT EXISTS aviso_estado_cita
AFTER UPDATE OF estado ON citas
WHEN OLD.estado IS NOT NEW.estado
BEGIN

    INSERT INTO notificaciones(cliente,tipo,mensaje,enlace)

    SELECT cliente,
           'Cita',
           'La cita de ' || nombre || ' ahora esta: ' || NEW.estado,
           '/cuenta.html#citas'

    FROM mascotas
    WHERE id=NEW.mascota;

END;


CREATE TRIGGER IF NOT EXISTS aviso_pedido_nuevo
AFTER INSERT ON ventas
BEGIN

    INSERT INTO notificaciones(cliente,tipo,mensaje,enlace)

    VALUES (
        NEW.cliente,
        'Pedido',
        'Tu pedido N. ' || NEW.id || ' fue registrado.',
        '/cuenta.html#pedidos'
    );

END;


CREATE TRIGGER IF NOT EXISTS aviso_estado_pedido
AFTER UPDATE OF estado ON ventas
WHEN OLD.estado IS NOT NEW.estado
BEGIN

    INSERT INTO notificaciones(cliente,tipo,mensaje,enlace)

    VALUES (
        NEW.cliente,
        'Pedido',
        'El pedido N. ' || NEW.id || ' ahora esta: ' || NEW.estado,
        '/cuenta.html#pedidos'
    );

END;
