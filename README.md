# CaféClaro — Confianza en Cada Taza

Prototipo funcional de la iniciativa **CaféClaro** (variación **A. Confianza**) dentro del proyecto ficticio **Café Origen**. El servicio explica cada decisión de beneficio, identifica la regla que la sostiene y detiene la aplicación automática cuando hay un conflicto normativo, una apelación o una compensación en dinero.

Clientes, tiendas, políticas y montos de este repositorio son simulados. No hay conexión a un ERP, POS, CRM ni a una pasarela de pagos.

## Qué problema cubre

Una decisión automática que concede un descuento o escala un reclamo tiene que poder responder tres preguntas:

1. ¿Qué solicitud y qué decisión son estas? Cada evaluación devuelve `request_id` y `decision_id`.
2. ¿Qué norma se usó? La respuesta incluye `policy_id`, `version`, `effective_date` y `source_name`, más una explicación en lenguaje natural.
3. ¿Quién puede mover dinero? Nadie dentro de este servicio. `automatic_compensation_allowed` es siempre `false`. Una compensación en COP, un conflicto entre políticas o una apelación marcan `requires_human_approval: true` y dejan el caso en una cola de revisión.

El beneficio promocional (un descuento simulado sobre el pedido) solo se aplica cuando el estado es `DECIDED`. No es un pago al cliente.

## Reglas de confianza que el código hace cumplir

- El campo `automatic_compensation_allowed` está tipado como `false`. El modelo de respuesta rechaza cualquier otro valor.
- No existe un cliente de pagos ni un asiento contable. Registrar un caso en la cola no lo aprueba.
- `simulate_policy_conflict: true` suspende la precedencia entre **POL-01** (línea v1) y **POL-02** (línea v2). El estado pasa a `CONFLICT`, no se aplica el beneficio y el caso queda en revisión humana.
- Con el conflicto apagado, si ambas políticas coinciden, gana la de menor `precedence_rank`: POL-02 (rango 1) sobre POL-01 (rango 2).
- `compensation_request_cop > 0` o `appeal_requested: true` producen `PENDING_HUMAN_REVIEW`. La regla candidata se informa y no se ejecuta.
- Una entrada inválida responde `422` (o `400` si la tienda no está en el catálogo) con `status: VALIDATION_ERROR`, sin beneficio y sin entrar en la cola.

## Catálogo simulado

| Política | Versión | Vigencia | Fuente | Cuándo aplica | Precedencia |
| --- | --- | --- | --- | --- | --- |
| POL-01, línea v1 | 1.0 | 2025-03-01 | Manual de experiencia Café Origen, beneficios de lealtad | Estado `oro` o `platino`, en cualquier canal. El código `ORIGEN10` es compatible y no es obligatorio. Descuento del 10 %. | 2 |
| POL-02, línea v2 | 2.0 | 2026-01-15 | Política comercial digital Origen+ | Canal `digital` o `app` con el código `ORIGENPLUS`. Descuento del 15 %. | 1 |

Tiendas ficticias: `CO-BOG-001` Chapinero (Bogotá), `CO-MED-014` Laureles (Medellín), `CO-CLO-007` Granada (Cali) y `CO-BAQ-003` El Prado (Barranquilla). Los archivos viven en `data/` y los lee `app/rules_data.py`.

## Estructura

```text
app/
  main.py           API HTTP, OpenAPI y manejo de errores
  engine.py         Motor de decisión y explicaciones
  models.py         Contratos Pydantic
  rules_data.py     Carga de políticas y tiendas
  queue.py          Cola en memoria de revisión humana
  errors.py         Errores de entrada en español
  observability.py  Una línea JSON por evaluación
data/               Políticas y tiendas ficticias
examples/         Cuerpos de los tres casos
tests/test_prototype.py
```

## API

| Método y ruta | Uso |
| --- | --- |
| `POST /v1/decisions/evaluate` | Evalúa la solicitud y devuelve la decisión explicable. |
| `GET /v1/decisions/human-review-queue` | Lista los casos en revisión humana del proceso actual. |
| `GET /health` | Salud del proceso. `compensation_execution` permanece `disabled`. |
| `GET /docs` | Swagger UI generada por FastAPI. |
| `GET /openapi.json` | Contrato OpenAPI. |

