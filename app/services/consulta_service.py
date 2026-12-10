# app/services/consulta_service.py
from datetime import date
from app.repositorios.consulta_repository import ConsultaRepository
from app.repositorios.reagendamento_repository import ReagendamentoRepository
from app.models.consulta import StatusConsulta


class ConsultaService:
    def __init__(self, db):
        self.repo          = ConsultaRepository(db)
        self.repo_reagend  = ReagendamentoRepository(db)

    def buscar_todos(self):
        return self.repo.buscar_todos()

    def svc_por_paciente(self, paciente_id: int):
        return self.repo.buscar_por_paciente(paciente_id)

    def buscar_por_id(self, id: int):
        return self.repo.buscar_por_id(id)

    def cadastrar(self, dados: dict):
        if not dados.get("paciente_id"):
            raise ValueError("Paciente é obrigatório.")
        if not dados.get("medico_id"):
            raise ValueError("Médico é obrigatório.")
        if not dados.get("data_hora"):
            raise ValueError("Data/hora é obrigatória.")
        consulta = self.repo.criar(dados)
        self._avisar_se_realizada(None, consulta)
        return consulta

    def atualizar(self, id: int, dados: dict):
        consulta = self.repo.buscar_por_id(id)
        if not consulta:
            raise ValueError("Consulta não encontrada.")
        antes = getattr(consulta.status, "value", consulta.status)
        consulta = self.repo.atualizar(id, dados)
        self._avisar_se_realizada(antes, consulta)
        return consulta

    def atualizar_status(self, id: int, status: StatusConsulta):
        consulta = self.repo.buscar_por_id(id)
        if not consulta:
            raise ValueError("Consulta não encontrada.")
        antes = getattr(consulta.status, "value", consulta.status)
        consulta = self.repo.atualizar(id, {"status": status})
        self._avisar_se_realizada(antes, consulta)
        return consulta

    # ── aviso WhatsApp: cadastro (qualquer status) e toda mudança de status ──
    def _avisar_se_realizada(self, antes, consulta):
        try:
            if not consulta:
                return
            agora = getattr(consulta.status, "value", consulta.status)
            if agora != antes:
                from app.services.whatsapp_service import notificar
                medico = getattr(consulta.medico, "nome", "") if hasattr(consulta, "medico") else ""
                desc = f"consulta{' com Dr(a). ' + medico if medico else ''} ({agora})"
                notificar(consulta.paciente, desc, consulta.data_hora)
        except Exception as e:
            print(f"[whatsapp] aviso de consulta não enviado: {e}")

    def reagendar(self, id: int, nova_data):
        consulta = self.repo.buscar_por_id(id)
        if not consulta:
            raise ValueError("Consulta não encontrada.")

        # Salva histórico de reagendamento
        self.repo_reagend.criar({
            "consulta_id"  : id,
            "data_anterior": consulta.data_hora,
            "nova_data"    : nova_data,
            "motivo"       : "Reagendado pelo sistema",
        })

        # Atualiza consulta
        return self.repo.atualizar(id, {
            "data_hora": nova_data,
            "status"   : StatusConsulta.reagendada,
        })

    def filtrar(self, texto=None, status=None,
                medico_id=None, dt_inicio=None, dt_fim=None):
        return self.repo.filtrar(
            texto     = texto,
            status    = status,
            medico_id = medico_id,
            dt_inicio = dt_inicio,
            dt_fim    = dt_fim,
        )

    def deletar(self, id: int):
        return self.repo.deletar(id)
