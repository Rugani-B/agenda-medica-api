from app.repositorios.exame_repository import ExameRepository
from app.models.exame import StatusExame


class ExameService:
    def __init__(self, db):
        self.repo = ExameRepository(db)

    def buscar_todos(self):
        return self.repo.buscar_todos()

    def buscar_por_id(self, id: int):
        return self.repo.buscar_por_id(id)

    def cadastrar(self, dados: dict):
        if not dados.get("paciente_id"):
            raise ValueError("Paciente é obrigatório.")
        if not dados.get("tipo_exame_id"):
            raise ValueError("Tipo de exame é obrigatório.")
        if not dados.get("local_id"):
            raise ValueError("Local é obrigatório.")
        if not dados.get("data_hora"):
            raise ValueError("Data/hora é obrigatória.")
        exame = self.repo.criar(dados)
        self._avisar(None, exame)
        return exame

    def atualizar(self, id: int, dados: dict):
        antes = self._foto(id)
        exame = self.repo.atualizar(id, dados)
        self._avisar(antes, exame)
        return exame

    def deletar(self, id: int):
        return self.repo.deletar(id)

    def atualizar_status(self, id: int, status: StatusExame):
        antes = self._foto(id)
        exame = self.repo.atualizar_status(id, status)
        self._avisar(antes, exame)
        return exame

    # ── avisos WhatsApp ──
    _ROTULOS = {"a_marcar": "a marcar", "agendado": "agendado",
                "realizado": "realizado", "cancelado": "cancelado"}

    @staticmethod
    def _estado(e):
        return (getattr(e.status, "value", e.status),
                (e.resultado or "").strip(), (e.link_laboratorio or "").strip())

    def _foto(self, id):
        e = self.repo.buscar_por_id(id)
        return self._estado(e) if e else None

    def _avisar(self, antes, exame):
        """Cadastro (qualquer status), mudança de status, ou resultado novo/alterado."""
        try:
            if not exame:
                return
            status, resultado, link = self._estado(exame)
            nome = getattr(exame.tipo_exame, "nome", "") or ""
            from app.services.whatsapp_service import notificar
            if antes is None or status != antes[0]:
                rotulo = self._ROTULOS.get(status, status or "")
                notificar(exame.paciente, f"exame {nome} ({rotulo})".replace("  ", " "),
                          exame.data_hora)
            elif (resultado and resultado != antes[1]) or (link and link != antes[2]):
                notificar(exame.paciente, f"resultado do exame {nome}".replace("  ", " "),
                          exame.data_hora)
        except Exception as e:
            print(f"[whatsapp] aviso de exame não enviado: {e}")

    def filtrar(self, texto=None, status=None, paciente_id=None,
                dt_inicio=None, dt_fim=None):
        return self.repo.filtrar(
            texto=texto, status=status, paciente_id=paciente_id,
            dt_inicio=dt_inicio, dt_fim=dt_fim,
        )
