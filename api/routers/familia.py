from fastapi import APIRouter, Depends, HTTPException, Form, Query, Request, Response, Cookie
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from sqlalchemy.orm import Session
from datetime import date, timedelta
from collections import defaultdict
import calendar
import json
import os
import re
import hmac
import hashlib
from types import SimpleNamespace

import bcrypt

from jinja2 import Environment, FileSystemLoader

from api.database import get_db
import app.models
from app.services.auditoria_service import registrar_log
from app.models.pacientes import Paciente
from app.models.consulta import Consulta
from app.models.exame import Exame
from app.models.prescricao import Prescricao
from app.models.adesao_tratamento import AdesaoTratamento, NivelAdesao
from app.models.base_enums import StatusAgendamento
from app.models.pedido_exame import PedidoExame, StatusPedido
from app.models.anexo_exame import AnexoExame
from app.models.anexo_consulta import AnexoConsulta
from app.models.usuario import Usuario, PerfilUsuario
from app.models.usuario_paciente import UsuarioPaciente
from app.models.consentimento import Consentimento
from app.models.responsavel import Responsavel
from api.auth import verificar_token

router = APIRouter(prefix="/familia", tags=["familia"])

_templates_dir = os.path.join(os.path.dirname(__file__), "..", "templates")
_jinja_env = Environment(loader=FileSystemLoader(_templates_dir), autoescape=True)

MESES_PT = ["Janeiro","Fevereiro","Março","Abril","Maio","Junho",
            "Julho","Agosto","Setembro","Outubro","Novembro","Dezembro"]

_COOKIE_NAME  = "session"
_COOKIE_MAX_AGE = 60 * 60 * 24 * 30          # 30 dias
_SECRET       = os.getenv("SECRET_KEY", "chave-secreta-padrao")


# ── Sessão assinada ───────────────────────────────────────────────────────────

def _assinar(usuario_id: int) -> str:
    msg = str(usuario_id).encode()
    sig = hmac.new(_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:24]
    return f"{usuario_id}:{sig}"


def _verificar_sessao(valor: str | None) -> int | None:
    if not valor:
        return None
    try:
        uid_str, sig = valor.split(":", 1)
        esperado = _assinar(int(uid_str))
        if hmac.compare_digest(valor, esperado):
            return int(uid_str)
    except Exception:
        pass
    return None


_PERFIS_PORTAL_FAMILIA = {PerfilUsuario.familiar, PerfilUsuario.paciente}


def _assinar_resp(resp: Responsavel) -> str:
    """Sessão de acesso por link + senha. Trocar a senha invalida as sessões antigas."""
    msg = f"r{resp.id}".encode() + (resp.senha_hash or b"")
    sig = hmac.new(_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:24]
    return f"r{resp.id}:{sig}"


def _get_responsavel_sessao(session: str | None, db: Session) -> Responsavel | None:
    if not session or not session.startswith("r"):
        return None
    try:
        rid = int(session.split(":", 1)[0][1:])
    except ValueError:
        return None
    resp = db.query(Responsavel).filter_by(id=rid).first()
    if not resp or not resp.senha_hash:
        return None
    return resp if hmac.compare_digest(session, _assinar_resp(resp)) else None


def _get_usuario(session: str | None, db: Session):
    """Usuário logado por e-mail/senha, ou responsável que entrou por link + senha."""
    resp = _get_responsavel_sessao(session, db)
    if resp:
        # id=None: não há linha em `usuarios`; os logs ficam só com o paciente_id
        return SimpleNamespace(id=None, nome=resp.nome, paciente_id=resp.paciente_id)
    uid = _verificar_sessao(session)
    if not uid:
        return None
    u = db.query(Usuario).filter_by(id=uid, ativo=True).first()
    if not u or u.perfil not in _PERFIS_PORTAL_FAMILIA:
        return None
    return u


def _get_paciente_id(usuario, db: Session) -> int | None:
    if isinstance(usuario, SimpleNamespace):
        return usuario.paciente_id
    v = db.query(UsuarioPaciente).filter_by(usuario_id=usuario.id, status="ativo").first()
    return v.paciente_id if v else None


def _login_redirect():
    return RedirectResponse(url="/familia/login", status_code=303)


def _ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    return xff.split(",")[0].strip() if xff else (request.client.host if request.client else "")


def _ua(request: Request) -> str:
    return request.headers.get("user-agent", "")[:500]


# ── Helpers HTML ──────────────────────────────────────────────────────────────

def _limpar_html(txt: str) -> str:
    if not txt:
        return ""
    txt = re.sub(r"<style[^>]*>.*?</style>", "", txt, flags=re.DOTALL | re.IGNORECASE)
    txt = re.sub(r"<head[^>]*>.*?</head>",   "", txt, flags=re.DOTALL | re.IGNORECASE)
    txt = re.sub(r"<script[^>]*>.*?</script>","", txt, flags=re.DOTALL | re.IGNORECASE)
    return txt.strip()


def _render(name: str, context: dict):
    t = _jinja_env.get_template(name)
    return HTMLResponse(t.render(**context), media_type="text/html; charset=utf-8")


# ── Utilitários de agenda ─────────────────────────────────────────────────────

def _primeiro_ultimo_nome(nome: str) -> str:
    partes = (nome or "").split()
    return f"{partes[0]} {partes[-1]}" if len(partes) > 2 else " ".join(partes)


def _anexos_consulta(c) -> list[dict]:
    return [{"id": a.id, "nome": a.nome,
             "ext": a.nome.rsplit(".", 1)[-1].lower() if "." in a.nome else ""}
            for a in c.anexos]


