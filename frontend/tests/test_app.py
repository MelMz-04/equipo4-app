import pytest

import app as modulo
from app import create_app

PRODUCTOS = [{"id": "P001", "nombre": "Croquetas", "descripcion": "Adulto 4 kg", "categoria": "alimento",
              "precio": 350.0, "existencia": 5}]


def falso_backend(metodo, url, **kw):
    if url.endswith("/productos"):
        return 200, PRODUCTOS
    if url.endswith("/ordenes") and metodo == "POST":
        return 201, {"id": "abc123"}
    if "/ordenes/" in url:
        return 200, {"id": "abc123", "cliente": "Vale", "estado": "creada", "total": 350.0,
                     "items": [{"nombre": "Croquetas", "cantidad": 1, "subtotal": 350.0}]}
    if url.endswith("/disponibilidad"):
        return 200, {"fecha": "2026-12-04", "capacidad": 8, "ocupadas": 0, "libres": ["09:00"], "llena": False}
    if url.endswith("/servicios"):
        return 200, {"servicios": {"bano": {"nombre": "Baño", "precio": 250}}}
    if url.endswith("/citas"):
        return (201, {"mascota": "Luna", "fecha": "2026-12-04", "hora": "09:00"}) if metodo == "POST" else (200, [])
    return 404, {}


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(modulo, "backend", falso_backend)
    return create_app().test_client()


def test_health(cliente):
    assert cliente.get("/health").status_code == 200


def test_flujo_catalogo_carrito_pedido(cliente):
    assert "Croquetas" in cliente.get("/").get_data(as_text=True)
    cliente.post("/carrito/agregar", data={"producto_id": "P001", "nombre": "Croquetas", "precio": "350"})
    assert "350.00" in cliente.get("/carrito").get_data(as_text=True)
    r = cliente.post("/pedido", data={"cliente": "Vale"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/pedido/abc123")
    assert "Pedido generado" in cliente.get("/pedido/abc123").get_data(as_text=True)


def test_citas(cliente):
    assert "Agendar cita" in cliente.get("/citas").get_data(as_text=True)
    r = cliente.post("/citas", data={"mascota": "Luna", "dueno": "Mel", "telefono": "55", "servicio": "bano",
                                     "fecha": "2026-12-04", "hora": "09:00"}, follow_redirects=True)
    assert "Cita agendada" in r.get_data(as_text=True)


def test_catalogo_caido_responde_502(monkeypatch):
    monkeypatch.setattr(modulo, "backend", lambda metodo, url, **kw: (500, {"error": "error interno"}))
    r = create_app().test_client().get("/")
    assert r.status_code == 502
    assert "no está disponible" in r.get_data(as_text=True)


def test_metricas(cliente):
    cliente.get("/")
    assert "http_requests_total" in cliente.get("/metrics").get_data(as_text=True)
