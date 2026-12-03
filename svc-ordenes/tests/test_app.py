import mongomock
import pytest

import app as modulo
from app import create_app

CATALOGO = {"P001": {"id": "P001", "nombre": "Croquetas", "precio": 350.0, "existencia": 5}}


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(modulo, "obtener_producto", lambda pid: CATALOGO.get(pid))
    monkeypatch.setattr(modulo, "descontar_existencia", lambda pid, c: True)
    return create_app(mongomock.MongoClient().db).test_client()


def test_health(cliente):
    assert cliente.get("/health").status_code == 200


def test_crear_y_consultar_pedido(cliente):
    r = cliente.post("/ordenes", json={"cliente": "Vale", "items": [{"producto_id": "P001", "cantidad": 2}]})
    assert r.status_code == 201
    assert r.json["total"] == 700.0
    assert cliente.get(f"/ordenes/{r.json['id']}").json["cliente"] == "Vale"
    assert len(cliente.get("/ordenes").json) == 1


def test_validaciones(cliente):
    assert cliente.post("/ordenes", json={}).status_code == 400
    assert cliente.post("/ordenes", json={"cliente": "x", "items": [{"producto_id": "NO"}]}).status_code == 400
    assert cliente.post("/ordenes", json={"cliente": "x", "items": [{"producto_id": "P001", "cantidad": 99}]}).status_code == 409
    assert cliente.get("/ordenes/no-es-id").status_code == 404


def test_metricas(cliente):
    cliente.post("/ordenes", json={"cliente": "Vale", "items": [{"producto_id": "P001", "cantidad": 1}]})
    texto = cliente.get("/metrics").get_data(as_text=True)
    assert "ordenes_creadas_total" in texto
    assert 'http_requests_total{code="201"' in texto