_DIAS_PT = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def _data_pt(dt) -> str:
    """Ex.: 'qua 05/12' (dia da semana em português)."""
    return f"{_DIAS_PT[dt.weekday()]} {dt:%d/%m}"


def _seg_do_exame(pedido) -> str:
    """Segunda-feira da semana do exame agendado para o pedido ('' se ainda não há exame)."""
    ex = pedido.exame
    return _segunda(ex.data_hora.date()).isoformat() if ex and ex.data_hora else ""


def _segunda(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _semanas_do_mes(ano: int, mes: int):
    primeiro = date(ano, mes, 1)
    ultimo   = date(ano, mes, calendar.monthrange(ano, mes)[1])
    seg = _segunda(primeiro)
    if seg < primeiro:
        seg += timedelta(weeks=1)
    resultado = []
    while seg <= ultimo:
        resultado.append(seg)
        seg += timedelta(weeks=1)
    return resultado


def _build_mes_eventos(paciente_id: int, ano: int, mes: int, db: Session) -> dict:
    primeiro = date(ano, mes, 1)
    ultimo   = date(ano, mes, calendar.monthrange(ano, mes)[1])

    consultas   = db.query(Consulta).filter(
        Consulta.paciente_id == paciente_id,
        Consulta.data_hora >= primeiro, Consulta.data_hora <= ultimo,
    ).all()
    exames = db.query(Exame).filter(
        Exame.paciente_id == paciente_id,
        Exame.data_hora >= primeiro, Exame.data_hora <= ultimo,
    ).all()
    prescricoes = db.query(Prescricao).filter(
        Prescricao.paciente_id == paciente_id,
        Prescricao.semana_inicio <= ultimo, Prescricao.semana_fim >= primeiro,
    ).all()

    adesoes = {a.semana: a for p in prescricoes for a in p.adesoes if primeiro <= a.semana <= ultimo}
    eventos = defaultdict(lambda: {"consultas": [], "exames": [], "tratamentos": []})

    for c in consultas:
        dia = c.data_hora.date().isoformat()
        esp = (c.medico.especialidade.nome if c.medico and c.medico.especialidade
               else (c.medico.nome if c.medico else "Médico n/i"))
        eventos[dia]["consultas"].append({
            "id": c.id, "medico": c.medico.nome if c.medico else "n/i",
            "especialidade": esp, "status": c.status.value,
            "hora": c.data_hora.strftime("%H:%M"), "observacoes": c.observacoes or "",
        })

    for e in exames:
        dia = e.data_hora.date().isoformat()
        eventos[dia]["exames"].append({
            "id": e.id, "tipo": e.tipo_exame.nome if e.tipo_exame else "Exame",
            "local": e.local.nome if e.local else "",
            "status": e.status.value, "hora": e.data_hora.strftime("%H:%M"),
            "resultado": _limpar_html(e.resultado),
        })

    for p in prescricoes:
        seg = _segunda(primeiro)
        while seg <= ultimo:
            if p.semana_inicio <= seg + timedelta(days=6) and seg <= p.semana_fim:
                dom = seg + timedelta(days=6)
                adesao = adesoes.get(seg)
                meds = [f"{i.medicamento.nome} {i.dose or ''}".strip() for i in p.itens]
                dia = max(seg, primeiro).isoformat()
                eventos[dia]["tratamentos"].append({
                    "prescricao_id": p.id, "medicamentos": meds,
                    "semana_seg": seg.isoformat(), "semana_dom": dom.isoformat(),
                    "adesao": adesao.nivel.value if adesao else None,
                })
            seg += timedelta(weeks=1)

    return dict(eventos)


def _build_ano_calendarios(paciente_id: int, ano: int, db: Session) -> dict:
    inicio = date(ano, 1, 1)
    fim    = date(ano, 12, 31)

    consultas   = db.query(Consulta).filter(
        Consulta.paciente_id == paciente_id,
        Consulta.data_hora >= inicio, Consulta.data_hora <= fim,
    ).all()
    exames = db.query(Exame).filter(
        Exame.paciente_id == paciente_id,
        Exame.data_hora >= inicio, Exame.data_hora <= fim,
    ).all()
    prescricoes = db.query(Prescricao).filter(
        Prescricao.paciente_id == paciente_id,
        Prescricao.semana_inicio <= fim, Prescricao.semana_fim >= inicio,
    ).all()

    cons_sem  = defaultdict(list)
    for c in consultas:
        seg = _segunda(c.data_hora.date())
        esp = c.medico.especialidade.nome if c.medico and c.medico.especialidade else ""
        cons_sem[seg].append(esp or (c.medico.nome if c.medico else "Consulta"))

    exam_sem = defaultdict(list)
    for e in exames:
        seg = _segunda(e.data_hora.date())
        exam_sem[seg].append(e.tipo_exame.nome if e.tipo_exame else "Exame")

    adesoes_ano = {}
    for p in prescricoes:
        for a in p.adesoes:
            if inicio <= a.semana <= fim:
                adesoes_ano[(p.id, a.semana)] = a.nivel.value

    NIVEL_COR = {"nenhuma":"#888780","baixa":"#E24B4A","parcial":"#EF9F27","boa":"#378ADD","total":"#639922"}
    NIVEL_PCT = {"nenhuma":0,"baixa":25,"parcial":50,"boa":75,"total":100}

    trat_sem = defaultdict(lambda: {"prescricoes": [], "n_meds": 0})
    for p in prescricoes:
        meds = [i.medicamento.nome for i in p.itens]
        seg  = _segunda(inicio)
        while seg <= fim:
            if p.semana_inicio <= seg + timedelta(days=6) and seg <= p.semana_fim:
                nivel = adesoes_ano.get((p.id, seg))
                trat_sem[seg]["prescricoes"].append({
                    "id": p.id, "medicamentos": meds, "nivel": nivel,
                    "cor": NIVEL_COR.get(nivel, "#ccc") if nivel else None,
                    "pct": NIVEL_PCT.get(nivel, 0) if nivel else 0,
                })
                trat_sem[seg]["n_meds"] += len(meds)
            seg += timedelta(weeks=1)

    def montar_meses(dados_por_semana, tipo="lista"):
        meses   = []
        max_sem = 0
        for mes in range(1, 13):
            semanas = _semanas_do_mes(ano, mes)
            max_sem = max(max_sem, len(semanas))
            cells = []
            for s in semanas:
                dado = dados_por_semana.get(s)
                conteudo = dado if dado else ({"prescricoes":[],"n_meds":0} if tipo=="trat" else [])
                cells.append({
                    "seg": s.isoformat(),
                    "label_num":  s.isocalendar().week,
                    "label_data": s.strftime("%d/%m"),
                    "conteudo": conteudo,
                })
            meses.append({"nome": MESES_PT[mes-1][:3], "semanas": cells})
        return {"meses": meses, "max_semanas": max_sem}

    MESES_ABR = ["jan","fev","mar","abr","mai","jun","jul","ago","set","out","nov","dez"]
    def fmt_data(dt): return f"{dt.day:02d}/{MESES_ABR[dt.month-1]}"

    lista_consultas = sorted([
        {"id": c.id, "seg": _segunda(c.data_hora.date()).isoformat(),
         "data": fmt_data(c.data_hora), "data_ord": c.data_hora.date().isoformat(),
         "especialidade": c.medico.especialidade.nome if c.medico and c.medico.especialidade else "",
         "medico": _primeiro_ultimo_nome(c.medico.nome) if c.medico else "",
         "status": c.status.value,
         "n_presc": len(c.prescricoes), "n_exames": len(c.pedidos_exame),
         "n_docs": len(c.anexos)}
        for c in consultas
    ], key=lambda x: x["data_ord"], reverse=True)

    lista_exames = sorted([
        {"id": e.id, "seg": _segunda(e.data_hora.date()).isoformat(),
         "data": fmt_data(e.data_hora), "data_ord": e.data_hora.date().isoformat(),
         "tipo": e.tipo_exame.nome if e.tipo_exame else "Exame",
         "local": e.local.nome if e.local else "", "status": e.status.value,
         "n_docs": len(e.anexos)}
        for e in exames
    ], key=lambda x: x["data_ord"], reverse=True)

    # Pedidos de exame ainda sem exame marcado: aparecem no topo da lista
    pedidos_pend = db.query(PedidoExame).filter(
        PedidoExame.paciente_id == paciente_id,
        PedidoExame.exame_id.is_(None),
        PedidoExame.status.in_([StatusPedido.solicitado, StatusPedido.agendado]),
    ).order_by(PedidoExame.criado_em.desc()).all()
    lista_exames = [
        {"pedido": True, "consulta_id": p.consulta_id,
         "data": fmt_data(p.criado_em) if p.criado_em else "",
         "tipo": p.tipo_exame.nome if p.tipo_exame else "Exame",
         "status": p.status.value, "urgente": p.urgente,
         "pedido_id": p.id, "tem_doc": bool(p.documento_path),
         "local": "Pedido" + (f" por Dr(a). {_primeiro_ultimo_nome(p.medico.nome)}" if p.medico else ""),
         "n_docs": 0}
        for p in pedidos_pend
    ] + lista_exames

    hoje       = date.today()
    seg_atual  = _segunda(hoje)

    historico_adesao = {}
    for p in prescricoes:
        historico_adesao[p.id] = sorted(
            [{"seg": a.semana.isoformat(),
              "pct": NIVEL_PCT.get(a.nivel.value, 0),
              "cor": NIVEL_COR.get(a.nivel.value, "#ccc")}
             for a in p.adesoes],
            key=lambda x: x["seg"]
        )

    lista_tratamentos = []
    for p in sorted(prescricoes, key=lambda x: x.semana_inicio or date.min, reverse=True):
        if p.semana_inicio and p.semana_fim:
            # Status pela data de hoje, não pela semana: terminou ontem = encerrada
            if p.semana_inicio <= hoje <= p.semana_fim:
                status_trat = "ativa"
            elif hoje < p.semana_inicio:
                status_trat = "futura"
            else:
                status_trat = "encerrada"
        else:
            status_trat = "encerrada"
        adesao_atual = adesoes_ano.get((p.id, seg_atual))

        # Semanas ainda sem registro, da atual até o fim (só tratamento ativo):
        # o gráfico mostra até 10 como barras vazias e indica quantas sobram.
        futuras = []
        if status_trat == "ativa":
            registradas = {a.semana for a in p.adesoes}
            s = seg_atual
            while s <= p.semana_fim:
                if s not in registradas:
                    futuras.append(s.isoformat())
                s += timedelta(weeks=1)
        meds = [
            f"{i.medicamento.nome} {i.dose or ''}".strip()
            + (f" — {i.frequencia}" if i.frequencia else "")
            for i in p.itens
        ]
        lista_tratamentos.append({
            "id": p.id,
            "medico": _primeiro_ultimo_nome(p.medico.nome) if p.medico else "",
            "periodo": f"{p.semana_inicio.strftime('%d/%m/%Y')} → {p.semana_fim.strftime('%d/%m/%Y')}"
                       if p.semana_inicio and p.semana_fim else "",
            "ativa": status_trat == "ativa",
            "status_trat": status_trat,
            "medicamentos": meds,
            "adesao_atual": adesao_atual,
            "adesao_cor":   NIVEL_COR.get(adesao_atual, "#ccc") if adesao_atual else None,
            "adesao_pct":   NIVEL_PCT.get(adesao_atual, 0) if adesao_atual else 0,
            "seg_atual": seg_atual.isoformat(),
            "historico": historico_adesao.get(p.id, []),
            "futuras": futuras[:10],
            "futuras_mais": max(0, len(futuras) - 10),
        })

    # Ativos no topo, depois futuros, depois encerrados (ordem estável dentro de cada grupo)
    _ordem_status = {"ativa": 0, "futura": 1, "encerrada": 2}
    lista_tratamentos.sort(key=lambda t: _ordem_status.get(t["status_trat"], 3))

    return {
        "consultas":       montar_meses(cons_sem),
        "exames":          montar_meses(exam_sem),
        "tratamentos":     montar_meses(trat_sem, tipo="trat"),
        "lista_consultas": lista_consultas,
        "lista_exames":    lista_exames,
        "lista_tratamentos": lista_tratamentos,
    }


def _resumo_semana(paciente_id: int, db: Session) -> dict:
    hoje = date.today()
    seg  = _segunda(hoje)
    dom  = seg + timedelta(days=6)

    consultas   = db.query(Consulta).filter(
        Consulta.paciente_id == paciente_id,
        Consulta.data_hora >= seg, Consulta.data_hora <= dom,
    ).order_by(Consulta.data_hora).all()
    exames = db.query(Exame).filter(
        Exame.paciente_id == paciente_id,
        Exame.data_hora >= seg, Exame.data_hora <= dom,
    ).order_by(Exame.data_hora).all()
    prescricoes = db.query(Prescricao).filter(
        Prescricao.paciente_id == paciente_id,
        Prescricao.semana_inicio <= dom, Prescricao.semana_fim >= seg,
    ).all()

    return {
        "consultas": len(consultas), "exames": len(exames),
        "tratamentos_ativos": len(prescricoes),
        "semana_seg": seg.strftime("%d/%m"), "semana_dom": dom.strftime("%d/%m"),
        "lista_consultas": [
            {"data": c.data_hora.strftime("%a %d/%m %H:%M"),
             "medico": c.medico.nome if c.medico else "n/i",
             "especialidade": c.medico.especialidade.nome if c.medico and c.medico.especialidade else "",
             "status": c.status.value}
            for c in consultas
        ],
        "lista_exames": [
            {"data": e.data_hora.strftime("%a %d/%m %H:%M"),
             "tipo": e.tipo_exame.nome if e.tipo_exame else "Exame",
             "local": e.local.nome if e.local else "", "status": e.status.value,
         "n_docs": len(e.anexos)}
            for e in exames
        ],
        "lista_tratamentos": [
            {"medicamentos": [f"{i.medicamento.nome} {i.dose or ''}".strip() for i in p.itens]}
            for p in prescricoes
        ],
    }


# ── Rotas de autenticação ─────────────────────────────────────────────────────

@router.get("/login", response_class=HTMLResponse)
def login_page(erro: str = Query(default=None)):
    msg_erro = ""
    if erro == "credenciais":
        msg_erro = "<p style='color:#c0392b;margin:0 0 1rem'>E-mail ou senha inválidos.</p>"
    elif erro == "acesso":
        msg_erro = "<p style='color:#c0392b;margin:0 0 1rem'>Acesso negado para este perfil de usuário.</p>"
    elif erro == "sem_paciente":
        msg_erro = "<p style='color:#c0392b;margin:0 0 1rem'>Nenhum paciente vinculado a este usuário.</p>"

    html = f"""<!doctype html><html><head><meta charset="utf-8">
    <title>Acesso — Agenda Médica</title>
    <style>
      body{{font-family:sans-serif;display:flex;justify-content:center;align-items:center;
            height:100vh;margin:0;background:#f0f4f8}}
      form{{background:white;padding:2rem;border-radius:8px;
            box-shadow:0 2px 8px rgba(0,0,0,.15);min-width:320px}}
      h2{{margin:0 0 .5rem;color:#1a5276}}
      p.sub{{color:#666;font-size:.85rem;margin:0 0 1.5rem}}
      label{{font-size:.85rem;color:#444;display:block;margin-bottom:2px}}
      input{{width:100%;padding:.6rem;margin-bottom:1rem;box-sizing:border-box;
             border:1px solid #ccc;border-radius:4px;font-size:.95rem}}
      button{{width:100%;padding:.7rem;background:#1a5276;color:white;border:none;
              border-radius:4px;cursor:pointer;font-size:1rem}}
      button:hover{{background:#1f618d}}
    </style></head><body>
    <form method="post" action="/familia/login">
      <h2>Agenda Médica</h2>
      <p class="sub">Acesso para pacientes, familiares e responsáveis</p>
      {msg_erro}
      <label>E-mail</label>
      <input type="email" name="email" required autofocus autocomplete="username">
      <label>Senha</label>
      <input type="password" name="senha" required autocomplete="current-password">
      <button type="submit">Entrar</button>
    </form></body></html>"""
    return HTMLResponse(html)


@router.post("/login")
def login(
    email: str = Form(...),
    senha: str = Form(...),
    db: Session = Depends(get_db),
):
    u = db.query(Usuario).filter_by(email=email.strip().lower(), ativo=True).first()

    if not u or not u.verificar_senha(senha):
        return RedirectResponse(url="/familia/login?erro=credenciais", status_code=303)

    if u.perfil not in _PERFIS_PORTAL_FAMILIA:
        return RedirectResponse(url="/familia/login?erro=acesso", status_code=303)

    paciente_id = _get_paciente_id(u, db)
    if not paciente_id:
        return RedirectResponse(url="/familia/login?erro=sem_paciente", status_code=303)

    resp = RedirectResponse(url="/familia/", status_code=303)
    resp.set_cookie(_COOKIE_NAME, _assinar(u.id),
                    httponly=True, secure=True, samesite="lax", max_age=_COOKIE_MAX_AGE)
    return resp


@router.get("/logout")
def logout():
    resp = RedirectResponse(url="/familia/login", status_code=303)
    resp.delete_cookie(_COOKIE_NAME)
    return resp


# ── Acesso por link do responsável + senha ────────────────────────────────────

def _pagina_acesso(responsavel_id: int, token: str, erro: str | None = None):
    msgs = {
        "senha": "Senha incorreta.",
        "sem_senha": "Este link ainda não tem senha definida. Peça ao gestor da agenda.",
    }
    return _render("acesso_link.html", {
        "responsavel_id": responsavel_id, "token": token, "erro": msgs.get(erro),
    })


@router.post("/acesso")
def acesso_link(
    responsavel_id: int = Form(...),
    token: str = Form(...),
    senha: str = Form(...),
    db: Session = Depends(get_db),
):
    if not verificar_token(token, responsavel_id):
        return _login_redirect()
    resp = db.query(Responsavel).filter_by(id=responsavel_id).first()
    if not resp:
        return _login_redirect()
    if not resp.senha_hash:
        return _pagina_acesso(responsavel_id, token, "sem_senha")
    if not bcrypt.checkpw(senha.encode("utf-8"), resp.senha_hash):
        return _pagina_acesso(responsavel_id, token, "senha")

    r = RedirectResponse(url="/familia/v2/", status_code=303)
    r.set_cookie(_COOKIE_NAME, _assinar_resp(resp),
                 httponly=True, secure=True, samesite="lax", max_age=_COOKIE_MAX_AGE)
    return r


# ── Rotas principais ──────────────────────────────────────────────────────────

@router.get("/", response_class=HTMLResponse)
def agenda(
    request: Request,
    session: str = Cookie(default=None),
    ano: int = Query(default=None),
    mes: int = Query(default=None),
    token: str = Query(default=None),
    responsavel_id: int = Query(default=None),
    db: Session = Depends(get_db),
):
    # Link copiado em "Responsáveis": pede a senha e abre o paciente daquele responsável
    if token and responsavel_id:
        if not verificar_token(token, responsavel_id):
            return _login_redirect()
        atual = _get_responsavel_sessao(session, db)
        if atual and atual.id == responsavel_id:
            return RedirectResponse(url="/familia/v2/", status_code=303)
        return _pagina_acesso(responsavel_id, token)

    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()

    paciente_id = _get_paciente_id(usuario, db)
    if not paciente_id:
        return _login_redirect()

    registrar_log(db, "leitura", "agenda", usuario_id=usuario.id,
                  paciente_id=paciente_id, ip=_ip(request), user_agent=_ua(request))

    paciente = db.query(Paciente).filter_by(id=paciente_id).first()
    hoje = date.today()
    ano  = ano or hoje.year
    mes  = mes or hoje.month

    cal_mensal = calendar.monthcalendar(ano, mes)
    mes_ant  = mes - 1 if mes > 1 else 12
    ano_ant  = ano if mes > 1 else ano - 1
    mes_prox = mes + 1 if mes < 12 else 1
    ano_prox = ano if mes < 12 else ano + 1

    import time
    return _render("agenda.html", {
        "cache_bust":   int(time.time()),
        "paciente":     paciente,
        "responsavel":  usuario,          # templates usam responsavel.nome
        "resumo":       _resumo_semana(paciente_id, db),
        "eventos_json": json.dumps(_build_mes_eventos(paciente_id, ano, mes, db), ensure_ascii=False),
        "anual_json":   json.dumps(_build_ano_calendarios(paciente_id, ano, db), ensure_ascii=False),
        "cal": cal_mensal, "ano": ano, "mes": mes,
        "mes_nome": MESES_PT[mes - 1], "hoje": hoje.isoformat(),
        "mes_ant": mes_ant, "ano_ant": ano_ant,
        "mes_prox": mes_prox, "ano_prox": ano_prox,
    })


@router.get("/v2/", response_class=HTMLResponse)
def agenda_v2(
    request: Request,
    session: str = Cookie(default=None),
    ano: int = Query(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)
    if not paciente_id:
        return _login_redirect()

    paciente = db.query(Paciente).filter_by(id=paciente_id).first()
    hoje = date.today()
    ano  = ano or hoje.year

    import time
    return _render("agenda_v2.html", {
        "cache_bust":   int(time.time()),
        "paciente":     paciente,
        "responsavel":  usuario,
        "eventos_json": json.dumps(_build_mes_eventos(paciente_id, ano, hoje.month, db), ensure_ascii=False),
        "anual_json":   json.dumps(_build_ano_calendarios(paciente_id, ano, db), ensure_ascii=False),
        "ano": ano, "hoje": hoje.isoformat(),
    })


@router.get("/semana/{seg_str}", response_class=HTMLResponse)
def detalhe_semana(
    seg_str: str,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    from datetime import datetime as dt
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    seg = dt.strptime(seg_str, "%Y-%m-%d").date()
    dom = seg + timedelta(days=6)

    consultas = db.query(Consulta).filter(
        Consulta.paciente_id == paciente_id,
        Consulta.data_hora >= seg, Consulta.data_hora <= dom,
    ).order_by(Consulta.data_hora).all()

    prescricoes_ativas = db.query(Prescricao).filter(
        Prescricao.paciente_id == paciente_id,
        Prescricao.semana_inicio <= dom, Prescricao.semana_fim >= seg,
    ).all()

    dados = []
    for c in consultas:
        pedidos = [{"tipo": p.tipo_exame.nome if p.tipo_exame else "Exame",
                    "status": p.status.value, "urgente": p.urgente,
                    "exame_seg": _seg_do_exame(p), "pedido_id": p.id, "tem_doc": bool(p.documento_path),
                    "observacoes": p.observacoes or ""}
                   for p in c.pedidos_exame]
        prescs  = [{"medico": c.medico.nome if c.medico else "",
                    "itens": [f"{i.medicamento.nome} {i.dose or ''}".strip()
                              + (f" — {i.frequencia}" if i.frequencia else "")
                              for i in p.itens],
                    "observacoes": p.observacoes or ""}
                   for p in c.prescricoes]
        dados.append({
            "id": c.id, "data": _data_pt(c.data_hora),
            "hora": c.data_hora.strftime("%H:%M"),
            "medico": _primeiro_ultimo_nome(c.medico.nome) if c.medico else "Médico n/i",
            "especialidade": c.medico.especialidade.nome if c.medico and c.medico.especialidade else "",
            "status": c.status.value, "observacoes": c.observacoes or "",
            "pedidos": pedidos, "prescricoes": prescs, "anexos": _anexos_consulta(c),
        })

    presc_ativas = [
        {"medico": p.medico.nome if p.medico else "",
         "periodo": f"{p.semana_inicio.strftime('%d/%m')} → {p.semana_fim.strftime('%d/%m')}",
         "itens": [f"{i.medicamento.nome} {i.dose or ''}".strip()
                   + (f" — {i.frequencia}" if i.frequencia else "")
                   for i in p.itens]}
        for p in prescricoes_ativas
    ]

    return _render("modal_semana.html", {
        "seg": seg.strftime("%d/%m"), "dom": dom.strftime("%d/%m"),
        "consultas": dados, "prescricoes_ativas": presc_ativas,
    })


@router.get("/consulta/{consulta_id}/detalhe", response_class=HTMLResponse)
def detalhe_consulta(
    consulta_id: int,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    c = db.query(Consulta).filter_by(id=consulta_id).first()
    if not c or c.paciente_id != paciente_id:
        raise HTTPException(status_code=404)

    pedidos = [{"tipo": p.tipo_exame.nome if p.tipo_exame else "Exame",
                "status": p.status.value, "urgente": p.urgente,
                "exame_seg": _seg_do_exame(p), "pedido_id": p.id, "tem_doc": bool(p.documento_path),
                "observacoes": p.observacoes or ""}
               for p in c.pedidos_exame]
    prescs  = [{"itens": [f"{i.medicamento.nome} {i.dose or ''}".strip()
                           + (f" — {i.frequencia}" if i.frequencia else "")
                           for i in p.itens],
                "observacoes": p.observacoes or ""}
               for p in c.prescricoes]
    dado = {
        "id": c.id, "data": _data_pt(c.data_hora),
        "hora": c.data_hora.strftime("%H:%M"),
        "medico": _primeiro_ultimo_nome(c.medico.nome) if c.medico else "Médico n/i",
        "especialidade": c.medico.especialidade.nome if c.medico and c.medico.especialidade else "",
        "status": c.status.value, "observacoes": c.observacoes or "",
        "pedidos": pedidos, "prescricoes": prescs, "anexos": _anexos_consulta(c),
    }
    return _render("modal_consulta.html", {"consulta": dado})


@router.get("/semana-exames/{seg_str}", response_class=HTMLResponse)
def detalhe_semana_exames(
    seg_str: str,
    exame_id: int = Query(default=None),   # modo lista: só o exame clicado
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    from datetime import datetime as dt
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    seg = dt.strptime(seg_str, "%Y-%m-%d").date()
    dom = seg + timedelta(days=6)

    from datetime import time as _time
    dom_fim = dt.combine(dom, _time.max)
    exames = db.query(Exame).filter(
        Exame.paciente_id == paciente_id,
        Exame.data_hora >= seg, Exame.data_hora <= dom_fim,
    ).order_by(Exame.data_hora).all()
    if exame_id:
        exames = [e for e in exames if e.id == exame_id]

    dados = []
    for e in exames:
        anexos = [{"id": a.id, "nome": a.nome, "tipo": a.tipo,
                   "ext": a.caminho.rsplit(".", 1)[-1].lower() if "." in a.caminho else "bin"}
                  for a in e.anexos]
        dados.append({
            "id": e.id, "data": _data_pt(e.data_hora),
            "hora": e.data_hora.strftime("%H:%M"),
            "tipo": e.tipo_exame.nome if e.tipo_exame else "Exame",
            "local": e.local.nome if e.local else "",
            "medico": e.medico.nome if e.medico else "",
            "status": e.status.value, "observacoes": e.observacoes or "",
            "resultado": _limpar_html(e.resultado), "anexos": anexos,
            "link_laboratorio": e.link_laboratorio or "",
        })

    return _render("modal_semana_exames.html", {
        "seg": seg.strftime("%d/%m"), "dom": dom.strftime("%d/%m"), "exames": dados,
    })


@router.get("/anexo/{anexo_id}")
def servir_anexo(
    anexo_id: int,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    anexo = db.query(AnexoExame).filter_by(id=anexo_id).first()
    if not anexo:
        raise HTTPException(status_code=404)
    exame = db.query(Exame).filter_by(id=anexo.exame_id).first()
    if not exame or exame.paciente_id != paciente_id:
        raise HTTPException(status_code=403)
    return _responder_arquivo(anexo.caminho or "", anexo.nome)


@router.get("/anexo-consulta/{anexo_id}")
def servir_anexo_consulta(
    anexo_id: int,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    anexo = db.query(AnexoConsulta).filter_by(id=anexo_id).first()
    if not anexo:
        raise HTTPException(status_code=404)
    consulta = db.query(Consulta).filter_by(id=anexo.consulta_id).first()
    if not consulta or consulta.paciente_id != paciente_id:
        raise HTTPException(status_code=403)
    return _responder_arquivo(anexo.caminho or "", anexo.nome)


@router.get("/pedido-doc/{pedido_id}")
def servir_documento_pedido(
    pedido_id: int,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    pedido = db.query(PedidoExame).filter_by(id=pedido_id).first()
    if not pedido or not pedido.documento_path:
        raise HTTPException(status_code=404)
    if pedido.paciente_id != _get_paciente_id(usuario, db):
        raise HTTPException(status_code=403)
    caminho = pedido.documento_path
    return _responder_arquivo(caminho, caminho.replace("\\", "/").rsplit("/", 1)[-1])


def _responder_arquivo(caminho: str, nome: str):
    """Redireciona para a nuvem (link assinado) ou entrega o arquivo de static/uploads."""
    if caminho.startswith("http"):
        if "cloudinary.com" in caminho:
            api_key    = os.getenv("CLOUDINARY_API_KEY", "")
            api_secret = os.getenv("CLOUDINARY_API_SECRET", "")
            cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME", "")
            m = re.search(r'/(?:raw|image)/upload/(?:v\d+/)?(.+)', caminho)
            if m and api_key and api_secret and cloud_name:
                import cloudinary as _cld, cloudinary.utils as _cld_utils
                _cld.config(cloud_name=cloud_name, api_key=api_key,
                            api_secret=api_secret, secure=True)
                from urllib.parse import unquote
                public_id = unquote(m.group(1))  # decodifica acentos (%C3%82 → Â)
                fmt = public_id.rsplit('.', 1)[-1].lower() if '.' in public_id else ''
                resource_type = "raw" if fmt == "pdf" else "image"
                # PDFs (raw): manter extensão no public_id, format=''.
                # Imagens: retirar extensão do public_id e passar no format.
                if resource_type == "image":
                    pid_dl = public_id.rsplit('.', 1)[0]
                    dl_url = _cld_utils.private_download_url(
                        pid_dl, fmt, resource_type="image", type="upload"
                    )
                else:
                    dl_url = _cld_utils.private_download_url(
                        public_id, "", resource_type="raw", type="upload"
                    )
                return RedirectResponse(url=dl_url, status_code=302)
        return RedirectResponse(url=caminho, status_code=302)

    # Caminho local do Windows (desktop app sem nuvem configurada) — não acessível no servidor
    import mimetypes
    if re.match(r'^[A-Za-z]:[\\\/]', caminho):
        raise HTTPException(
            status_code=409,
            detail=f"Arquivo armazenado apenas localmente (desktop). Caminho: {caminho}"
        )

    # caminho salvo como URL relativa (/static/uploads/arquivo.pdf)
    _uploads_base = os.path.join(os.path.dirname(__file__), "..", "static", "uploads")
    fname = caminho.lstrip("/").replace("static/uploads/", "", 1)
    fpath = os.path.normpath(os.path.join(_uploads_base, fname))
    if not os.path.exists(fpath):
        raise HTTPException(
            status_code=404,
            detail=f"Arquivo não encontrado. Caminho registrado: {caminho!r}"
        )
    mt, _ = mimetypes.guess_type(fpath)
    return FileResponse(path=fpath, media_type=mt or "application/octet-stream",
                        filename=nome)


def _url_retorno(request: Request) -> str:
    """Volta para a versão do portal de onde o formulário foi enviado."""
    return "/familia/v2/" if "/familia/v2" in request.headers.get("referer", "") else "/familia/"


@router.post("/consulta/{consulta_id}/confirmar", response_class=RedirectResponse)
def confirmar_consulta(
    request: Request,
    consulta_id: int,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    consulta = db.query(Consulta).filter_by(id=consulta_id).first()
    if not consulta or consulta.paciente_id != paciente_id:
        raise HTTPException(status_code=404)

    from datetime import datetime as dt
    from app.models.confirmacao import Confirmacao, StatusConfirmacao
    consulta.status = StatusAgendamento.realizada
    conf = db.query(Confirmacao).filter_by(consulta_id=consulta_id).first()
    if not conf:
        conf = Confirmacao(consulta_id=consulta_id)
        db.add(conf)
    conf.status       = StatusConfirmacao.realizada
    conf.respondido_em = dt.utcnow()
    conf.respondido    = usuario.nome
    conf.canal         = "web"
    registrar_log(db, "edicao", "consultas", usuario_id=usuario.id,
                  paciente_id=paciente_id, recurso_id=consulta_id,
                  ip=_ip(request), user_agent=_ua(request),
                  detalhes={"acao_detalhe": "confirmacao_web"})
    db.commit()
    return RedirectResponse(url=_url_retorno(request), status_code=303)


@router.post("/adesao/{prescricao_id}/registrar", response_class=RedirectResponse)
def registrar_adesao(
    request: Request,
    prescricao_id: int,
    session: str = Cookie(default=None),
    nivel: str = Form(...),
    observacoes: str = Form(""),
    semana_override: str = Form(""),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    prescricao = db.query(Prescricao).filter_by(id=prescricao_id).first()
    if not prescricao or prescricao.paciente_id != paciente_id:
        raise HTTPException(status_code=404)

    from datetime import datetime
    seg = datetime.strptime(semana_override, "%Y-%m-%d").date() if semana_override else _segunda(date.today())

    adesao = db.query(AdesaoTratamento).filter_by(prescricao_id=prescricao_id, semana=seg).first()
    if adesao:
        adesao.nivel       = NivelAdesao[nivel]
        adesao.observacoes = observacoes
    else:
        db.add(AdesaoTratamento(
            prescricao_id=prescricao_id, semana=seg,
            nivel=NivelAdesao[nivel], observacoes=observacoes,
        ))
    registrar_log(db, "criacao", "adesao", usuario_id=usuario.id,
                  paciente_id=paciente_id, recurso_id=prescricao_id,
                  ip=_ip(request), user_agent=_ua(request),
                  detalhes={"nivel": nivel, "semana": str(seg)})
    db.commit()
    return RedirectResponse(url=_url_retorno(request), status_code=303)


@router.get("/meus-acessos", response_class=HTMLResponse)
def meus_acessos(
    request: Request,
    session: str = Cookie(default=None),
    db: Session = Depends(get_db),
):
    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)
    if not paciente_id:
        return _login_redirect()

    NIVEL_LABEL = {1: "Agenda", 2: "Acompanhamento", 3: "Completo"}

    _PERFIS_WEB = {PerfilUsuario.familiar, PerfilUsuario.paciente, PerfilUsuario.medico}

    vinculos = db.query(UsuarioPaciente).filter_by(paciente_id=paciente_id).all()
    acessos = []
    for v in vinculos:
        u = db.query(Usuario).filter_by(id=v.usuario_id, ativo=True).first()
        if u and u.perfil in _PERFIS_WEB:
            acessos.append({
                "nome":             u.nome,
                "perfil":           u.perfil.value,
                "status":           v.status or "ativo",
                "nivel":            v.nivel,
                "nivel_label":      NIVEL_LABEL.get(v.nivel, "—"),
                "protocolo_origem": v.protocolo_origem,
                "criado_em":        v.criado_em.strftime("%d/%m/%Y") if v.criado_em else "",
            })

    # Busca consentimentos vinculados ao paciente OU pelo hash do CPF (lookup seguro)
    from sqlalchemy import or_
    from app.services.crypto_service import cpf_hash as _cpf_hash
    paciente_obj = db.query(Paciente).filter_by(id=paciente_id).first()
    cpf_raw = re.sub(r"\D", "", paciente_obj.cpf or "") if paciente_obj else ""
    hash_cpf = _cpf_hash(cpf_raw) if cpf_raw else None

    consentimentos = (
        db.query(Consentimento)
        .filter(
            or_(
                Consentimento.titular_id == paciente_id,
                Consentimento.titular_cpf_hash == hash_cpf if hash_cpf else False,
            )
        )
        .order_by(Consentimento.registrado_em.desc())
        .all()
    )

    # Vincula retroativamente os que ainda têm titular_id nulo
    for c in consentimentos:
        if c.titular_id is None:
            c.titular_id = paciente_id
    cons_lista = []
    for c in consentimentos:
        cons_lista.append({
            "protocolo":    c.protocolo,
            "versao":       c.versao_termo,
            "registrado_em": c.registrado_em.strftime("%d/%m/%Y %H:%M") if c.registrado_em else "",
            "ativo":        c.revogado_em is None,
            "revogado_em":  c.revogado_em.strftime("%d/%m/%Y %H:%M") if c.revogado_em else None,
            "pessoas":      [p.get("nome", "—") for p in (c.pessoas_autorizadas or [])],
        })

    registrar_log(db, "leitura", "meus_acessos", usuario_id=usuario.id,
                  paciente_id=paciente_id, ip=_ip(request))
    db.commit()

    return _render("meus_acessos.html", {
        "paciente_nome": db.query(Paciente).filter_by(id=paciente_id).first().nome,
        "acessos": acessos,
        "consentimentos": cons_lista,
    })


@router.get("/relatorio")
def baixar_relatorio(
    session: str = Cookie(default=None),
    inicio: str = Query(default=None),
    fim: str = Query(default=None),
    db: Session = Depends(get_db),
):
    from datetime import datetime as dt
    import tempfile
    from app.services.relatorio_service import gerar_relatorio_paciente

    usuario = _get_usuario(session, db)
    if not usuario:
        return _login_redirect()
    paciente_id = _get_paciente_id(usuario, db)

    paciente = db.query(Paciente).filter_by(id=paciente_id).first()
    if not paciente:
        raise HTTPException(status_code=404, detail="Paciente não encontrado")

    hoje  = date.today()
    d_ini = dt.strptime(inicio, "%Y-%m-%d").date() if inicio else hoje - timedelta(days=90)
    d_fim = dt.strptime(fim,    "%Y-%m-%d").date() if fim    else hoje

    secoes = {"consultas": True, "exames": True, "prescricoes": True, "adesao": True}
    nome_arquivo = f"relatorio_{paciente.nome.replace(' ', '_')}_{d_ini.strftime('%Y%m%d')}.pdf"
    caminho = os.path.join(tempfile.gettempdir(), nome_arquivo)

    gerar_relatorio_paciente(paciente.id, d_ini, d_fim, secoes, caminho)

    return FileResponse(
        path=caminho, media_type="application/pdf", filename=nome_arquivo,
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )
