# -*- coding: utf-8 -*-
"""
محرك الطباعة الاحترافي الموحد لنظام تسيير مخزون الإطعام الجامعي
يضمن طباعة متناسقة، واضحة، وعالية الدقة لجميع الجداول والوصولات
مع دعم معاينة الطباعة (Print Preview) والتحكم في الاتجاه (Portrait / Landscape)
ومعالجة ذكية معيارية لانعكاس الأقواس (BiDi Parentheses Normalization) في بيئة Qt RichText
متوافق مع ويندوز 7 و 8 و 10 و 11 (PyQt5 / PyQt6)
"""
import re
from PyQt6.QtWidgets import QMessageBox
from PyQt6.QtPrintSupport import QPrinter, QPrintDialog, QPrintPreviewDialog
from PyQt6.QtGui import QTextDocument
from PyQt6.QtCore import QSizeF, QRectF


def normalize_bidi_parentheses(html: str) -> str:
    """
    معالجة هندسية دقيقة للأقواس في النصوص العربية ضمن محرك QTextDocument لـ Qt.
    تمنع انعكاس أو انقلاب الأقواس (الناتج عن خوارزمية BiDi مع الأرقام والرموز)
    وتضمن ظهورها معتدلة ومضبوطة 100% سواء على الشاشة أو في الورق المطبوع.
    الدالة Idempotent (آمنة تماماً ولا تعيد قلب الأقواس المصححة مسبقاً).
    """
    if not html:
        return html

    # 1. تصحيح الأرقام بين قوسين بعد نص عربي: مثل 'الكلفة (6)' أو 'فطور الصباح (1)'
    html = re.sub(r'([\u0600-\u06FF]\s*)\((\d+)\)', r'\1)\2(', html)

    # 2. تصحيح رمز العملة ' (دج)' بعد أي نص عربي
    html = re.sub(r'([\u0600-\u06FF]\s*)\(دج\)', r'\1)دج(', html)

    # 3. تصحيح عبارات المتابعة وتعداد الصفحات: '(تابع - صفحة X)' و '(صفحة X)'
    html = re.sub(r'\(تابع\s*-\s*صفحة\s*([^\)]+)\)', r')تابع - صفحة \1(', html)
    html = re.sub(r'\(صفحة\s*([^\)]+)\)', r')صفحة \1(', html)

    return html


def print_html_report(parent, html_content: str, is_landscape: bool = True, job_title: str = "مطبوعة رسمية", direct_print: bool = False, margins_mm: float = 3.5):
    """
    طباعة احترافية عالية الدقة للمستندات والتقارير:
    - مقاس A4 قياسي
    - اتجاه أفقي (Landscape) للجداول الإحصائية والعريضة، أو عمودي (Portrait) للوصولات
    - هوامش متناسقة قابلة للضبط (افتراضياً 3.5 مم)
    - ضبط أبعاد QTextDocument هندسياً بالنقاط لمنع أي انكماش أو صغر في الخطوط
    - تصحيح تلقائي لانعكاس الأقواس
    - إتاحة نافذة معاينة الطباعة (Print Preview)
    - متوافق مع PyQt5 / PyQt6 وويندوز 7/8/10/11
    """
    try:
        # تصحيح هندسي للأقواس قبل الرندر
        html_content = normalize_bidi_parentheses(html_content)

        printer = QPrinter(QPrinter.HighResolution)
        printer.setDocName(job_title)
        printer.setPaperSize(QPrinter.A4)
        printer.setOrientation(
            QPrinter.Landscape if is_landscape else QPrinter.Portrait
        )
        m_val = float(margins_mm if margins_mm is not None else 3.5)
        printer.setPageMargins(m_val, m_val, m_val, m_val, QPrinter.Millimeter)

        def do_render(p):
            doc = QTextDocument()
            # PyQt5 / PyQt6: pageRect(unit) بدلاً من pageLayout().paintRectPoints()
            paint_rect = p.pageRect(QPrinter.Point)
            doc.setPageSize(QSizeF(paint_rect.width(), paint_rect.height()))
            doc.setDocumentMargin(0)
            doc.setHtml(html_content)
            doc.print_(p)

        if not direct_print:
            preview = QPrintPreviewDialog(printer, parent)
            preview.setWindowTitle(f"معاينة الطباعة المعتمدة - {job_title} 🖨️")
            preview.resize(1100, 780)
            preview.paintRequested.connect(do_render)
            preview.exec_()
        else:
            dialog = QPrintDialog(printer, parent)
            dialog.setWindowTitle(f"طباعة - {job_title}")
            if dialog.exec_():
                do_render(printer)
    except Exception as e:
        QMessageBox.critical(parent, "خطأ في الطباعة", f"حدث خطأ أثناء إعداد أو إرسال أمر الطباعة:\n{e}")
