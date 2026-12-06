from sqlalchemy import Column, Integer, String, ForeignKey, DateTime
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database.base import Base


class AnexoConsulta(Base):
    """Documentos da consulta: receitas, recomendações, atestados (PDF ou imagem)."""
    __tablename__ = "anexos_consulta"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    consulta_id = Column(Integer, ForeignKey("consultas.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    nome        = Column(String(255), nullable=False)   # nome exibido ao usuário
    caminho     = Column(String(1024), nullable=False)  # URL da nuvem (ou caminho local)
    tipo        = Column(String(20),  nullable=False)   # 'pdf' | 'imagem' | 'outro'
    criado_em   = Column(DateTime, default=datetime.utcnow)

    consulta = relationship("Consulta", back_populates="anexos")

    def __repr__(self):
        return f"<AnexoConsulta {self.id} - {self.nome}>"
