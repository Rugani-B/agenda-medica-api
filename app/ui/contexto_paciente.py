# app/ui/contexto_paciente.py
"""Paciente ativo do app desktop.

O operador escolhe o paciente na aba Pacientes; as abas Consultas, Exames,
Pedidos, Adesão, Pendências e Responsáveis passam a mostrar só os dados dele.
Sem paciente ativo (None) tudo é exibido. Não é salvo entre execuções.
"""
from PyQt6.QtCore import QObject, pyqtSignal


class _ContextoPaciente(QObject):
    mudou = pyqtSignal(object)          # paciente_id ou None

    def __init__(self):
        super().__init__()
        self.id = None
        self.nome = ""

    def definir(self, paciente_id, nome: str = ""):
        if paciente_id == self.id:
            return
        self.id = paciente_id
        self.nome = nome if paciente_id else ""
        self.mudou.emit(paciente_id)

    def limpar(self):
        self.definir(None)


_ctx = None


def contexto() -> _ContextoPaciente:
    global _ctx
    if _ctx is None:
        _ctx = _ContextoPaciente()
    return _ctx


def paciente_ativo():
    return contexto().id


def filtrar(itens, attr: str = "paciente_id"):
    """Mantém só os itens do paciente ativo (ou todos, se nenhum)."""
    pid = contexto().id
    if not pid:
        return list(itens)
    if attr is None:   # itens são dicts com chave paciente_id
        return [x for x in itens if x.get("paciente_id") == pid]
    return [x for x in itens if getattr(x, attr, None) == pid]


def preencher_paciente(dialog):
    """Em diálogos de cadastro novo, já seleciona o paciente ativo."""
    pid = contexto().id
    combo = getattr(dialog, "combo_paciente", None)
    if not pid or combo is None or not combo.isEnabled():
        return
    if combo.currentData():          # já veio preenchido (edição / pedido)
        return
    idx = combo.findData(pid)
    if idx >= 0:
        combo.setCurrentIndex(idx)
