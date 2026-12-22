from PyQt6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QMessageBox, QFileDialog, QProgressBar,
    QTextBrowser, QScrollArea
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QCursor
import os
from core.update_service import UpdateService

class OnlineCheckWorker(QThread):
    finished = pyqtSignal(bool, dict, str)

    def run(self):
        has_update, data, msg = UpdateService.check_online_update()
        self.finished.emit(has_update, data or {}, msg)

class OnlineDownloadWorker(QThread):
    progress = pyqtSignal(int)
    finished = pyqtSignal(bool, str)

    def __init__(self, download_url: str):
        super().__init__()
        self.download_url = download_url

    def run(self):
        ok, msg = UpdateService.download_and_install_online_update(
            self.download_url, progress_callback=self.progress.emit
        )
        self.finished.emit(ok, msg)

class UpdateDialog(QDialog):
    """
    نافذة إدارة التحديثات وتثبيتها بنقرة زر واحدة
    تدعم التحديث من فلاشة USB أو عبر الإنترنت مع استقلالية تامة للبيانات
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("تحديثات المنظومة والإصدارات - ONOU")
        self.setFixedSize(650, 680)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.selected_patch_info = None
        self.online_update_info = None
        self.init_ui()
        self.scan_usb_patches()

    def init_ui(self):
        from ui.theme import ThemeManager
        self.setStyleSheet(ThemeManager.get_login_stylesheet())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)

        # 1. الترويسة
        header_frame = QFrame()
        header_frame.setObjectName("LoginHeader")
        hf_layout = QVBoxLayout(header_frame)
        hf_layout.setContentsMargins(15, 12, 15, 12)
        hf_layout.setSpacing(4)
        hf_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_app = QLabel("نظام تسيير مخزون الإطعام الجامعي")
        lbl_app.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lbl_app.setAlignment(Qt.AlignmentFlag.AlignCenter)

        lbl_title = QLabel("مركز التحديثات والترقيات التلقائية 🚀")
        lbl_title.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: bold;")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        curr_ver = UpdateService.get_current_version()
        lbl_sub = QLabel(f"الإصدار الحالي المثبت: {curr_ver}  |  البيانات مستقلة ومحمية 100%")
        lbl_sub.setStyleSheet("color: #2DD4BF; font-size: 12px; font-weight: bold;")
        lbl_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)

        hf_layout.addWidget(lbl_app)
        hf_layout.addWidget(lbl_title)
        hf_layout.addWidget(lbl_sub)
        layout.addWidget(header_frame)

        # ضمان استقلالية البيانات
        lbl_guarantee = QLabel("🛡️ استقلالية تامة للبيانات: التحديثات ترقي الواجهات، التقارير، والوظائف البرمجية فقط دون لمس قاعدة البيانات أو الوصولات أو التراخيص مطلقاً.")
        lbl_guarantee.setStyleSheet("""
            background-color: rgba(13, 148, 136, 0.15);
            border: 1px solid #0D9488;
            border-radius: 6px;
            padding: 8px 12px;
            color: #5EEAD4;
            font-size: 11px;
            font-weight: bold;
        """)
        lbl_guarantee.setWordWrap(True)
        layout.addWidget(lbl_guarantee)

        # 2. القناة الأولى: التحديث عبر فلاشة USB
        usb_card = QFrame()
        usb_card.setObjectName("LoginNetCard")
        uc_layout = QVBoxLayout(usb_card)
        uc_layout.setContentsMargins(14, 12, 14, 12)
        uc_layout.setSpacing(8)

        uc_title_row = QHBoxLayout()
        lbl_usb_title = QLabel("💾 1. التحديث عبر فلاشة USB أو ملف محلي (Offline):")
        lbl_usb_title.setStyleSheet("color: #F8FAFC; font-weight: bold; font-size: 13px;")
        uc_title_row.addWidget(lbl_usb_title)
        uc_title_row.addStretch()

        btn_rescan_usb = QPushButton("إعادة فحص الفلاشة ⟳")
        btn_rescan_usb.setFixedHeight(28)
        btn_rescan_usb.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_rescan_usb.clicked.connect(self.scan_usb_patches)
        uc_title_row.addWidget(btn_rescan_usb)
        uc_layout.addLayout(uc_title_row)

        self.lbl_usb_status = QLabel("جاري فحص الفلاشات المتصلة...")
        self.lbl_usb_status.setStyleSheet("color: #CBD5E1; font-size: 11px;")
        uc_layout.addWidget(self.lbl_usb_status)

        # تفاصيل حزمة التحديث المكتشفة في الفلاشة
        self.usb_details_frame = QFrame()
        self.usb_details_frame.setStyleSheet("background-color: rgba(15, 23, 42, 0.6); border: 1px solid #334155; border-radius: 6px; padding: 8px;")
        udf_layout = QVBoxLayout(self.usb_details_frame)
        udf_layout.setSpacing(4)

        self.lbl_patch_name = QLabel()
        self.lbl_patch_name.setStyleSheet("font-weight: bold; color: #38BDF8; font-size: 12px;")
        self.lbl_patch_notes = QLabel()
        self.lbl_patch_notes.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.lbl_patch_notes.setWordWrap(True)

        udf_layout.addWidget(self.lbl_patch_name)
        udf_layout.addWidget(self.lbl_patch_notes)
        uc_layout.addWidget(self.usb_details_frame)
        self.usb_details_frame.setVisible(False)

        # أزرار التحديث من فلاشة
        usb_btn_bar = QHBoxLayout()
        self.btn_install_usb = QPushButton("تثبيت التحديث المكتشف من الفلاشة بنقرة زر واحدة 🚀")
        self.btn_install_usb.setObjectName("BtnLogin")
        self.btn_install_usb.setFixedHeight(38)
        self.btn_install_usb.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_install_usb.setEnabled(False)
        self.btn_install_usb.clicked.connect(self.install_selected_usb_patch)

        btn_browse_patch = QPushButton("اختيار ملف تحديث يدوياً... 📁")
        btn_browse_patch.setFixedHeight(38)
        btn_browse_patch.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_browse_patch.clicked.connect(self.browse_patch_manually)

        usb_btn_bar.addWidget(self.btn_install_usb)
        usb_btn_bar.addWidget(btn_browse_patch)
        uc_layout.addLayout(usb_btn_bar)

        layout.addWidget(usb_card)

        # 3. القناة الثانية: التحديث عبر الإنترنت
        net_card = QFrame()
        net_card.setObjectName("LoginNetCard")
        nc_layout = QVBoxLayout(net_card)
        nc_layout.setContentsMargins(14, 12, 14, 12)
        nc_layout.setSpacing(8)

        lbl_net_title = QLabel("🌐 2. التحديث عبر الإنترنت أو شبكة المديرية (Online OTA):")
        lbl_net_title.setStyleSheet("color: #F8FAFC; font-weight: bold; font-size: 13px;")
        nc_layout.addWidget(lbl_net_title)

        net_row = QHBoxLayout()
        self.btn_check_online = QPushButton("فحص توفر تحديثات جديدة عبر الإنترنت 🌐")
        self.btn_check_online.setFixedHeight(36)
        self.btn_check_online.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_check_online.clicked.connect(self.check_online_updates)

        self.btn_install_online = QPushButton("تنزيل وتثبيت التحديث الآن ⬇️")
        self.btn_install_online.setObjectName("BtnLogin")
        self.btn_install_online.setFixedHeight(36)
        self.btn_install_online.setEnabled(True)
        self.btn_install_online.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_install_online.clicked.connect(self.install_online_update)

        net_row.addWidget(self.btn_check_online)
        net_row.addWidget(self.btn_install_online)
        nc_layout.addLayout(net_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setVisible(False)
        nc_layout.addWidget(self.progress_bar)

        self.lbl_net_status = QLabel("انقر على فحص التحديثات للتحقق من أحدث إصدار متوفر.")
        self.lbl_net_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        nc_layout.addWidget(self.lbl_net_status)

        layout.addWidget(net_card)

        # 4. زر الإغلاق
        bottom_bar = QHBoxLayout()
        btn_close = QPushButton("إغلاق النافذة ❌")
        btn_close.setObjectName("BtnCancel")
        btn_close.setFixedHeight(38)
        btn_close.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn_close.clicked.connect(self.reject)
        bottom_bar.addStretch()
        bottom_bar.addWidget(btn_close)
        layout.addLayout(bottom_bar)

    def scan_usb_patches(self):
        patches = UpdateService.scan_usb_drives_for_patches()
        if patches:
            p = patches[0]
            self.selected_patch_info = p
            self.lbl_usb_status.setText(f"✅ تم اكتشاف حزمة تحديث في الفلاشة: {p['filename']}")
            self.lbl_patch_name.setText(f"📦 {p['title']} (الإصدار: {p['version']} - الحجم: {p['size_mb']} MB)")
            changelog_txt = " • " + "\n • ".join(p["changelog"]) if p["changelog"] else "تحسينات عامة"
            self.lbl_patch_notes.setText(f"أهم التحديثات والإضافات:\n{changelog_txt}")
            self.usb_details_frame.setVisible(True)
            self.btn_install_usb.setEnabled(True)
        else:
            self.selected_patch_info = None
            self.lbl_usb_status.setText("لم يتم العثور على ملف تحديث (.dou_patch) في الفلاشات المتصلة حالياً.")
            self.usb_details_frame.setVisible(False)
            self.btn_install_usb.setEnabled(False)

    def browse_patch_manually(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "اختر ملف التحديث", "", "ONOU Patch Files (*.dou_patch *.patch *.zip);;All Files (*)"
        )
        if file_path:
            p = UpdateService.inspect_patch_file(file_path)
            if p:
                self.selected_patch_info = p
                self.lbl_usb_status.setText(f"تم اختيار ملف التحديث بنجاح: {p['filename']}")
                self.lbl_patch_name.setText(f"📦 {p['title']} (الإصدار: {p['version']} - الحجم: {p['size_mb']} MB)")
                changelog_txt = " • " + "\n • ".join(p["changelog"]) if p["changelog"] else "تحسينات عامة"
                self.lbl_patch_notes.setText(f"أهم التحديثات والإضافات:\n{changelog_txt}")
                self.usb_details_frame.setVisible(True)
                self.btn_install_usb.setEnabled(True)
            else:
                QMessageBox.critical(self, "خطأ", "الملف المحدد غير صالح أو ليس حزمة تحديث معتمدة.")

    def install_selected_usb_patch(self):
        if not self.selected_patch_info:
            return

        patch_path = self.selected_patch_info["patch_path"]
        ver = self.selected_patch_info["version"]

        reply = QMessageBox.question(
            self, "تأكيد التحديث",
            f"هل أنت متأكد من تثبيت التحديث للإصدار {ver} الآن؟\n\n"
            f"• سيتم استبدال ملفات الكود والواجهات تلقائياً.\n"
            f"• قاعدة البيانات والبيانات محفوظة ومستقلة 100%.\n"
            f"• سيتم إعادة تشغيل البرنامج فوراً بعد التثبيت.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            ok, msg = UpdateService.install_update(patch_path, backup_code=True)
            if ok:
                QMessageBox.information(self, "تم التحديث بنجاح", msg)
                UpdateService.restart_application()
            else:
                QMessageBox.critical(self, "فشل التحديث", msg)

    def check_online_updates(self, auto_install: bool = False):
        self.auto_install_after_check = auto_install
        self.btn_check_online.setEnabled(False)
        self.btn_check_online.setText("جاري الاتصال بالسحابة... ⏳")
        self.lbl_net_status.setText("جاري الاتصال بخادم التحديثات السحابي (يرجى الانتظار، قد يستغرق لحظات للاستيقاظ)...")

        self.check_worker = OnlineCheckWorker()
        self.check_worker.finished.connect(self.on_online_check_finished)
        self.check_worker.start()

    def on_online_check_finished(self, has_update: bool, data: dict, msg: str):
        self.btn_check_online.setEnabled(True)
        self.btn_check_online.setText("فحص توفر تحديثات جديدة عبر الإنترنت 🌐")
        self.lbl_net_status.setText(msg)
        self.online_update_info = data if (data and data.get("download_url")) else None

        if has_update and data:
            self.btn_install_online.setEnabled(True)
            self.btn_install_online.setText(f"تنزيل وتثبيت الإصدار {data.get('version')} الآن ⬇️")
            if getattr(self, "auto_install_after_check", False):
                self.auto_install_after_check = False
                self.install_online_update()
        elif data and data.get("download_url"):
            self.btn_install_online.setEnabled(True)
            self.btn_install_online.setText(f"تنزيل وإعادة تثبيت الإصدار {data.get('version', '')} ⬇️")
            if getattr(self, "auto_install_after_check", False):
                self.auto_install_after_check = False
                self.install_online_update()
        else:
            was_auto = getattr(self, "auto_install_after_check", False)
            self.auto_install_after_check = False
            self.btn_install_online.setEnabled(True)
            self.btn_install_online.setText("تنزيل وتثبيت التحديث الآن ⬇️")
            if was_auto:
                if self.selected_patch_info:
                    p = self.selected_patch_info
                    msg = "الخادم السحابي لا يحتوي على رابط تنزيل مباشر حالياً.\n\nتم اكتشاف حزمة التحديث (" + p.get('version', '') + ") جاهزة ومكتملة في الفلاش ديسك المتصلة!\n\nهل ترغب في تثبيت التحديث الآن من الفلاش ديسك فوراً؟"
                    reply = QMessageBox.question(
                        self, "تثبيت التحديث من الفلاش ديسك",
                        msg,
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                    )
                    if reply == QMessageBox.StandardButton.Yes:
                        self.install_selected_usb_patch()
                else:
                    msg = "الخادم السحابي (Render) بانتظار رفع ملفات الإصدار 3.3.6 إليه عبر صفحة GitHub.\n\nيمكنك تثبيت التحديث فوراً وبنقرة واحدة عبر الفلاش ديسك أو النقر على 'تثبيت تحديث محلي يدوي'."
                    QMessageBox.information(
                        self, "حالة السحابة",
                        msg
                    )

    def install_online_update(self):
        if not self.online_update_info or not self.online_update_info.get("download_url"):
            # إذا لم يتم الفحص مسبقاً، نفحص الآن تلقائياً ثم ننزل فوراً
            self.lbl_net_status.setText("جاري الاتصال بالسحابة وفحص ملف التحديث...")
            self.check_online_updates(auto_install=True)
            return

        url = self.online_update_info["download_url"]
        ver = self.online_update_info.get("version", "")
        reply = QMessageBox.question(
            self, "تأكيد التحديث السحابي",
            f"هل تريد بدء تنزيل وتثبيت التحديث (الإصدار {ver}) الآن من السحابة؟\n\n"
            f"• سيتم تنزيل ملف التحديث وتطبيقه تلقائياً.\n"
            f"• كافة البيانات والتراخيص محفوظة ومستقلة 100%.\n"
            f"• سيتم إعادة تشغيل البرنامج فور اكتمال التثبيت.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_install_online.setEnabled(False)
        self.btn_check_online.setEnabled(False)
        self.lbl_net_status.setText("جاري تنزيل ملف التحديث من السحابة...")

        self.dl_worker = OnlineDownloadWorker(url)
        self.dl_worker.progress.connect(self.progress_bar.setValue)
        self.dl_worker.finished.connect(self.on_online_download_finished)
        self.dl_worker.start()

    def on_online_download_finished(self, ok: bool, msg: str):
        self.progress_bar.setVisible(False)
        self.btn_check_online.setEnabled(True)
        self.btn_install_online.setEnabled(True)
        if ok:
            QMessageBox.information(self, "تم التحديث بنجاح", msg)
            UpdateService.restart_application()
        else:
            QMessageBox.critical(self, "فشل التحديث", msg)


class AutoUpdateWorker(QThread):
    """
    خيط فحص وتنزيل وتثبيت التحديثات تلقائياً وإلزامياً في الخلفية (Zero-Touch Mandatory OTA)
    يعمل بصمت تام ويمنع تشغيل نسختين متزامنتين من عملية التحديث.
    """
    update_started = pyqtSignal(str)            # الإصدار الجديد المستهدف
    progress = pyqtSignal(int, str)             # (النسبة المئوية, الإصدار)
    finished = pyqtSignal(bool, str, str)       # (نجاح_وجاهز_لإعادة_التشغيل, الإصدار, الرسالة)

    _global_lock = __import__("threading").Lock()
    _global_busy = False
    _installed_pending_restart = False

    @staticmethod
    def _ver_tuple(ver_str: str) -> tuple:
        try:
            parts = []
            for seg in str(ver_str or "0").strip().lstrip("vV").split("."):
                digits = "".join(c for c in seg if c.isdigit())
                parts.append(int(digits) if digits else 0)
            while len(parts) < 3:
                parts.append(0)
            return tuple(parts[:4])
        except Exception:
            return (0, 0, 0)

    def run(self):
        if AutoUpdateWorker._installed_pending_restart:
            return
        with AutoUpdateWorker._global_lock:
            if AutoUpdateWorker._global_busy or AutoUpdateWorker._installed_pending_restart:
                return
            AutoUpdateWorker._global_busy = True

        installed_ok = False
        target_ver = ""
        final_msg = ""
        try:
            from core.config import AppConfig
            srv_url = (AppConfig.get_server_url() or "").rstrip("/")
            custom_check = f"{srv_url}/api/updates/check" if srv_url else None
            has_update, data, check_msg = UpdateService.check_online_update(custom_url=custom_check)
            if not has_update and custom_check:
                has_update, data, check_msg = UpdateService.check_online_update()

            if not has_update or not data:
                return

            target_ver = str(data.get("version", "")).strip()
            dl_url = str(data.get("download_url", "")).strip()
            cur_ver = UpdateService.get_current_version()
            if not dl_url or self._ver_tuple(target_ver) <= self._ver_tuple(cur_ver):
                return

            self.update_started.emit(target_ver)
            ok, msg = UpdateService.download_and_install_online_update(
                dl_url,
                progress_callback=lambda p, v=target_ver: self.progress.emit(int(p), v)
            )
            final_msg = str(msg or "")
            if ok:
                installed_ok = True
                AutoUpdateWorker._installed_pending_restart = True
                self.finished.emit(True, target_ver, final_msg)
            else:
                self.finished.emit(False, target_ver, final_msg)
        except Exception as exc:
            self.finished.emit(False, target_ver, str(exc))
        finally:
            if not installed_ok:
                with AutoUpdateWorker._global_lock:
                    AutoUpdateWorker._global_busy = False
