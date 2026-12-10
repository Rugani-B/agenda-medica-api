# app/services/whatsapp_service.py
"""Avisos automáticos por WhatsApp (Meta Cloud API) aos responsáveis.

Variáveis de ambiente (.env do desktop e, para o resumo de sexta, Railway):
  WHATSAPP_TOKEN            token permanente (gerado no painel da Meta)
  WHATSAPP_PHONE_NUMBER_ID  ID do número remetente (chip 2)
  WHATSAPP_TEMPLATE         nome do modelo aprovado (padrão: aviso_atendimento)
  WHATSAPP_TEMPLATE_LANG    idioma do modelo (padrão: pt_BR)
  API_BASE_URL              endereço do portal (para o link da mensagem)
Sem token/ID configurados, nada é enviado.

Modelo esperado:
  "Olá! Foi registrado um novo {{1}} de {{2}} em {{3}}. Acesse o portal
   da família para ver os detalhes: {{4}}"
"""
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger(__name__)

_API = "https://graph.facebook.com/v21.0/{pid}/messages"
_FUSO_BR = timezone(timedelta(hours=-3))   # Brasília (sem horário de verão)

# Evita enxurrada: mesmo aviso p/ mesmo paciente em até 2 min é enviado uma vez
# (ex.: anexar 5 arquivos de uma vez gera 1 mensagem).
_DEDUP_SEG = 120
_recentes: dict = {}
_lock = threading.Lock()


def _config():
    return (
        os.getenv("WHATSAPP_TOKEN", "").strip(),
        os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
        os.getenv("WHATSAPP_TEMPLATE", "aviso_atendimento").strip(),
        os.getenv("WHATSAPP_TEMPLATE_LANG", "pt_BR").strip(),
    )


def gerar_link(responsavel_id: int) -> str:
    """Mesmo link da tela Responsáveis (pede a senha e abre o paciente)."""
    secret = os.getenv("SECRET_KEY", "chave-secreta-padrao")
    base = os.getenv("API_BASE_URL",
                     "https://agenda-medica-api-production.up.railway.app").rstrip("/")
    token = hashlib.sha256(f"{responsavel_id}:{secret}".encode()).hexdigest()[:32]
    return f"{base}/familia/?token={token}&responsavel_id={responsavel_id}"


def _normalizar(numero: str):
    dig = re.sub(r"\D", "", numero or "")
    if not dig:
        return None
    if not dig.startswith("55") and len(dig) in (10, 11):
        dig = "55" + dig
    return dig if len(dig) >= 12 else None


def _enviar(token, pid, template, lang, para, params) -> bool:
    corpo = {
        "messaging_product": "whatsapp",
        "to": para,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": lang},
            "components": [{
                "type": "body",
                # parâmetros de modelo não aceitam quebra de linha nem tab
                "parameters": [{"type": "text",
                                "text": re.sub(r"\s+", " ", str(p)).strip()[:900]}
                               for p in params],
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
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"[whatsapp] enviado para {para[:4]}****{para[-2:]} ({r.status})")
            return True
    except urllib.error.HTTPError as e:
        print(f"[whatsapp] falhou {para[:4]}****: {e.code} "
              f"{e.read().decode('utf-8', 'ignore')[:300]}")
    except Exception as e:  # rede, timeout etc.
        print(f"[whatsapp] falhou {para[:4]}****: {e}")
    return False


def _destinos(paciente):
    out = []
    for r in getattr(paciente, "responsaveis", []) or []:
        numero = _normalizar(r.whatsapp or r.telefone)
        if numero:
            out.append((numero, gerar_link(r.id)))
    return out


def notificar(paciente, assunto: str, data_ref=None, segundo_plano: bool = True):
    """Envia "Foi registrado um novo {assunto} de {paciente} em {data}" a cada
    responsável do paciente. Lê o banco aqui (thread principal) e faz o HTTP
    em segundo plano para não travar a interface."""
    token, pid, template, lang = _config()
    if not (token and pid) or paciente is None:
        return

    chave = (paciente.id, assunto)
    with _lock:
        agora = time.time()
        if agora - _recentes.get(chave, 0) < _DEDUP_SEG:
            return
        _recentes[chave] = agora

    data_ref = data_ref or datetime.now()
    data_txt = data_ref.strftime("%d/%m/%Y")
    nome = paciente.nome
    destinos = _destinos(paciente)
    if not destinos:
        return

    def _job():
        for numero, link in destinos:
            _enviar(token, pid, template, lang, numero, [assunto, nome, data_txt, link])

    if segundo_plano:
        threading.Thread(target=_job, daemon=True).start()
    else:
        _job()


# compatibilidade com chamadas antigas
notificar_realizado = notificar


# ─────────────────────── resumo semanal de adesão ───────────────────────
def _segunda(d: date) -> date:
    return d - timedelta(days=d.weekday())


def texto_resumo_adesao(prescricoes, hoje: date):
    """'resumo semanal de adesão: Losartana, Metformina 75%; Insulina sem registro'"""
    from app.models.adesao_tratamento import NIVEL_PCT
    seg = _segunda(hoje)
    partes = []
    for p in prescricoes:
        meds = ", ".join(i.medicamento.nome for i in p.itens if i.medicamento) or "tratamento"
        reg = next((a for a in p.adesoes if a.semana == seg), None)
        if reg:
            nivel = getattr(reg.nivel, "value", reg.nivel)
            partes.append(f"{meds} {NIVEL_PCT.get(nivel, 0)}%")
        else:
            partes.append(f"{meds} sem registro")
    return "resumo semanal de adesão: " + "; ".join(partes)


def enviar_resumos_adesao(db, hoje: date = None) -> int:
    """Um resumo por paciente com tratamento ativo hoje. Retorna nº de pacientes."""
    from app.models.prescricao import Prescricao
    hoje = hoje or datetime.now(_FUSO_BR).date()
    ativas = (db.query(Prescricao)
              .filter(Prescricao.semana_inicio <= hoje, Prescricao.semana_fim >= hoje)
              .all())
    por_paciente = {}
    for p in ativas:
        por_paciente.setdefault(p.paciente_id, []).append(p)
    n = 0
    for prescricoes in por_paciente.values():
        paciente = prescricoes[0].paciente
        notificar(paciente, texto_resumo_adesao(prescricoes, hoje),
                  datetime.combine(hoje, datetime.min.time()), segundo_plano=False)
        n += 1
    return n


def iniciar_agendador_sexta(session_factory, hora: int = 18):
    """Thread que, toda sexta às {hora}h (Brasília), envia os resumos de adesão.
    Usada pelo servidor do portal (Railway), que fica ligado o tempo todo."""
    token, pid, _, _ = _config()
    if not (token and pid):
        print("[whatsapp] agendador de sexta desativado (sem WHATSAPP_TOKEN/ID)")
        return

    def _loop():
        ultimo = None
        while True:
            try:
                agora = datetime.now(_FUSO_BR)
                if agora.weekday() == 4 and agora.hour == hora and ultimo != agora.date():
                    ultimo = agora.date()
                    db = session_factory()
                    try:
                        n = enviar_resumos_adesao(db, agora.date())
                        print(f"[whatsapp] resumos de adesão enviados: {n} paciente(s)")
                    finally:
                        db.close()
            except Exception as e:
                print(f"[whatsapp] erro no resumo de sexta: {e}")
            time.sleep(300)

    threading.Thread(target=_loop, daemon=True, name="whatsapp-sexta").start()
    print(f"[whatsapp] agendador de sexta ativo ({hora}h, Brasília)")
