import mongomock
import pytest

from app import create_app


@pytest.fixture
def cliente():
    db = mongomock.MongoClient().db
    db.productos.insert_many([
        {"_id": "P001", "nombre": "Croquetas", "categoria": "alimento", "precio": 350.0, "existencia": 10},
        {"_id": "P002", "nombre": "Pelota", "categoria": "juguetes", "precio": 80.0, "existencia": 2},
    ])
    return create_app(db).test_client()


def test_health(cliente):
    assert cliente.get("/health").json["status"] == "ok"


def test_listar_y_filtrar(cliente):
    assert len(cliente.get("/productos").json) == 2
    assert [p["id"] for p in cliente.get("/productos?categoria=juguetes").json] == ["P002"]


def test_obtener_y_404(cliente):
    assert cliente.get("/productos/P001").json["nombre"] == "Croquetas"
    assert cliente.get("/productos/NOEXISTE").status_code == 404


def test_descontar_existencia(cliente):
    assert cliente.post("/productos/P001/descontar", json={"cantidad": 3}).json["existencia"] == 7
    assert cliente.post("/productos/P002/descontar", json={"cantidad": 5}).status_code == 409


def test_metricas(cliente):
    cliente.get("/productos")
    texto = cliente.get("/metrics").get_data(as_text=True)
    assert "http_requests_total" in texto
    assert "http_request_duration_seconds_bucket" in texto
    assert "productos_existencia_baja 1.0" in texto


def test_chaos_genera_500(cliente):
    cliente.post("/chaos?rate=1")
    assert cliente.get("/productos").status_code == 500
    cliente.post("/chaos?rate=0")
    assert cliente.get("/productos").status_code == 200
