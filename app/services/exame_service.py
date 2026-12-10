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
        self._avisar_se_realizado(None, exame)
        return exame

    def atualizar(self, id: int, dados: dict):
        antes = self._status_atual(id)
        exame = self.repo.atualizar(id, dados)
        self._avisar_se_realizado(antes, exame)
        return exame

    def deletar(self, id: int):
        return self.repo.deletar(id)

    def atualizar_status(self, id: int, status: StatusExame):
        antes = self._status_atual(id)
        exame = self.repo.atualizar_status(id, status)
        self._avisar_se_realizado(antes, exame)
        return exame

    # ── aviso WhatsApp ao virar "realizado" ──
    def _status_atual(self, id):
        e = self.repo.buscar_por_id(id)
        return getattr(e.status, "value", e.status) if e else None

    def _avisar_se_realizado(self, antes, exame):
        try:
            if not exame:
                return
            agora = getattr(exame.status, "value", exame.status)
            if agora == "realizado" and antes != "realizado":
                from app.services.whatsapp_service import notificar_realizado
                notificar_realizado(exame.paciente, "exame", exame.data_hora)
        except Exception as e:
            print(f"[whatsapp] aviso de exame não enviado: {e}")

    def filtrar(self, texto=None, status=None, paciente_id=None,
                dt_inicio=None, dt_fim=None):
        return self.repo.filtrar(
            texto=texto, status=status, paciente_id=paciente_id,
            dt_inicio=dt_inicio, dt_fim=dt_fim,
        )