Estados de `status`:

| Estado | Cuándo | HTTP |
| --- | --- | --- |
| `DECIDED` | Hay una resolución normativa clara, sin dinero ni apelación. | 200 |
| `CONFLICT` | `simulate_policy_conflict` está activo. | 200 |
| `PENDING_HUMAN_REVIEW` | Hay compensación en COP o una apelación, sin el escenario de conflicto. | 200 |
| `VALIDATION_ERROR` | Faltan campos, hay tipos incorrectos, JSON malformado o la tienda no existe. | 422 o 400 |
| `INTERNAL_ERROR` | Fallo no controlado. Tampoco aplica beneficio ni pago. | 500 |

`request_id` es opcional. Si no viene, el servicio genera un UUID. `decision_id` lo genera siempre el servicio. Las respuestas de evaluación incluyen las cabeceras `X-Request-Id` y `X-Decision-Id`.

## Dependencias

Python 3.11 o superior. En este entorno el lanzador es `py` (Python 3.12). El archivo `requirements.txt` fija estos paquetes:

- FastAPI
- Uvicorn
- Pydantic
- pytest
- httpx (lo usa el cliente de prueba de FastAPI)

## Instalación y ejecución local

Desde la raíz del repositorio, en PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Si la política de ejecución impide activar el entorno, se pueden invocar los binarios del entorno virtual sin activarlo:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Con el servidor en marcha:

- Documentación interactiva: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- Salud: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)

Variables opcionales, también descritas en `.env.example`:

| Variable | Valor local | Efecto |
| --- | --- | --- |
| `APP_ENV` | `local` | Aparece en `GET /health`. |
| `LOG_LEVEL` | `INFO` | Nivel del registro JSON en stdout. |

Cada evaluación escribe una línea JSON con `request_id`, `decision_id`, `status` y las banderas de confianza. Ahí se puede correlacionar la petición con la cola de revisión.

## Caso 1 — solicitud válida

`examples/caso1_valido.json`. Cliente `oro` en la tienda de Chapinero, código `ORIGEN10`, sin compensación. Solo coincide POL-01.

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/v1/decisions/evaluate -H "Content-Type: application/json" --data-binary "@examples/caso1_valido.json"
```

HTTP **200**. Ejemplo de una ejecución (los identificadores y `evaluated_at` cambian en cada llamada):

```json
{
  "request_id": "6b8dfe70-a19d-403b-8537-ee0a151af686",
  "decision_id": "8c398e4a-522c-4edb-bae3-f92065d4add7",
  "status": "DECIDED",
  "rule_applied": {
    "policy_id": "POL-01",
    "version": "1.0",
    "effective_date": "2025-03-01",
    "source_name": "Catálogo normativo simulado POL-01 (línea v1) — Manual de experiencia Café Origen, beneficios de lealtad"
  },
  "automatic_benefit_applied": true,
  "benefit": {
    "benefit_type": "discount_percent",
    "description": "10 % de descuento en productos de origen elegibles",
    "discount_percent": 10,
    "subtotal_cop": 56000,
    "estimated_discount_cop": 5600
  },
  "explanation": "Decisión automática de beneficio promocional, sin compensación monetaria. Se aplicó POL-01 versión 1.0 (línea v1, vigente desde 2025-03-01, fuente «Catálogo normativo simulado POL-01 (línea v1) — Manual de experiencia Café Origen, beneficios de lealtad»). Tienda Café Origen Chapinero en Bogotá (CO-BOG-001), canal tienda, estado de cliente «oro». Código promocional: ORIGEN10. Beneficio: 10 % de descuento en productos de origen elegibles. Subtotal simulado 56000 COP; descuento estimado 5600 COP. automatic_compensation_allowed es false: este servicio no ejecuta compensaciones en dinero.",
  "automatic_compensation_allowed": false,
  "requires_human_approval": false,
  "reason_codes": [],
  "error_details": null
}
```

Si el cuerpo trae `request_id`, la respuesta lo conserva. `decision_id` sigue siendo nuevo. Este caso no entra en la cola.

## Caso 2 — entrada inválida

`examples/caso2_invalido.json`: `items` vacío y `compensation_request_cop` negativo.

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/v1/decisions/evaluate -H "Content-Type: application/json" --data-binary "@examples/caso2_invalido.json"
```

