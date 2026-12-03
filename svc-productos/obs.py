"""Observabilidad común para todos los servicios de S-Patitas.

- Logs en stdout en formato JSON con nivel, servicio y trace_id.
- Métricas Prometheus en /metrics: peticiones por código HTTP y latencia (histograma).
- Trazas con OpenTelemetry exportadas por OTLP (Jaeger o Tempo: solo cambia el endpoint).
- /chaos para provocar errores 5xx en la demo de observabilidad.

Este archivo es idéntico en los 4 servicios (cada imagen se construye con su propia carpeta).
"""
import json
import logging
import os
import random
import sys
import time

from flask import Response, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from werkzeug.exceptions import HTTPException

SERVICE = os.getenv("SERVICE_NAME", "desconocido")

# Prometheus agrega solo las etiquetas namespace, service y pod del target,
# por eso aquí no repetimos "service" (chocaría con la del ServiceMonitor).
REQUESTS = Counter(
    "http_requests_total",
    "Peticiones HTTP totales por método, ruta y código",
    ["method", "endpoint", "code"],
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Latencia de las peticiones HTTP",
    ["endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)

_IGNORAR = ("/metrics", "/health", "/chaos")


def trace_id_actual():
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            return format(ctx.trace_id, "032x")
    except Exception:
        pass
    return ""


class JsonFormatter(logging.Formatter):
    def format(self, record):
        datos = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "service": SERVICE,
            "message": record.getMessage(),
            "trace_id": trace_id_actual(),
        }
        if record.exc_info:
            datos["exception"] = self.formatException(record.exc_info)
        return json.dumps(datos, ensure_ascii=False)


def setup_logging():
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    return logging.getLogger(SERVICE)


def setup_tracing(app):
    """Activa OpenTelemetry solo si hay endpoint OTLP configurado (ConfigMap)."""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if not endpoint:
        return
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.flask import FlaskInstrumentor
    from opentelemetry.instrumentation.pymongo import PymongoInstrumentor
    from opentelemetry.instrumentation.requests import RequestsInstrumentor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
        trace.set_tracer_provider(provider)
        RequestsInstrumentor().instrument()
        PymongoInstrumentor().instrument()
    FlaskInstrumentor().instrument_app(app, excluded_urls="health,metrics")


def setup_metrics(app, log):
    app.config.setdefault("ANTES_DE_SCRAPE", [])
    app.config.setdefault("CHAOS_RATE", float(os.getenv("CHAOS_RATE", "0")))

    @app.before_request
    def _inicio():
        g._inicio = time.perf_counter()
        if request.path not in _IGNORAR and random.random() < app.config["CHAOS_RATE"]:
            raise RuntimeError("Falla provocada (chaos) para la demo")

    @app.after_request
    def _registrar(resp):
        if request.path in _IGNORAR:
            return resp
        endpoint = request.url_rule.rule if request.url_rule else "no_encontrado"
        REQUESTS.labels(request.method, endpoint, str(resp.status_code)).inc()
        LATENCY.labels(endpoint).observe(time.perf_counter() - getattr(g, "_inicio", time.perf_counter()))
        return resp

    @app.errorhandler(Exception)
    def _error(e):
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        log.error("Error no controlado en %s %s: %s", request.method, request.path, e, exc_info=True)
        return jsonify(error="error interno", trace_id=trace_id_actual()), 500

    @app.get("/metrics")
    def metrics():
        for fn in app.config["ANTES_DE_SCRAPE"]:
            try:
                fn()
            except Exception as e:  # la BD caída no debe tumbar /metrics
                log.warning("No se pudieron actualizar métricas de negocio: %s", e)
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    @app.get("/health")
    def health():
        return {"status": "ok", "service": SERVICE}

    @app.post("/chaos")
    def chaos():
        """POST /chaos?rate=0.5 -> 50% de peticiones fallan con 500. rate=0 lo apaga."""
        app.config["CHAOS_RATE"] = max(0.0, min(1.0, float(request.args.get("rate", "0"))))
        log.warning("Chaos ajustado a %.0f%%", app.config["CHAOS_RATE"] * 100)
        return {"chaos_rate": app.config["CHAOS_RATE"]}


def setup(app):
    log = setup_logging()
    setup_tracing(app)
    setup_metrics(app, log)
    return log


def al_hacer_scrape(app, fn):
    """Registra una función que actualiza Gauges de negocio justo antes de cada scrape."""
    app.config.setdefault("ANTES_DE_SCRAPE", []).append(fn)
