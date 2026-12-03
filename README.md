# S-Patitas · repo de la aplicación

Estética y tienda de mascotas (Proyecto 4, DevOps 2026, FI UNAM).
Este repo tiene el **código**. Los manifiestos que despliega Argo CD están en `spatitas-gitops`.

## Microservicios

| Servicio | Qué hace | Métrica de negocio |
|---|---|---|
| `frontend` | Tienda web: catálogo, carrito, pedido y agenda de citas | `frontend_pedidos_enviados_total` |
| `svc-productos` | Catálogo e inventario (MongoDB `productos`) | `productos_existencia_baja` |
| `svc-ordenes` | Genera y guarda pedidos (MongoDB `ordenes`) | `ordenes_creadas_total`, `ordenes_monto_pesos_total` |
| `svc-citas` | **Distintivo:** agenda de citas de estética (MongoDB `citas`) | `citas_hoy` vs `citas_capacidad_diaria` |

Todos exponen:
- `GET /health` → liveness y readiness probes
- `GET /metrics` → Prometheus (`http_requests_total` por código, `http_request_duration_seconds` histograma y métricas de negocio)
- `POST /chaos?rate=0.5` → hace fallar el 50 % de las peticiones con 500 (demo de observabilidad). `rate=0` lo apaga.
- Logs JSON en stdout con `level`, `service` y `trace_id`
- Trazas OpenTelemetry por OTLP si existe `OTEL_EXPORTER_OTLP_ENDPOINT` (Jaeger o Tempo: solo cambia el endpoint)

Flujo de una compra (lo que se ve en la traza):
`frontend → svc-ordenes → svc-productos → MongoDB`

## Estructura

```
frontend/        app.py, templates/, obs.py, Containerfile, tests/
svc-productos/   app.py, obs.py, Containerfile, tests/
svc-ordenes/     app.py, obs.py, Containerfile, tests/
svc-citas/       app.py, obs.py, Containerfile, tests/
tekton/          Tasks, Pipeline, TriggerTemplate, EventListener (pendiente)
```

`obs.py` es igual en los 4 servicios (cada imagen se construye solo con su carpeta).

## Probar en local

```bash
cd svc-citas
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

## Construir y publicar una imagen a mano

```bash
cd svc-productos
podman build -t TU_USUARIO/spatitas-svc-productos:inicial -f Containerfile .
podman push TU_USUARIO/spatitas-svc-productos:inicial
```

En el pipeline de Tekton esto lo hace Kaniko con `tag = SHA del commit`.

## Demo 1 (cambio visible)

En `frontend/app.py` cambiar `VERSION` o `BANNER`, hacer commit y push.
Tekton construye la imagen y actualiza el tag en `spatitas-gitops`. Después Argo CD sincroniza.