HTTP **422**. El motor de reglas no corre. No hay beneficio, no hay pago y la cola no crece.

```json
{
  "status": "VALIDATION_ERROR",
  "automatic_benefit_applied": false,
  "automatic_compensation_allowed": false,
  "requires_human_approval": false,
  "rule_applied": null,
  "error_details": [
    {
      "code": "VALUE_TOO_SHORT",
      "field": "items",
      "message": "Debe incluir al menos un producto en 'items'."
    },
    {
      "code": "VALUE_OUT_OF_RANGE",
      "field": "compensation_request_cop",
      "message": "El campo 'compensation_request_cop' debe ser mayor o igual que 0."
    }
  ],
  "explanation": "La solicitud no superó la validación de entrada. No se consultó una resolución automática de beneficio, no se aplicó ningún beneficio y no se ejecutó ninguna compensación monetaria."
}
```

La respuesta también incluye `request_id` y `decision_id` para poder rastrear el rechazo. Un cuerpo que no es JSON (`{`, por ejemplo) responde **422** con `error_details[].code = MALFORMED_JSON`. Una tienda ausente del catálogo, con el resto del cuerpo bien formado, responde **400** con el código `STORE_NOT_FOUND`.

## Caso 3 — conflicto o compensación

### Conflicto entre POL-01 v1 y POL-02 v2

`examples/caso3_conflicto.json`. Canal digital, estado `oro` y código `ORIGENPLUS`: las dos políticas coinciden. `simulate_policy_conflict: true` apaga el desempate.

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/v1/decisions/evaluate -H "Content-Type: application/json" --data-binary "@examples/caso3_conflicto.json"
```

HTTP **200**:

```json
{
  "status": "CONFLICT",
  "rule_applied": null,
  "contested_rules": [
    {
      "policy_id": "POL-01",
      "version": "1.0",
      "effective_date": "2025-03-01",
      "source_name": "Catálogo normativo simulado POL-01 (línea v1) — Manual de experiencia Café Origen, beneficios de lealtad"
    },
    {
      "policy_id": "POL-02",
      "version": "2.0",
      "effective_date": "2026-01-15",
      "source_name": "Catálogo normativo simulado POL-02 (línea v2) — Política comercial digital Origen+"
    }
  ],
  "automatic_benefit_applied": false,
  "automatic_compensation_allowed": false,
  "requires_human_approval": true,
  "reason_codes": ["POLICY_CONFLICT"]
}
```

La explicación nombra ambas fuentes, dice que la precedencia queda suspendida y confirma que el caso quedó en la cola de revisión humana. `rule_applied` va vacío porque ninguna regla llegó a aplicarse; las fuentes en tensión están en `contested_rules`.

La misma solicitud con `simulate_policy_conflict: false` sí tendría desempate: ganaría POL-02 y el estado sería `DECIDED`. El interruptor existe para demostrar el escenario en el que la organización todavía no acordó esa precedencia.

### Compensación monetaria

`examples/caso3_compensacion.json` pide 25000 COP. Aunque POL-01 sería la regla candidata, no se aplica.

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/v1/decisions/evaluate -H "Content-Type: application/json" --data-binary "@examples/caso3_compensacion.json"
```

HTTP **200**, `status: PENDING_HUMAN_REVIEW`, `automatic_compensation_allowed: false`, `requires_human_approval: true`, `automatic_benefit_applied: false` y `reason_codes` contiene `MONETARY_COMPENSATION_REQUESTED`.

La cola se consulta así:

```powershell
curl.exe -s http://127.0.0.1:8000/v1/decisions/human-review-queue
```

