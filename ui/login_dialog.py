from PyQt6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QFrame, QRadioButton, QButtonGroup, QMessageBox, QProgressBar
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QFont, QCursor
from core.auth_service import AuthService
from core.network_service import NetworkClient, get_local_ip
from core.config import AppConfig

class LoginDialog(QDialog):
    """
    نافذة تسجيل الدخول الموحدة مع خيارات الربط بشبكة الوايفاي والمزامنة المركزية
    (تدعم دخول المدير العام، مسيري الإقامات، والربط عن بُعد مع العمل دون اتصال)
    """

    login_successful = pyqtSignal(dict, str, str)

    def __init__(self, auth_service: AuthService, parent=None):
        super().__init__(parent)
        self.auth_svc = auth_service
        self.authenticated_user = None

        self.setWindowTitle("تسجيل الدخول - نظام تسيير مخزون الإطعام الجامعي")
        self.setFixedSize(520, 540)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._auto_upd_worker = None

        self.init_ui()

        self.auto_upd_timer = QTimer(self)
        self.auto_upd_timer.timeout.connect(self._check_mandatory_auto_update)
        self.auto_upd_timer.start(120000)
        QTimer.singleShot(600, self._check_mandatory_auto_update)

    def init_ui(self):
        from ui.theme import ThemeManager
        self.setStyleSheet(ThemeManager.get_login_stylesheet())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(25, 20, 25, 20)
        layout.setSpacing(12)

        # 1. الترويسة والشعار
        header_frame = QFrame()
        header_frame.setObjectName("LoginHeader")
        hf_layout = QVBoxLayout(header_frame)
        hf_layout.setContentsMargins(15, 14, 15, 14)
        hf_layout.setSpacing(4)
        hf_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_onou = QLabel("الجمهورية الجزائرية الديمقراطية الشعبية")
        lbl_onou.setStyleSheet("color: #94A3B8; font-size: 11px; font-weight: bold;")
        lbl_onou.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_title = QLabel("نظام تسيير مخزون الإطعام الجامعي")
        lbl_title.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: bold;")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_sub = QLabel("الإقامات الجامعية - الربط الموحد عبر شبكة الوايفاي")
        lbl_sub.setStyleSheet("color: #2DD4BF; font-size: 12px; font-weight: bold;")
        lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        hf_layout.addWidget(lbl_onou)
        hf_layout.addWidget(lbl_title)
        hf_layout.addWidget(lbl_sub)
        layout.addWidget(header_frame)

        # 2. حقول اسم المستخدم وكلمة المرور
        form_frame = QFrame()
        form_frame.setObjectName("LoginFormCard")
        ff_layout = QVBoxLayout(form_frame)
        ff_layout.setContentsMargins(18, 14, 18, 14)
        ff_layout.setSpacing(8)

        lbl_u = QLabel("اسم المستخدم (Username):")
        lbl_u.setStyleSheet("color: #1E293B; font-weight: bold; font-size: 12px;")
        ff_layout.addWidget(lbl_u)

        self.txt_username = QLineEdit()
        self.txt_username.setFixedHeight(36)
        self.txt_username.setPlaceholderText("أدخل اسم المستخدم...")
        self.txt_username.setText("")
        self.txt_username.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.txt_username.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        ff_layout.addWidget(self.txt_username)

        lbl_p = QLabel("كلمة المرور (Password):")
        lbl_p.setStyleSheet("color: #1E293B; font-weight: bold; font-size: 12px;")
        ff_layout.addWidget(lbl_p)

        self.txt_password = QLineEdit()
        self.txt_password.setFixedHeight(36)
        self.txt_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_password.setPlaceholderText("أدخل كلمة المرور...")
        self.txt_password.setText("")
        self.txt_password.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.txt_password.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.txt_password.returnPressed.connect(self.do_login)
        ff_layout.addWidget(self.txt_password)

        layout.addWidget(form_frame)

        # 3. إعدادات شبكة الوايفاي وتثبيت الإعدادات
        self.net_frame = QFrame()
        self.net_frame.setObjectName("LoginNetCard")
        self.nf_layout = QVBoxLayout(self.net_frame)
        self.nf_layout.setContentsMargins(16, 12, 16, 12)
        self.nf_layout.setSpacing(6)

        self.build_net_card()
        layout.addWidget(self.net_frame)

        # 4. أزرار التحكم
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)

        self.btn_login = QPushButton("دخول إلى النظام 🔒")
        self.btn_login.setObjectName("BtnLogin")
        self.btn_login.setFixedHeight(42)
        self.btn_login.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_login.clicked.connect(self.do_login)

        self.btn_cancel = QPushButton("إلغاء ❌")
        self.btn_cancel.setObjectName("BtnCancel")
        self.btn_cancel.setFixedHeight(42)
        self.btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.reject)

        btn_layout.addWidget(self.btn_login)
        btn_layout.addWidget(self.btn_cancel)
        layout.addLayout(btn_layout)

        # 5. شريط التحديث الإلزامي التلقائي (يظهر فقط عند توفر وتنزيل إصدار جديد)
        self.lbl_auto_update = QLabel("")
        self.lbl_auto_update.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_auto_update.setStyleSheet("color: #38BDF8; font-weight: bold; font-size: 11px;")
        self.lbl_auto_update.setVisible(False)
        self.pb_auto_update = QProgressBar()
        self.pb_auto_update.setFixedHeight(7)
        self.pb_auto_update.setVisible(False)
        layout.addWidget(self.lbl_auto_update)
        layout.addWidget(self.pb_auto_update)

    def build_net_card(self):
        # مسح العناصر السابقة
        while self.nf_layout.count():
            it = self.nf_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                while it.layout().count():
                    sit = it.layout().takeAt(0)
                    if sit.widget():
                        sit.widget().deleteLater()

        cfg = AppConfig.load()
        is_client = AppConfig.is_client_mode()

        net_hdr_layout = QHBoxLayout()
        if is_client:
            r_name = cfg.get("residence_name", "الإقامة المخصصة")
            lbl_mode_badge = QLabel(f"🏫 محطة إقامة: {r_name}")
            lbl_mode_badge.setStyleSheet("font-weight: bold; font-size: 12px; color: #38BDF8;")
            srv_url = AppConfig.get_server_url()
            lbl_mode_desc = QLabel(f"🌐 خادم المديرية: {srv_url}  |  🔒 الإعدادات مقفلة ومثبتة")
            lbl_mode_desc.setStyleSheet("font-size: 11px; color: #CBD5E1;")
        else:
            lbl_mode_badge = QLabel("🏢 خادم الإدارة المركزية (مديرية الخدمات الجامعية)")
            lbl_mode_badge.setStyleSheet("font-weight: bold; font-size: 12px; color: #10B981;")
            srv_url = AppConfig.get_server_url()
            lbl_mode_desc = QLabel(f"🌐 عنوان هذا الخادم: {srv_url}  |  الربط المركزي")
            lbl_mode_desc.setStyleSheet("font-size: 11px; color: #CBD5E1;")

        btn_net_cfg = QPushButton("🔐 تعديل الإعدادات (خاص بالمديرية)")
        btn_net_cfg.setStyleSheet("""
            QPushButton {
                background-color: #1E293B;
                color: #FCD34D;
                border: 1px solid #475569;
                border-radius: 4px;
                padding: 4px 8px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #334155;
            }
        """)
        btn_net_cfg.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_net_cfg.clicked.connect(self.open_network_settings)

        net_hdr_layout.addWidget(lbl_mode_badge)
        net_hdr_layout.addStretch()
        net_hdr_layout.addWidget(btn_net_cfg)

        self.nf_layout.addLayout(net_hdr_layout)
        self.nf_layout.addWidget(lbl_mode_desc)

    def open_network_settings(self):
        from ui.widgets.network_settings_dialog import NetworkSettingsDialog
        if NetworkSettingsDialog.open_with_admin_auth(self.auth_svc.db, parent=self):
            self.build_net_card()

    def _check_mandatory_auto_update(self):
        """فحص وتنزيل التحديثات الإلزامية في الخلفية فور تشغيل البرنامج وقبل الدخول"""
        try:
            from ui.update_dialog import AutoUpdateWorker
            if self._auto_upd_worker and self._auto_upd_worker.isRunning():
                return
            self._auto_upd_worker = AutoUpdateWorker(self)
            self._auto_upd_worker.update_started.connect(self._on_login_auto_upd_started)
            self._auto_upd_worker.progress.connect(self._on_login_auto_upd_progress)
            self._auto_upd_worker.finished.connect(self._on_login_auto_upd_finished)
            self._auto_upd_worker.start()
        except Exception:
            pass

    def _on_login_auto_upd_started(self, ver: str):
        self.lbl_auto_update.setText(f"🚀 تم اكتشاف تحديث إلزامي جديد (v{ver}) — جاري التثبيت التلقائي...")
        self.lbl_auto_update.setVisible(True)
        self.pb_auto_update.setValue(5)
        self.pb_auto_update.setVisible(True)
        self.btn_login.setEnabled(False)

    def _on_login_auto_upd_progress(self, pct: int, ver: str):
        self.pb_auto_update.setValue(max(0, min(100, pct)))
        self.lbl_auto_update.setText(f"⬇️ جاري تنزيل التحديث الإلزامي (v{ver}): {pct}%")

    def _on_login_auto_upd_finished(self, ok: bool, ver: str, msg: str):
        if ok:
            self.pb_auto_update.setValue(100)
            self.lbl_auto_update.setStyleSheet("color: #10B981; font-weight: bold; font-size: 11px;")
            self.lbl_auto_update.setText(f"✅ تم تثبيت الإصدار {ver} بنجاح — إعادة التشغيل الآن...")
            try:
                if hasattr(self, "auto_upd_timer") and self.auto_upd_timer:
                    self.auto_upd_timer.stop()
                keep = getattr(self.auth_svc.db, "_keep_alive", None)
                if keep:
                    keep.close()
            except Exception:
                pass
            from core.update_service import UpdateService
            QTimer.singleShot(500, UpdateService.restart_application)
        else:
            self.pb_auto_update.setVisible(False)
            self.lbl_auto_update.setVisible(False)
            self.btn_login.setEnabled(True)

    def do_login(self):
        user = self.txt_username.text().strip()
        pwd = self.txt_password.text().strip()

        if not user or not pwd:
            QMessageBox.warning(self, "بيانات ناقصة", "يرجى إدخال اسم المستخدم وكلمة المرور")
            return

        cfg = AppConfig.load()
        is_remote = AppConfig.is_client_mode()
        net_mode = "CLIENT" if is_remote else "SERVER"
        server_ip = cfg.get("server_host", "127.0.0.1")
        port = cfg.get("server_port", 8050)

        try:
            if is_remote:
                # التحقق أولاً عبر عميل الشبكة
                try:
                    client = NetworkClient(server_host=server_ip, port=port)
                    res = client.login(user, pwd)
                    user_data = res["user"]
                except Exception as net_err:
                    # عند انقطاع الاتصال بالخادم: التحقق المحلي لضمان عدم توقف العمل الميداني (Offline Resilience)
                    local_user = self.auth_svc.login(user, pwd)
                    if local_user:
                        user_data = local_user
                        user_data["is_offline"] = True
                        QMessageBox.information(
                            self,
                            "وضع العمل دون اتصال (Offline Mode)",
                            "تعذر الاتصال بخادم المديرية في الوقت الحالي.\nتم تسجيل الدخول بنجاح بالاعتماد على قاعدة البيانات المحلية.\nستتم مزامنة كافة العمليات تلقائياً في الخلفية فور استعادة الاتصال."
                        )
                    else:
                        raise net_err
            else:
                # التحقق المباشر محلياً
                user_data = self.auth_svc.login(user, pwd)
                if not user_data:
                    QMessageBox.critical(self, "خطأ في الدخول", "اسم المستخدم أو كلمة المرور غير صحيحة")
                    return

            self.authenticated_user = user_data
            self.login_successful.emit(user_data, net_mode, server_ip)
            self.accept()

        except PermissionError as pe:
            QMessageBox.critical(self, "تم رفض الدخول", str(pe))
        except Exception as e:
            QMessageBox.critical(self, "خطأ في الاتصال", f"تعذر الاتصال بقاعدة البيانات أو خادم المديرية:\n{e}")
