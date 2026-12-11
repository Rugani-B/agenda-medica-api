from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QLineEdit, QTableWidget, QTableWidgetItem, QLabel,
    QMessageBox, QHeaderView, QComboBox, QDateEdit, QSizePolicy
)
from PyQt6.QtCore import Qt, QDate
from datetime import date
from PyQt6.QtGui import QFont, QColor
from app.database.connection import SessionLocal
from app.services.exame_service import ExameService
from app.services.paciente_service import PacienteService
from app.models.exame import StatusExame
from app.ui.components.dialogs.dialog_exame import DialogExame
from app.ui.components.dialogs.dialog_resultado import DialogResultado



STATUS_CORES = {
    "a_marcar" : "#f39c12",
    "agendado" : "#3498db",
    "realizado": "#2ecc71",
    "cancelado": "#e74c3c",
}

STATUS_LABELS = {
    "a_marcar" : "A Marcar",
    "agendado" : "Agendado",
    "realizado": "Realizado",
    "cancelado": "Cancelado",
}


from app.ui.contexto_paciente import filtrar as _filtrar_pac, preencher_paciente, paciente_ativo

class TelaExames(QWidget):
    def __init__(self):
        super().__init__()
        self.db               = SessionLocal()
        self.service          = ExameService(self.db)
        self.service_paciente = PacienteService(self.db)
        self._setup_ui()
        self._aplicar_filtros()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        layout.setContentsMargins(15, 15, 15, 15)

        titulo = QLabel("🧪 Exames")
        titulo.setFont(QFont("Arial", 16, QFont.Weight.Bold))
        titulo.setFixedHeight(30)
        layout.addWidget(titulo)

        layout.addLayout(self._criar_filtros())
        layout.addWidget(self._criar_tabela())
        layout.addLayout(self._criar_rodape())

    def _criar_filtros(self):
        layout_filtros = QVBoxLayout()

        linha1 = QHBoxLayout()

        self.input_busca = QLineEdit()
        self.input_busca.setPlaceholderText("🔍 Buscar paciente...")
        self.input_busca.setFixedHeight(32)
        self.input_busca.textChanged.connect(self._aplicar_filtros)

        self.combo_status = QComboBox()
        self.combo_status.setFixedHeight(32)
        self.combo_status.addItem("Todos os status", None)
        for s in StatusExame:
            self.combo_status.addItem(STATUS_LABELS.get(s.value, s.value.capitalize()), s)
        self.combo_status.currentIndexChanged.connect(self._aplicar_filtros)

        linha1.addWidget(self.input_busca)
        linha1.addWidget(self.combo_status)

        linha2 = QHBoxLayout()

        # Período exibido (sem calendários): ano corrente por padrão
        hoje = date.today()
        self._dt_inicio = date(hoje.year, 1, 1)
        self._dt_fim    = date(hoje.year, 12, 31)
        self.lbl_periodo = QLabel()
        self.lbl_periodo.setStyleSheet("font-weight: bold; color: #21618c;")
        self._atualizar_rotulo_periodo()

        # Seletor de ano (anos com exames + próximo ano) e "Todos os anos"
        lbl_ano = QLabel("Ano:")
        self.combo_ano = QComboBox()
        self.combo_ano.setFixedHeight(32)
        self.combo_ano.setMinimumWidth(130)
        self._preencher_anos()
        self.combo_ano.currentIndexChanged.connect(self._mudar_ano)

        btn_limpar = QPushButton("🔄 Limpar Filtros")
        btn_limpar.setFixedHeight(32)
        btn_limpar.clicked.connect(self._limpar_filtros)

        linha2.addWidget(lbl_ano)
        linha2.addWidget(self.combo_ano)
        linha2.addSpacing(12)
        linha2.addWidget(self.lbl_periodo)
        linha2.addStretch()
        linha2.addWidget(btn_limpar)

        layout_filtros.addLayout(linha1)
        layout_filtros.addLayout(linha2)
        return layout_filtros

    def _criar_tabela(self):
        self.tabela = QTableWidget()
        self.tabela.setColumnCount(8)
        self.tabela.setHorizontalHeaderLabels([
            "ID", "Paciente", "Médico", "Tipo de Exame", "Local", "Data/Hora", "Status", "Resultado"
        ])
        header = self.tabela.horizontalHeader()
        # Col 0 – ID: fixa e estreita
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.tabela.setColumnWidth(0, 45)
        # Col 1 – Paciente: estica e absorve o espaço extra
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # Demais colunas: tamanho interativo
        for col in range(2, 8):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        self.tabela.setColumnWidth(2, 200)   # Médico
        self.tabela.setColumnWidth(3, 200)   # Tipo de Exame
        self.tabela.setColumnWidth(4, 150)   # Local
        self.tabela.setColumnWidth(5, 130)   # Data/Hora
        self.tabela.setColumnWidth(6, 90)    # Status
        self.tabela.setColumnWidth(7, 220)   # Resultado
        self.tabela.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tabela.setAlternatingRowColors(True)
        self.tabela.doubleClicked.connect(self._abrir_dialog_editar)
        self.tabela.setStyleSheet("""
            QTableWidget {
                background-color: #eaf4fb;
                alternate-background-color: #d6eaf8;
                gridline-color: #aed6f1;
            }
            QHeaderView::section {
                background-color: #2980b9;
                color: white;
                font-weight: bold;
                padding: 4px;
                border: none;
            }
        """)
        return self.tabela

    def _criar_rodape(self):
        rodape = QHBoxLayout()

        btn_novo    = QPushButton("➕ Novo Exame")
        btn_editar  = QPushButton("✏️ Editar")
        btn_deletar = QPushButton("🗑️ Deletar")
        btn_atualizar = QPushButton("🔃 Atualizar")
        self.btn_atualizar = btn_atualizar

        btn_novo.clicked.connect(self._abrir_dialog_novo)
        btn_editar.clicked.connect(self._abrir_dialog_editar)
        btn_deletar.clicked.connect(self._deletar)
        btn_atualizar.clicked.connect(self._atualizar)

        btn_resultado = QPushButton("📄 Ver Resultado")
        btn_resultado.setFixedHeight(32)
        btn_resultado.clicked.connect(self._ver_resultado)
        rodape.addWidget(btn_resultado)

        for btn in [btn_novo, btn_editar, btn_deletar]:
            btn.setFixedHeight(32)
            rodape.addWidget(btn)

        rodape.addStretch()
        btn_atualizar.setFixedHeight(46)
        btn_atualizar.setMinimumWidth(190)
        btn_atualizar.setStyleSheet("""
            QPushButton {
                background-color: #2980b9;
                color: white;
                border-radius: 6px;
                font-weight: bold;
                font-size: 15px;
                padding: 0 18px;
            }
            QPushButton:hover { background-color: #21618c; }
            QPushButton:disabled { background-color: #e67e22; color: white; }
        """)
        rodape.addWidget(btn_atualizar)
        return rodape

    def _ver_resultado(self):
        exame = self._exame_selecionado()
        if not exame:
            return
        dlg = DialogResultado(
            resultado=exame.resultado or "",
            editavel=False,   # ← só leitura na tela de exames
            parent=self
        )
        dlg.exec()



    def _criar_legenda(self):
        from PyQt6.QtWidgets import QFrame, QGridLayout
        legenda = QFrame()
        grid    = QGridLayout(legenda)
        grid.setSpacing(4)

        for i, (status, cor) in enumerate(STATUS_CORES.items()):
            caixa = QLabel()
            caixa.setFixedSize(14, 14)
            caixa.setStyleSheet(f"background-color: {cor}; border-radius: 3px;")
            lbl = QLabel(STATUS_LABELS.get(status, status.capitalize()))
            lbl.setStyleSheet("font-size: 11px;")
            grid.addWidget(caixa, i, 0)
            grid.addWidget(lbl,   i, 1)

        return legenda

    # ── Carregar / Filtrar ─────────────────────────────
    def _carregar_exames(self, exames=None):
        if exames is None:
            exames = self.service.buscar_todos()
        exames = _filtrar_pac(exames)

        self.tabela.setRowCount(0)

        for e in exames:
            row = self.tabela.rowCount()
            self.tabela.insertRow(row)

            data_str  = e.data_hora.strftime("%d/%m/%Y %H:%M") if e.data_hora else ""
            status    = e.status.value if e.status else ""
            cor       = STATUS_CORES.get(status, "#ffffff")
            tipo_nome = e.tipo_exame.nome if e.tipo_exame else "—"
            local_nom = e.local.nome      if e.local      else "—"
            tem_resultado = bool(e.resultado and e.resultado.strip())
            tem_anexo     = bool(e.anexos)
            if tem_resultado and tem_anexo:
                resultado = "📝 Resultado  📎 Anexo"
            elif tem_resultado:
                resultado = "📝 Resultado"
            elif tem_anexo:
                resultado = "📎 Anexo"
            else:
                resultado = "Vazio"
            medico_nom = e.medico.nome if e.medico else "—"       # ← novo

            self.tabela.setItem(row, 0, QTableWidgetItem(str(e.id)))
            self.tabela.setItem(row, 1, QTableWidgetItem(e.paciente.nome if e.paciente else "—"))
            self.tabela.setItem(row, 2, QTableWidgetItem(medico_nom))      # ← novo
            self.tabela.setItem(row, 3, QTableWidgetItem(tipo_nome))
            self.tabela.setItem(row, 4, QTableWidgetItem(local_nom))
            self.tabela.setItem(row, 5, QTableWidgetItem(data_str))
            self.tabela.setItem(row, 6, QTableWidgetItem(STATUS_LABELS.get(status, status.capitalize())))
            self.tabela.setItem(row, 7, QTableWidgetItem(resultado))

            for col in range(self.tabela.columnCount()):
                item = self.tabela.item(row, col)
                if item:
                    if col == 6:  # coluna Status
                        item.setBackground(QColor(cor))
                        item.setForeground(QColor("#ffffff"))
                    elif col == 7:  # coluna Resultado
                        if tem_resultado or tem_anexo:
                            item.setBackground(QColor("#d5f5e3"))   # verde claro
                            item.setForeground(QColor("#1a7a3c"))
                        else:
                            item.setBackground(QColor("#f2f3f4"))   # cinza claro
                            item.setForeground(QColor("#999999"))
                    else:
                        bg = "#eaf4fb" if row % 2 == 0 else "#d6eaf8"
                        item.setBackground(QColor(bg))

    def _aplicar_filtros(self):
        texto     = self.input_busca.text().strip() or None
        status    = self.combo_status.currentData()
        dt_inicio = self._dt_inicio
        dt_fim    = self._dt_fim
        exames    = self.service.filtrar(
            texto=texto, status=status,
            dt_inicio=dt_inicio, dt_fim=dt_fim
        )
        self._carregar_exames(exames)

    def _filtrar_por_periodo(self, dt_inicio, dt_fim):
        self._dt_inicio, self._dt_fim = dt_inicio, dt_fim
        self._atualizar_rotulo_periodo()
        self._aplicar_filtros()

    def _filtrar_por_calendario_data(self, qdate: QDate):
        data = qdate.toPyDate()
        self._dt_inicio = self._dt_fim = data
        self._atualizar_rotulo_periodo()
        exames = self.service.filtrar(dt_inicio=data, dt_fim=data)
        self._carregar_exames(exames)

    def _limpar_filtros(self):
        self.input_busca.clear()
        self.combo_status.setCurrentIndex(0)
        hoje = date.today()
        self._preencher_anos()   # inclui ano novo, se virou o ano
        self.combo_ano.blockSignals(True)
        self.combo_ano.setCurrentIndex(max(0, self.combo_ano.findData(hoje.year)))
        self.combo_ano.blockSignals(False)
        self._dt_inicio = date(hoje.year, 1, 1)
        self._dt_fim    = date(hoje.year, 12, 31)
        self._atualizar_rotulo_periodo()
        self._aplicar_filtros()

    def _preencher_anos(self):
        from sqlalchemy import func
        from app.models.exame import Exame
        hoje = date.today()
        mn, mx = self.db.query(func.min(Exame.data_hora), func.max(Exame.data_hora)).one()
        ano_min = min(mn.year if mn else hoje.year, hoje.year)
        ano_max = max(mx.year if mx else hoje.year, hoje.year + 1)
        atual = self.combo_ano.currentData() if self.combo_ano.count() else hoje.year
        self.combo_ano.blockSignals(True)
        self.combo_ano.clear()
        for a in range(ano_max, ano_min - 1, -1):
            self.combo_ano.addItem(str(a), a)
        self.combo_ano.addItem("Todos os anos", 0)
        self.combo_ano.setCurrentIndex(max(0, self.combo_ano.findData(atual)))
        self.combo_ano.blockSignals(False)

    def _mudar_ano(self):
        ano = self.combo_ano.currentData()
        if ano:
            self._dt_inicio, self._dt_fim = date(ano, 1, 1), date(ano, 12, 31)
        else:
            self._dt_inicio = self._dt_fim = None
        self._atualizar_rotulo_periodo()
        self._aplicar_filtros()

    def ao_mudar_paciente(self):
        self._aplicar_filtros()

    def _atualizar_rotulo_periodo(self):
        ini, fim = self._dt_inicio, self._dt_fim
        if ini is None:
            txt = "📅 Exibindo exames de todos os anos"
        elif ini == date(ini.year, 1, 1) and fim == date(ini.year, 12, 31):
            txt = f"📅 Exibindo todos os exames de {ini.year}"
        elif ini == fim:
            txt = f"📅 Exibindo exames de {ini:%d/%m/%Y}"
        else:
            txt = f"📅 Exibindo exames de {ini:%d/%m/%Y} a {fim:%d/%m/%Y}"
        self.lbl_periodo.setText(txt)

    def _atualizar(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QTimer
        btn = self.btn_atualizar
        btn.setEnabled(False)
        btn.setText("⏳ Atualizando...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        ok = True
        try:
            self.db.rollback()    # ← encerra transação para ver dados novos (REPEATABLE READ)
            self.db.expire_all()
            self._limpar_filtros()
        except Exception as e:
            ok = False
            QMessageBox.warning(self, "Erro", f"Falha ao atualizar dados:\n{e}")
        finally:
            QApplication.restoreOverrideCursor()
            btn.setText("✅ Atualizado" if ok else "🔃 Atualizar")
            btn.setEnabled(True)
            QTimer.singleShot(1500, lambda: btn.setText("🔃 Atualizar"))

    # ── Dialogs ───────────────────────────────────────
    def _abrir_dialog_novo(self):
        dlg = DialogExame(self.db)
        preencher_paciente(dlg)
        if dlg.exec():
            self._aplicar_filtros()

    def _abrir_dialog_editar(self):
        exame = self._exame_selecionado()
        if not exame:
            return
        dlg = DialogExame(self.db, exame=exame)
        if dlg.exec():
            self._aplicar_filtros()

    def _deletar(self):
        exame = self._exame_selecionado()
        if not exame:
            return
        resp = QMessageBox.question(
            self, "Confirmar",
            f"Deletar exame de {exame.paciente.nome}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if resp == QMessageBox.StandardButton.Yes:
            self.service.deletar(exame.id)
            self._aplicar_filtros()

    def _exame_selecionado(self):
        row = self.tabela.currentRow()
        if row < 0:
            QMessageBox.warning(self, "Atenção", "Selecione um exame.")
            return None
        id_item = self.tabela.item(row, 0)
        if not id_item:
            return None
        return self.service.buscar_por_id(int(id_item.text()))
