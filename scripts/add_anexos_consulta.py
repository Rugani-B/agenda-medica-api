# scripts/add_anexos_consulta.py
"""Cria a tabela `anexos_consulta` (documentos anexados às consultas). Idempotente."""
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import inspect

from app.database.connection import engine
from app.models.anexo_consulta import AnexoConsulta
import app.models  # noqa: F401  (registra as demais tabelas para a FK)

if inspect(engine).has_table("anexos_consulta"):
    print("Tabela ja existe.")
else:
    AnexoConsulta.__table__.create(bind=engine)
    print("Tabela anexos_consulta criada.")
