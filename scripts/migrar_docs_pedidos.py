# scripts/migrar_docs_pedidos.py
"""Envia para a nuvem os documentos de pedidos de exame que estão só neste computador,
para o portal da família conseguir abri-los. Pode ser executado mais de uma vez."""
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

from app.database.connection import SessionLocal
import app.models  # noqa: F401
from app.models.pedido_exame import PedidoExame
from app.services.cloudinary_service import upload_anexo

db = SessionLocal()
try:
    pedidos = [p for p in db.query(PedidoExame).filter(PedidoExame.documento_path.isnot(None)).all()
               if not p.documento_path.startswith("http")]
    print(f"{len(pedidos)} documento(s) de pedido para enviar.")
    for p in pedidos:
        caminho = p.documento_path
        if not os.path.exists(caminho):
            print(f"  pedido {p.id}: arquivo nao encontrado neste computador")
            continue
        try:
            p.documento_path = upload_anexo(caminho, p.paciente_id, os.path.basename(caminho))
            db.commit()
            print(f"  pedido {p.id}: enviado")
        except Exception as e:
            db.rollback()
            print(f"  pedido {p.id}: erro {e}")
finally:
    db.close()
