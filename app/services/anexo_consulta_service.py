"""Anexos de consulta (receitas, recomendações, atestados). Mesmo fluxo dos anexos de exame:
cópia local em Gestao_Agenda_Docs + upload para a nuvem (URL salva em `caminho`)."""
import os
import shutil
from datetime import datetime

from app.models.anexo_consulta import AnexoConsulta
from app.services.anexo_exame_service import DOCS_ROOT, _detectar_tipo, _pasta_paciente


class AnexoConsultaService:
    def __init__(self, db):
        self.db = db

    def buscar_por_consulta(self, consulta_id: int):
        return (self.db.query(AnexoConsulta)
                .filter(AnexoConsulta.consulta_id == consulta_id)
                .order_by(AnexoConsulta.criado_em)
                .all())

    def anexar(self, consulta_id: int, paciente_id: int, paciente_nome: str,
               caminho_origem: str) -> AnexoConsulta:
        from app.services.cloudinary_service import upload_anexo

        caminho_origem = os.path.normpath(caminho_origem)
        if caminho_origem.startswith(os.path.normpath(DOCS_ROOT)):
            caminho_local = caminho_origem
        else:
            pasta = _pasta_paciente(paciente_id, paciente_nome)
            nome_arquivo = os.path.basename(caminho_origem)
            destino = os.path.join(pasta, nome_arquivo)
            if os.path.exists(destino):
                base, ext = os.path.splitext(nome_arquivo)
                nome_arquivo = f"{base}_{datetime.now():%Y%m%d_%H%M%S}{ext}"
                destino = os.path.join(pasta, nome_arquivo)
            shutil.copy2(caminho_origem, destino)
            caminho_local = destino

        nome_arquivo = os.path.basename(caminho_local)
        try:
            url = upload_anexo(caminho_local, paciente_id, nome_arquivo)
        except Exception:
            url = caminho_local

        anexo = AnexoConsulta(consulta_id=consulta_id, nome=nome_arquivo, caminho=url,
                              tipo=_detectar_tipo(caminho_local), criado_em=datetime.utcnow())
        self.db.add(anexo)
        self.db.commit()
        return anexo

    def remover(self, anexo_id: int, apagar_arquivo: bool = False):
        anexo = self.db.get(AnexoConsulta, anexo_id)
        if not anexo:
            return
        if apagar_arquivo and os.path.exists(anexo.caminho):
            os.remove(anexo.caminho)
        self.db.delete(anexo)
        self.db.commit()
