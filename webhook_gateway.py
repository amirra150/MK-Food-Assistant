"""Public test ingress: only Meta's signed webhook, never customer UI or operator API."""
from fastapi import FastAPI
from whatsapp_adapter import router

app = FastAPI(
    title="MK Food Assistant — test webhook",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    redirect_slashes=False,
)
app.state.public_webhook = True
app.include_router(router)
