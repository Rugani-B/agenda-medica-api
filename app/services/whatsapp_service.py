# app/services/whatsapp_service.py
"""Avisos automáticos por WhatsApp (Meta Cloud API) aos responsáveis.

Variáveis no .env:
  WHATSAPP_TOKEN            token permanente (gerado no painel da Meta)
  WHATSAPP_PHONE_NUMBER_ID  ID do número remetente (chip 2)
  WHATSAPP_TEMPLATE         nome do modelo aprovado (padrão: aviso_atendimento)
  WHATSAPP_TEMPLATE_LANG    idioma do modelo (padrão: pt_BR)
Sem token/ID configurados, nada é enviado.

Modelo esperado:
  "Olá! Foi registrado um novo {{1}} de {{2}} em {{3}}. Acesse o portal
   da família para ver os detalhes: {{4}}"
"""
import json
import logging
import os
import re
import threading
import urllib.request

from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

_API = "https://graph.facebook.com/v21.0/{pid}/messages"


def _config():
    return (
        os.getenv("WHATSAPP_TOKEN", "").strip(),
        os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
        os.getenv("WHATSAPP_TEMPLATE", "aviso_atendimento").strip(),
        os.getenv("WHATSAPP_TEMPLATE_LANG", "pt_BR").strip(),
    )


def _normalizar(numero: str) -> str | None:
    dig = re.sub(r"\D", "", numero or "")
    if not dig:
        return None
    if not dig.startswith("55") and len(dig) in (10, 11):
        dig = "55" + dig
    return dig if len(dig) >= 12 else None


def _enviar(token, pid, template, lang, para, params):
    corpo = {
        "messaging_product": "whatsapp",
        "to": para,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": lang},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in params],
            }],
        },
    }
    req = urllib.request.Request(
        _API.format(pid=pid),
        data=json.dumps(corpo).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            log.info("WhatsApp enviado para %s (%s)", para, r.status)
    except urllib.error.HTTPError as e:
        log.warning("WhatsApp falhou para %s: %s %s", para, e.code,
                    e.read().decode("utf-8", "ignore"))
    except Exception as e:  # rede, timeout etc.
        log.warning("WhatsApp falhou para %s: %s", para, e)


def notificar_realizado(paciente, tipo: str, data_hora):
    """tipo: 'exame' ou 'consulta'. Envia em segundo plano, sem travar a UI."""
    token, pid, template, lang = _config()
    if not (token and pid) or paciente is None:
        return

    # Lê tudo na thread principal (sessão do SQLAlchemy não é thread-safe)
    from app.ui.tela_responsaveis import _gerar_link
    data_txt = data_hora.strftime("%d/%m/%Y") if data_hora else ""
    destinos = []
    for r in getattr(paciente, "responsaveis", []) or []:
        numero = _normalizar(r.whatsapp or r.telefone)
        if numero:
            destinos.append((numero, _gerar_link(r.id)))
    if not destinos:
        return

    def _job():
        for numero, link in destinos:
            _enviar(token, pid, template, lang, numero,
                    [tipo, paciente_nome, data_txt, link])

    paciente_nome = paciente.nome
    threading.Thread(target=_job, daemon=True).start()
