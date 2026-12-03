# CI con Tekton

Un `git push` a `main` de **equipo4-app** dispara este pipeline:

```
clonar (SHA del commit) → pruebas (pytest) → construir-imagen (Kaniko, tag = SHA) → actualizar-gitops
                                                         │                                  │
                                           Docker Hub: luminarada1/spatitas-frontend:<SHA>   │
                                                                                           ▼
                                                    equipo4-gitops/tienda/kustomization.yaml (newTag)
                                                                                           │
                                                                              Argo CD sincroniza solo
```

Regla del proyecto: **Tekton construye, Argo CD despliega**. El pipeline nunca toca el clúster con `kubectl apply`.

| Archivo | Qué es |
|---|---|
| `10-task-git-clone.yaml` | Clona la rama o el SHA del commit y devuelve el SHA corto |
| `11-task-pruebas.yaml` | `pytest` del servicio; si falla, el pipeline se detiene |
| `12-task-build-push.yaml` | Kaniko construye el `Containerfile` y sube la imagen con tag = SHA |
| `13-task-update-gitops.yaml` | Cambia `newTag` en el repo gitops y hace push |
| `20-pipeline.yaml` | Pipeline `spatitas-ci` que une las 4 tasks |
| `30-triggers.yaml` | TriggerBinding, TriggerTemplate y EventListener (webhook) + permisos |
| `pipelinerun-manual.yaml` | Lanzar el pipeline a mano (plan B) |

## Instalación (una sola vez, en el master)

### 1. Tekton Pipelines, Triggers e Interceptors

Tekton v1.x pide Kubernetes 1.28 o mayor; el clúster tiene 1.31.

```bash
kubectl apply -f https://infra.tekton.dev/tekton-releases/pipeline/previous/v1.15.0/release.yaml
kubectl apply -f https://infra.tekton.dev/tekton-releases/triggers/latest/release.yaml
kubectl apply -f https://infra.tekton.dev/tekton-releases/triggers/latest/interceptors.yaml
kubectl get pods -n tekton-pipelines -w     # esperar a que todo esté Running (Ctrl+C para salir)
```

Si algún link de `infra.tekton.dev` falla, el mismo archivo está en
`https://storage.googleapis.com/tekton-releases/...` (como en el zip de clase).

### 2. PodSecurity privileged (lo marca el zip de clase como CRÍTICO)

Kaniko corre como root; sin esto los pods del pipeline no arrancan.

```bash
kubectl label namespace tekton-pipelines \
  pod-security.kubernetes.io/enforce=privileged \
  pod-security.kubernetes.io/warn=privileged \
  pod-security.kubernetes.io/audit=privileged --overwrite
```

### 3. Secrets (nunca en Git)

```bash
# Docker Hub (Raúl pasa el Access Token por privado)
kubectl create secret docker-registry docker-credentials -n tekton-pipelines \
  --docker-server=https://index.docker.io/v1/ \
  --docker-username=luminarada1 \
  --docker-password='ACCESS_TOKEN_DE_DOCKER_HUB'

# GitHub: token con permiso de escritura en equipo4-gitops
# (GitHub → Settings → Developer settings → Fine-grained tokens → solo el repo equipo4-gitops, Contents: Read and write)
kubectl create secret generic github-token -n tekton-pipelines \
  --from-literal=username=MelMz-04 \
  --from-literal=token='TOKEN_DE_GITHUB'
```

### 4. Tasks, Pipeline y Triggers

```bash
git clone https://github.com/MelMz-04/equipo4-app.git && cd equipo4-app
kubectl apply -f tekton/10-task-git-clone.yaml -f tekton/11-task-pruebas.yaml \
  -f tekton/12-task-build-push.yaml -f tekton/13-task-update-gitops.yaml \
  -f tekton/20-pipeline.yaml -f tekton/30-triggers.yaml
kubectl get task,pipeline,eventlistener -n tekton-pipelines
```

### 5. Primera prueba a mano

```bash
kubectl create -f tekton/pipelinerun-manual.yaml
kubectl get pipelinerun -n tekton-pipelines -w
```

Debe terminar en `Succeeded`. Verificar:
- Docker Hub: aparece `luminarada1/spatitas-frontend:<SHA>`
- equipo4-gitops: hay un commit "ci: frontend -> <SHA>"
- Argo CD sincroniza y el pod del frontend se reinicia con la imagen nueva

Para ver el log de cada paso: `kubectl logs -n tekton-pipelines -l tekton.dev/pipelineRun=<nombre> --all-containers --prefix`
(o `tkn pipelinerun logs --last -f -n tekton-pipelines` si tienen `tkn`).

### 6. Webhook con smee.io (corre en la compu de Mel)

El clúster no es accesible desde internet, así que smee.io recibe el webhook de GitHub
y lo reenvía al EventListener por un port-forward.

```bash
# a) Abrir https://smee.io → "Start a new channel" → copiar la URL (https://smee.io/XXXX)

# b) Terminal 1: exponer el EventListener en la compu
kubectl -n tekton-pipelines port-forward svc/el-spatitas-listener 8080:8080

# c) Terminal 2: reenviar de smee al port-forward (requiere Node.js)
npx smee-client --url https://smee.io/XXXX --target http://localhost:8080
```

d) En GitHub → **equipo4-app → Settings → Webhooks → Add webhook**:
- Payload URL: `https://smee.io/XXXX`
- Content type: `application/json`
- Evento: **Just the push event**

Las dos terminales tienen que quedarse abiertas durante la demo.

## Demo 1 (Raúl)

1. En `frontend/app.py` cambiar `VERSION = "v1.0.0"` por `"v1.1.0"` o el texto de `BANNER`.
2. Commit y push a `main` (desde la web de GitHub también sirve).
3. Enseñar: el PipelineRun nuevo (`kubectl get pipelinerun -n tekton-pipelines -w`), la imagen con el SHA en
   Docker Hub, el commit automático en equipo4-gitops, Argo CD sincronizando y la tienda con el cambio.
   Nadie corre `kubectl apply`.

El pipeline tarda unos minutos (Kaniko + pruebas): mientras corre, se explica cada etapa.

## Problemas comunes

| Síntoma | Solución |
|---|---|
| Pods del pipeline en `CreateContainerConfigError` o rechazados por PodSecurity | Paso 2 |
| `construir-imagen` falla con `UNAUTHORIZED` | Secret `docker-credentials` mal: borrarlo y crearlo de nuevo con el Access Token |
| `actualizar-gitops` falla con `403` / `Authentication failed` | El token de GitHub no tiene escritura en equipo4-gitops |
| El webhook no crea PipelineRun | Revisar que las 2 terminales de smee sigan abiertas y en GitHub → Webhooks → Recent Deliveries |
| PipelineRun en `Pending` mucho tiempo | El PVC del workspace no se crea: revisar `kubectl get pvc -n tekton-pipelines` y el NFS |