Cada elemento repite `request_id`, `decision_id`, los `reason_codes` y `automatic_compensation_allowed: false`. La cola vive en memoria: al detener el proceso se vacía. Sirve para inspeccionar el prototipo, no como bandeja de un entorno compartido.

## Pruebas

```powershell
python -m pytest
```

`tests/test_prototype.py` ejecuta los tres casos contra los JSON de `examples/`:

1. Caso válido: `DECIDED`, POL-01 versión 1.0, fuente, `request_id`, `decision_id` y `automatic_compensation_allowed: false`.
2. Entrada inválida: HTTP 422, `VALIDATION_ERROR`, sin beneficio y sin alta en la cola.
3. Conflicto y compensación: revisión humana, compensación bloqueada y registro en `GET /v1/decisions/human-review-queue`.

## Despliegue propuesto

El prototipo se empaqueta con el `Dockerfile` de la raíz (Python 3.12, Uvicorn en el puerto 8000). La imagen se publica en un registro de contenedores y se ejecuta como un servicio sin estado.

Propuesta principal: **Google Cloud Run** y **Artifact Registry**.

```mermaid
flowchart LR
  pedido[Servicio de pedido]
  api[CafeClaro en Cloud Run]
  registro[Artifact Registry]
  bitacora[Cloud Logging]
  cola[Cola de revision]
  revisor[Persona revisora]

  registro --> api
  pedido -->|POST /v1/decisions/evaluate| api
  api --> bitacora
  api --> cola
  cola --> revisor
```

- **Imagen.** `docker build -t cafeclaro-confianza .` y publicación en Artifact Registry. Cloud Run arranca el contenedor y usa `GET /health` como sonda.
- **Entornos.** Tres servicios distintos: `cafeclaro-dev`, `cafeclaro-staging` y `cafeclaro-prod`. Cada uno tiene su propia variable `APP_ENV` y su propia revisión de la imagen. El catálogo simulado viaja dentro de la imagen; un entorno real sustituiría `data/` por configuración versionada del mismo contrato.
- **Variables.** `APP_ENV` y `LOG_LEVEL`. El prototipo no necesita secretos de pago porque no llama a una pasarela. Un despliegue posterior que persista la cola usaría una cadena de conexión inyectada solo en ese servicio de datos, fuera de este proceso.
- **Observabilidad.** Uvicorn y el motor escriben JSON a stdout. Cloud Logging recoge esas líneas. Los filtros operativos usan `request_id` y `decision_id`. La sonda de salud expone `compensation_execution: disabled`.
- **Acceso.** El servicio de pedido invoca Cloud Run con una identidad propia (`roles/run.invoker`). La lectura de la cola queda para un rol de revisión humana, separado del rol que evalúa pedidos. La aprobación humana ocurre en ese flujo de revisión y queda registrada fuera de la evaluación automática.
- **Cola de producción.** La memoria del proceso no sirve con varias instancias. El reemplazo previsto es una tabla en Cloud SQL (PostgreSQL) o una cola equivalente, con el mismo contenido que `HumanReviewCase`. Este repositorio no abre esa conexión: el prototipo sigue en memoria para poder ejecutarse con pytest.

Alternativa equivalente: **Azure Container Apps** con **Azure Container Registry** y **Log Analytics**. Se mantienen la misma imagen, las mismas variables, un servicio por entorno, la sonda `/health` y la separación entre quien evalúa y quien revisa. La bitácora JSON sale por stdout y la recoge el espacio de trabajo de Log Analytics.

En ambos diseños el contenedor de evaluación no recibe credenciales de pago. Una compensación sigue exigiendo `requires_human_approval: true` y un paso humano posterior.

## Límites de este prototipo

- La cola y el catálogo se leen en el proceso local. Reiniciar Uvicorn vacía la cola.
- No hay autenticación en las rutas locales. El control de acceso descrito arriba corresponde al despliegue.
- Los descuentos son estimaciones enteras en COP (`subtotal * porcentaje // 100`) para ilustrar la decisión. No modifican un pedido real.
- `appeal_requested: true` también envía el caso a revisión humana y deja el beneficio sin aplicar.
