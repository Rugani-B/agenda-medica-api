from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from api.routers import familia, medico, consentimento, assistente
from api.database import SessionLocal
from app.services.whatsapp_service import iniciar_agendador_sexta

app = FastAPI(title="Agenda Médica")
app.mount("/static", StaticFiles(directory="api/static"), name="static")
app.include_router(familia.router)
app.include_router(medico.router)
app.include_router(consentimento.router)
app.include_router(assistente.router)


@app.on_event("startup")
def _agendador_whatsapp():
    # Toda sexta às 18h (Brasília): resumo de adesão aos responsáveis
    iniciar_agendador_sexta(SessionLocal, hora=18)
