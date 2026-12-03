"""svc-citas: agenda de citas de estética (microservicio distintivo del proyecto 4).

Métrica de negocio: citas agendadas por día (citas_hoy).
Alerta de negocio: agenda del día llena (citas_hoy >= citas_capacidad_diaria).
"""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from bson import ObjectId
from flask import Flask, abort, jsonify, request
from prometheus_client import Counter, Gauge
from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

import obs

TZ = ZoneInfo(os.getenv("TZ_TIENDA", "America/Mexico_City"))
# Con menos horarios (ConfigMap) se llena la agenda rápido para la demo de la alerta.
HORARIOS = [h.strip() for h in os.getenv(
    "CITAS_HORARIOS", "09:00,10:00,11:00,12:00,13:00,14:00,15:00,16:00").split(",") if h.strip()]
SERVICIOS = {
    "bano": {"nombre": "Baño", "precio": 250},
    "corte": {"nombre": "Corte de pelo", "precio": 300},
    "unas": {"nombre": "Corte de uñas", "precio": 120},
    "completo": {"nombre": "Estética completa", "precio": 500},
}

CITAS_AGENDADAS = Counter("citas_agendadas_total", "Citas agendadas", ["servicio"])
CITAS_RECHAZADAS = Counter("citas_rechazadas_total", "Citas rechazadas", ["motivo"])
CITAS_HOY = Gauge("citas_hoy", "Citas agendadas para el día de hoy")
CAPACIDAD = Gauge("citas_capacidad_diaria", "Lugares de agenda disponibles por día")


def conectar():
    cliente = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"), serverSelectionTimeoutMS=3000)
    return cliente[os.getenv("MONGO_DB", "spatitas")]


def hoy():
    return datetime.now(TZ).date().isoformat()


def limpiar(c):
    c = dict(c)
    c["id"] = str(c.pop("_id"))
    return c


def create_app(db=None):
    app = Flask(__name__)
    log = obs.setup(app)
    col = (db if db is not None else conectar())["citas"]
    estado = {"indice": False}
    CAPACIDAD.set(len(HORARIOS))

    def asegurar_indice():
        if not estado["indice"]:
            col.create_index([("fecha", ASCENDING), ("hora", ASCENDING)], unique=True)
            estado["indice"] = True

    obs.al_hacer_scrape(app, lambda: CITAS_HOY.set(col.count_documents({"fecha": hoy()})))

    def rechazar(motivo, mensaje, codigo):
        CITAS_RECHAZADAS.labels(motivo).inc()
        log.warning("Cita rechazada (%s): %s", motivo, mensaje)
        return {"error": mensaje}, codigo

    @app.get("/servicios")
    def servicios():
        return {"servicios": SERVICIOS, "horarios": HORARIOS}

    @app.get("/disponibilidad")
    def disponibilidad():
        fecha = request.args.get("fecha", hoy())
        ocupadas = {c["hora"] for c in col.find({"fecha": fecha}, {"hora": 1})}
        libres = [h for h in HORARIOS if h not in ocupadas]
        return {"fecha": fecha, "capacidad": len(HORARIOS), "ocupadas": len(ocupadas),
                "libres": libres, "llena": not libres}

    @app.get("/citas")
    def listar():
        fecha = request.args.get("fecha", hoy())
        return jsonify([limpiar(c) for c in col.find({"fecha": fecha}).sort("hora", 1)])

    @app.post("/citas")
    def crear():
        d = request.get_json(silent=True) or {}
        faltan = [k for k in ("mascota", "dueno", "telefono", "servicio", "fecha", "hora") if not str(d.get(k, "")).strip()]
        if faltan:
            return rechazar("datos", f"faltan campos: {', '.join(faltan)}", 400)
        if d["servicio"] not in SERVICIOS:
            return rechazar("datos", "servicio inválido", 400)
        if d["hora"] not in HORARIOS:
            return rechazar("datos", "horario inválido", 400)
        try:
            if date.fromisoformat(d["fecha"]).isoformat() < hoy():
                return rechazar("datos", "no se puede agendar en una fecha pasada", 400)
        except ValueError:
            return rechazar("datos", "fecha inválida (usa AAAA-MM-DD)", 400)

        cita = {k: str(d[k]).strip() for k in ("mascota", "dueno", "telefono", "servicio", "fecha", "hora")}
        cita["especie"] = str(d.get("especie", "perro")).strip()
        cita["precio"] = SERVICIOS[cita["servicio"]]["precio"]
        asegurar_indice()
        try:
            cid = col.insert_one(cita).inserted_id
        except DuplicateKeyError:
            return rechazar("ocupado", f"el horario {cita['hora']} del {cita['fecha']} ya está ocupado", 409)
        CITAS_AGENDADAS.labels(cita["servicio"]).inc()
        ocupadas = col.count_documents({"fecha": cita["fecha"]})
        log.info("Cita %s agendada: %s (%s) el %s a las %s", cid, cita["mascota"], cita["servicio"], cita["fecha"], cita["hora"])
        if ocupadas >= len(HORARIOS):
            log.warning("Agenda llena para el %s", cita["fecha"])
        cita["_id"] = cid
        return limpiar(cita), 201

    @app.delete("/citas/<cid>")
    def cancelar(cid):
        r = col.delete_one({"_id": ObjectId(cid)}) if ObjectId.is_valid(cid) else None
        if not r or not r.deleted_count:
            abort(404, description="cita no encontrada")
        log.info("Cita %s cancelada", cid)
        return {"ok": True}

    return app
