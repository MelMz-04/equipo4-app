import mongomock
import pytest

import app as modulo
from app import create_app


@pytest.fixture
def cliente():
    return create_app(mongomock.MongoClient().db).test_client()


def cita(hora, fecha=None):
    return {"mascota": "Firulais", "dueno": "Raúl", "telefono": "5512345678", "servicio": "bano",
            "fecha": fecha or modulo.hoy(), "hora": hora}


def test_health(cliente):
    assert cliente.get("/health").status_code == 200


def test_agendar_y_horario_ocupado(cliente):
    assert cliente.post("/citas", json=cita("09:00")).status_code == 201
    assert cliente.post("/citas", json=cita("09:00")).status_code == 409
    assert len(cliente.get("/citas").json) == 1


def test_validaciones(cliente):
    assert cliente.post("/citas", json={}).status_code == 400
    assert cliente.post("/citas", json=cita("03:00")).status_code == 400
    assert cliente.post("/citas", json=cita("09:00", "2020-01-01")).status_code == 400


def test_agenda_llena_y_metricas(cliente):
    for h in modulo.HORARIOS:
        assert cliente.post("/citas", json=cita(h)).status_code == 201
    disp = cliente.get("/disponibilidad").json
    assert disp["llena"] is True and disp["libres"] == []
    texto = cliente.get("/metrics").get_data(as_text=True)
    assert f"citas_hoy {float(len(modulo.HORARIOS))}" in texto
    assert f"citas_capacidad_diaria {float(len(modulo.HORARIOS))}" in texto


def test_cancelar(cliente):
    cid = cliente.post("/citas", json=cita("10:00")).json["id"]
    assert cliente.delete(f"/citas/{cid}").status_code == 200
    assert cliente.delete(f"/citas/{cid}").status_code == 404
