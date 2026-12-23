# -*- coding: utf-8 -*-
"""
واجهة بونات الطلب الرسمية (Bons de Commande) - مطابقة لملف Excel الأصلي 100%
- جدول مكتمل الحواف بحدود سوداء صلبة وعريضة على كامل الترويسة والخلايا
- إمكانية كتابة وتعديل اسم المورد (Le fournisseur) بحرية
- تصدير مباشر إلى ملف Excel بصيغة .xlsx بتنسيق رسمي
- إمكانية تعديل فواتير وبونات كل إقامة من طرف المديرية مع حفظ التغييرات لكل إقامة
- أزرار إضافة وحذف وتعديل المواد (Produits)
"""

import logging
import os
from datetime import datetime, date
from typing import Optional, Dict, Any, List

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTabWidget, QTableWidget, QTableWidgetItem, QComboBox,
    QLineEdit, QFrame, QMessageBox, QDialog, QHeaderView,
    QAbstractItemView, QTextBrowser, QFileDialog, QFormLayout,
    QDialogButtonBox
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QTextDocument
from core.print_helper import print_html_report

import openpyxl
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter

from database.db_manager import DatabaseManager
from core.residence_service import ResidenceService

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# الهيكل الأولي للوتات والمواد الافتراضية
# ─────────────────────────────────────────────────────────────────────────────

LOTS_METADATA = [
    {
        "sheet_name": "الخضر والفاكهة",
        "lot": "fruits et legumes",
        "fournisseur_default": "EPE/SARPA",
        "qty_columns": ["R intégré", "R Central"],
        "default_products": [
            (1, "Carottes", "kg"),
            (2, "Navets", "kg"),
            (3, "Choux-fleurs", "kg"),
            (4, "Courgettes", "kg"),
            (5, "Oignons verts", "kg"),
            (6, "Pêche", "kg"),
            (7, "Poivrons et Piments", "kg"),
            (8, "pomme de terre", "kg"),
            (9, "Pomme", "kg"),
            (10, "Poire", "kg"),
            (11, "Prunes", "kg"),
            (12, "Raisins", "kg"),
            (13, "tomates fraiches", "kg"),
            (14, "Abricot", "kg"),
            (15, "Agrumes", "kg"),
            (16, "Aubergine", "kg"),
            (17, "ARTICHAUT", "kg"),
            (18, "Dattes", "kg"),
            (19, "Bananes", "kg"),
            (20, "Betteraves sans fanes", "kg"),
            (21, "Choux vert", "kg"),
            (22, "Concombre", "kg"),
            (23, "Ail Sec", "kg"),
            (24, "Ail Vert", "kg"),
            (25, "Les Cornes", "kg"),
            (26, "El basbas", "kg"),
            (27, "Haricot vert", "kg"),
            (28, "Oranges de saison calibrée", "kg"),
            (29, "CLEMENTINE", "kg"),
            (30, "Salade verte", "kg"),
            (31, "Herbes aromatique (mineral-menthe-rand-céleri ... )", "Paquet"),
            (32, "Aubépine", "kg"),
            (33, "FRAISE", "kg"),
            (34, "Oignons sec", "kg"),
        ],
    },
    {
        "sheet_name": "اللحوم الحمراء",
        "lot": "viande rouge fraiche",
        "fournisseur_default": "EPE/ALVIAR/SPA",
        "qty_columns": ["DEMONCH", "JEUDI"],
        "default_products": [
            (1, "Viande de veau fraiche", "kg"),
            (2, "Viande d agneau fraiche", "kg"),
        ],
    },
    {
        "sheet_name": "الدجاج والبيض",
        "lot": "viandes blanches fraiches et œufs",
        "fournisseur_default": "ONAB",
        "qty_columns": ["dimench", "mercredi"],
        "default_products": [
            (1, "Poulet frais", "Kg"),
            (2, "Œufs frais", "unité"),
        ],
    },
    {
        "sheet_name": "الحليب ومشتقاته",
        "lot": "produits laitiers",
        "fournisseur_default": "GIPLAIT",
        "qty_columns": ["R intégré", "R Central"],
        "default_products": [
            (1, "Fromage 16 portion", "Boite"),
            (2, "Fromage fondu", "kg"),
            (3, "Fromage dur a râper", "kg"),
            (4, "Yaourt aromatisé", "Unité"),
            (5, "Yaourt aux fruits", "Unité"),
            (6, "Créme désert", "Unité"),
            (7, "Lben", "1 L"),
            (8, "raib", "1 L"),
            (9, "Lait pasteurisé", "1 L"),
        ],
    },
    {
        "sheet_name": "مواد غذائية",
        "lot": "alimetation general N 012/26",
        "fournisseur_default": "EPE/SPA DICOPA",
        "qty_columns": ["R intégré", "R central"],
        "default_products": [
            (1, "café moulu", "kg"),
            (2, "couscous", "kg"),
            (3, "chocolat en pouder", "kg"),
            (4, "lait en poudre", "kg"),
            (5, "thon conserves", "boite/65g"),
            (6, "abricot seche", "kg"),
            (7, "eau minérale et eau préemballée et emballée", "0,5L"),
            (8, "les epices", "kg"),
            (9, "pomme de terre frites surgeles", "kg"),
            (10, "petits pois surgeles", "kg"),
            (11, "riz", "kg"),
            (12, "confitures , gelées marmelades", "kg"),
            (13, "mais doux de conserve", "kg"),
            (14, "conserve de purée tomate", "kg"),
            (15, "sucre blanc", "kg"),
            (16, "sel de tqble", "kg"),
            (17, "sardines et types de sardines en conserve", "boite/65g"),
            (18, "haricot sec", "kg"),
            (19, "lentile", "kg"),
            (20, "pois chiche", "kg"),
            (21, "olives de table", "kg"),
            (22, "bouillons cubes", "unité"),
            (23, "pates alimentaire", "kg"),
            (24, "pruneaux seche", "kg"),
            (25, "raisin seche", "kg"),
            (26, "olives dénoyautée", "kg"),
            (27, "poudre pomme de terre", "kg"),
            (28, "huile de table", "5 L"),
            (29, "pois cassé", "kg"),
            (30, "dioul", "paquet"),
            (31, "tchicha frik", "kg"),
            (32, "jus de fruits 25cl", "25cl"),
            (33, "margarine végétal", "500g"),
            (34, "semoule", "kg"),
            (35, "farine", "kg"),
            (36, "chakhchokha", "kg"),
            (37, "vinaigre", "boite/75 cl"),
            (38, "moutarde", "boite 1 l"),
            (39, "eau de fleur", "boite 1 l"),
            (40, "el smane", "kg"),
            (41, "champignon en conserve", "kg"),
            (42, "papier aluminium", "boite"),
            (43, "papier alimentaire transparent", "boite"),
        ],
    },
]

LOTS_DATA = LOTS_METADATA


# ─────────────────────────────────────────────────────────────────────────────
# دوال قاعدة البيانات (Database Operations)
# ─────────────────────────────────────────────────────────────────────────────

def ensure_bon_tables(db: DatabaseManager):
    """إنشاء وترقية جداول البونات مع عمود اسم المورد والمواد الديناميكية"""
    with db.get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS bon_commande (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                residence_id INTEGER NOT NULL,
                lot_index INTEGER NOT NULL,
                bon_number TEXT DEFAULT '',
                period_label TEXT DEFAULT '',
                period_start TEXT DEFAULT '',
                period_end TEXT DEFAULT '',
                supplier_name TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now','localtime')),
                updated_at TEXT DEFAULT (datetime('now','localtime')),
                UNIQUE(residence_id, lot_index)
            );

            CREATE TABLE IF NOT EXISTS bon_commande_qty (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bon_id INTEGER NOT NULL REFERENCES bon_commande(id) ON DELETE CASCADE,
                product_num INTEGER NOT NULL,
                col_index INTEGER NOT NULL,
                quantity REAL DEFAULT 0,
                UNIQUE(bon_id, product_num, col_index)
            );

            CREATE TABLE IF NOT EXISTS bon_lot_products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lot_index INTEGER NOT NULL,
                product_num INTEGER NOT NULL,
                product_name TEXT NOT NULL,
                product_unit TEXT NOT NULL,
                sort_order INTEGER DEFAULT 0,
                UNIQUE(lot_index, product_num)
            );
        """)
        # ترقية عمود supplier_name إذا لم يكن موجوداً
        try:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(bon_commande)").fetchall()]
            if "supplier_name" not in cols:
                conn.execute("ALTER TABLE bon_commande ADD COLUMN supplier_name TEXT DEFAULT ''")
        except Exception as e:
            logger.warning(f"Notice: checking supplier_name col: {e}")

        # بذر المواد الافتراضية إذا كان الجدول فارغاً
        cnt = conn.execute("SELECT COUNT(*) as c FROM bon_lot_products").fetchone()["c"]
        if cnt == 0:
            for lot_idx, lot_info in enumerate(LOTS_METADATA):
                for p_num, p_name, p_unit in lot_info["default_products"]:
                    conn.execute("""
                        INSERT OR IGNORE INTO bon_lot_products
                        (lot_index, product_num, product_name, product_unit, sort_order)
                        VALUES (?, ?, ?, ?, ?)
                    """, (lot_idx, p_num, p_name, p_unit, p_num))


def get_lot_products(db: DatabaseManager, lot_index: int) -> List[Dict]:
    """استرجاع المواد الديناميكية للحصة"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        rows = conn.execute(
            "SELECT id, product_num, product_name, product_unit FROM bon_lot_products WHERE lot_index=? ORDER BY product_num ASC",
            (lot_index,)
        ).fetchall()
        return [dict(r) for r in rows]


def add_lot_product(db: DatabaseManager, lot_index: int, product_name: str, product_unit: str) -> Dict:
    """إضافة مادة جديدة وترقيمها تلقائياً"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(product_num), 0) + 1 AS next_num FROM bon_lot_products WHERE lot_index=?",
            (lot_index,)
        ).fetchone()
        next_num = row["next_num"]
        conn.execute("""
            INSERT INTO bon_lot_products (lot_index, product_num, product_name, product_unit, sort_order)
            VALUES (?, ?, ?, ?, ?)
        """, (lot_index, next_num, product_name, product_unit, next_num))
        new_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        return {"id": new_id, "product_num": next_num, "product_name": product_name, "product_unit": product_unit}


def delete_lot_product(db: DatabaseManager, lot_index: int, product_num: int):
    """حذف مادة وإعادة ترقيم المواد المتبقية متسلسلة 1..N"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM bon_lot_products WHERE lot_index=? AND product_num=?", (lot_index, product_num))
        conn.execute("""
            DELETE FROM bon_commande_qty
            WHERE product_num=? AND bon_id IN (SELECT id FROM bon_commande WHERE lot_index=?)
        """, (product_num, lot_index))
        rem_products = conn.execute(
            "SELECT id FROM bon_lot_products WHERE lot_index=? ORDER BY product_num ASC",
            (lot_index,)
        ).fetchall()
        for idx, p in enumerate(rem_products, start=1):
            conn.execute("UPDATE bon_lot_products SET product_num=? WHERE id=?", (idx, p["id"]))


def update_lot_product(db: DatabaseManager, lot_index: int, product_num: int, name: str, unit: str):
    """تعديل اسم أو وحدة مادة"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        conn.execute("""
            UPDATE bon_lot_products
            SET product_name=?, product_unit=?
            WHERE lot_index=? AND product_num=?
        """, (name, unit, lot_index, product_num))


def load_bon(db: DatabaseManager, residence_id: int, lot_index: int) -> Optional[Dict]:
    """تحميل بيانات البون بما فيها اسم المورد المخصص"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM bon_commande WHERE residence_id=? AND lot_index=?",
            (residence_id, lot_index)
        ).fetchone()
        if not row:
            return None
        bon = dict(row)
        qtys = conn.execute(
            "SELECT product_num, col_index, quantity FROM bon_commande_qty WHERE bon_id=?",
            (bon["id"],)
        ).fetchall()
        bon["quantities"] = {(q["product_num"], q["col_index"]): q["quantity"] for q in qtys}
        return bon


def save_bon(db: DatabaseManager, residence_id: int, lot_index: int,
             bon_number: str, period_label: str, period_start: str, period_end: str,
             quantities: Dict, supplier_name: str = "") -> int:
    """حفظ بيانات البون والكميات واسم المورد"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("""
            INSERT INTO bon_commande (residence_id, lot_index, bon_number, period_label, period_start, period_end, supplier_name, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(residence_id, lot_index) DO UPDATE SET
                bon_number=excluded.bon_number,
                period_label=excluded.period_label,
                period_start=excluded.period_start,
                period_end=excluded.period_end,
                supplier_name=excluded.supplier_name,
                updated_at=excluded.updated_at
        """, (residence_id, lot_index, bon_number, period_label, period_start, period_end, supplier_name, now))
        bon_row = conn.execute(
            "SELECT id FROM bon_commande WHERE residence_id=? AND lot_index=?",
            (residence_id, lot_index)
        ).fetchone()
        bon_id = bon_row["id"]
        conn.execute("DELETE FROM bon_commande_qty WHERE bon_id=?", (bon_id,))
        for (prod_num, col_idx), qty in quantities.items():
            if qty is not None and float(qty) != 0:
                conn.execute(
                    "INSERT INTO bon_commande_qty (bon_id, product_num, col_index, quantity) VALUES (?,?,?,?)",
                    (bon_id, prod_num, col_idx, float(qty))
                )
        return bon_id


def load_all_bons_for_lot(db: DatabaseManager, lot_index: int) -> List[Dict]:
    """تحميل بيانات كل الإقامات للحصة المحددة"""
    ensure_bon_tables(db)
    with db.get_connection() as conn:
        rows = conn.execute("SELECT * FROM bon_commande WHERE lot_index=?", (lot_index,)).fetchall()
        result = []
        for row in rows:
            bon = dict(row)
            qtys = conn.execute(
                "SELECT product_num, col_index, quantity FROM bon_commande_qty WHERE bon_id=?",
                (bon["id"],)
            ).fetchall()
            bon["quantities"] = {(q["product_num"], q["col_index"]): q["quantity"] for q in qtys}
            result.append(bon)
        return result


def aggregate_quantities(bons: List[Dict], products: List[Dict], qty_cols: List[str]) -> Dict:
    """جمع كميات كل الإقامات"""
    agg = {}
    for bon in bons:
        b_qtys = bon.get("quantities", {})
        for prod in products:
            p_num = prod["product_num"]
            for col_idx in range(len(qty_cols)):
                key = (p_num, col_idx)
                qty = b_qtys.get(key, 0) or 0
                agg[key] = agg.get(key, 0) + float(qty)
    return agg


# ─────────────────────────────────────────────────────────────────────────────
# مولد وثيقة HTML - مغلقة الحواف بالكامل 100% ومطابقة لـ EXCEL
# ─────────────────────────────────────────────────────────────────────────────

def generate_bon_html(lot_data: Dict, residence_name_fr: str, bon_number: str,
                      period_label: str, supplier_name: str, quantities: Dict,
                      products: List[Dict], is_aggregate: bool = False,
                      aggregate_residences: List[str] = None) -> str:
    """
    توليد وثيقة بون الطلب بوحدات طباعة رسمية (pt) متوافقة 100% مع QTextDocument وQPrinter:
    - حجم خط واضح وقابل للقراءة (9pt إلى 12pt) بدلاً من وحدات px التي تنكمش عند الطباعة عالية الدقة
    - نسب أعمدة متوازنة تتكيف تلقائياً مع عدد المواد (صفحة واحدة لغاية 35 مادة وتعدد صفحات نظيف لما فوق ذلك)
    - حدود سوداء صلبة ومغلقة على جميع الخلايا والترويسة
    """
    n_rows = len(products)
    if n_rows <= 18:
        tbl_font_pt, hdr_font_pt, cell_pad, logo_sz = 10.5, 10.5, "4.5pt 6pt", 50
        gov_title_pt, gov_sub_pt, bon_title_pt = 11.5, 9.5, 12.5
        sig_margin_top, sig_gap_h = "18pt", "36pt"
    elif n_rows <= 36:
        # 34 مادة (الخضر والفواكه): خط واضح ومقروء يتسع بالكامل مع الإمضاء في صفحة A4 واحدة نظيفة
        tbl_font_pt, hdr_font_pt, cell_pad, logo_sz = 9.0, 9.0, "1.8pt 4pt", 38
        gov_title_pt, gov_sub_pt, bon_title_pt = 10.5, 8.5, 11.0
        sig_margin_top, sig_gap_h = "6pt", "8pt"
    else:
        # أكثر من 36 مادة (مثل مواد غذائية 43 مادة): خط كبير واضح مع تكرار ترويسة الجدول في الصفحة التالية
        tbl_font_pt, hdr_font_pt, cell_pad, logo_sz = 9.5, 9.5, "2.8pt 5pt", 42
        gov_title_pt, gov_sub_pt, bon_title_pt = 11.0, 9.0, 11.5
        sig_margin_top, sig_gap_h = "14pt", "30pt"

    try:
        from reports.report_generator import ReportGenerator
        logo_img_html = ReportGenerator().get_logo_img_html(logo_sz)
    except Exception:
        logo_img_html = ""

    lot = lot_data["lot"]
    supplier = supplier_name if supplier_name else lot_data.get("fournisseur_default", "")
    qty_cols = lot_data["qty_columns"]

    res_clean = residence_name_fr.upper()
    if not res_clean.startswith("RESIDENCE"):
        res_clean = f"RESIDENCE UNIVERSITAIRE DE : {res_clean}"

    bon_num_clean = bon_number if bon_number else "023/2026"
    period_clean = period_label if period_label else "de 25/31/10/ 2026"

    # توزيع عروض الأعمدة بنسبة مئوية واضحة ومضبوطة على عرض صفحة A4
    num_w = "6%"
    unit_w = "12%" if n_rows > 36 else "10%"
    n_qty_total = len(qty_cols) + (1 if is_aggregate else 0)
    if n_qty_total <= 2:
        prod_w = "56%" if n_rows <= 36 else "54%"
        qty_w = f"{int((100 - 6 - int(unit_w.rstrip('%')) - int(prod_w.rstrip('%'))) / max(1, n_qty_total))}%"
    elif n_qty_total == 3:
        prod_w = "45%"
        qty_w = "13%"
    else:
        prod_w = "40%"
        qty_w = f"{max(8, int(42 / n_qty_total))}%"

    # ترويسة الأعمدة الفرعية (السطر الثاني للترويسة) مع حدود صلبة كاملة
    col_headers = "".join(
        f'<th width="{qty_w}" style="border: 1px solid #000000; padding: 3.5pt 4pt; font-size: {hdr_font_pt}pt; font-weight: bold; background-color: #f8fafc; color: #000000; text-align: center;">{c}</th>'
        for c in qty_cols
    )
    if is_aggregate:
        col_headers += f'<th width="{qty_w}" style="border: 1px solid #000000; padding: 3.5pt 4pt; font-size: {hdr_font_pt}pt; font-weight: bold; background-color: #f1f5f9; color: #000000; text-align: center;">TOTAL</th>'

    # صفوف المواد
    rows_html = ""
    for prod in products:
        p_num = prod["product_num"]
        p_name = prod["product_name"]
        p_unit = prod["product_unit"]

        qty_cells = ""
        total_row = 0.0
        for col_idx in range(len(qty_cols)):
            q_val = quantities.get((p_num, col_idx), 0) or 0
            total_row += float(q_val)
            display_q = str(int(q_val)) if q_val == int(q_val) else f"{q_val:.2f}"
            qty_cells += f'<td style="border: 1px solid #000000; padding: {cell_pad}; text-align: center; font-size: {tbl_font_pt}pt; font-weight: bold; color: #000000; background-color: #ffffff;">{display_q}</td>'

        if is_aggregate:
            display_tot = str(int(total_row)) if total_row == int(total_row) else f"{total_row:.2f}"
            qty_cells += f'<td style="border: 1px solid #000000; padding: {cell_pad}; text-align: center; font-size: {tbl_font_pt}pt; font-weight: bold; color: #000000; background-color: #ffffff;">{display_tot}</td>'

        rows_html += f"""
        <tr style="background-color: #ffffff;">
          <td style="border: 1px solid #000000; padding: {cell_pad}; text-align: center; font-weight: bold; font-size: {tbl_font_pt}pt; color: #000000;">{p_num}</td>
          <td style="border: 1px solid #000000; padding: {cell_pad}; text-align: left; font-weight: bold; font-size: {tbl_font_pt}pt; color: #000000;">{p_name}</td>
          <td style="border: 1px solid #000000; padding: {cell_pad}; text-align: center; font-weight: bold; font-size: {tbl_font_pt}pt; color: #000000;">{p_unit}</td>
          {qty_cells}
        </tr>
        """

    colspan_qty = len(qty_cols) + (1 if is_aggregate else 0)

    if is_aggregate and aggregate_residences:
        res_list_str = " | ".join(aggregate_residences)
        notes_block = f"""
        <div style="margin-top: 8pt; font-size: 8.5pt; color: #1e293b; text-align: right; direction: rtl;">
          <b>الإقامات المشمولة في المجموع:</b> {res_list_str}
        </div>
        """
    else:
        notes_block = ""

    html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8"/>
  <style>
    @page {{
      size: A4 portrait;
      margin: 8mm;
    }}
    body {{
      background-color: #ffffff !important;
      color: #000000 !important;
      font-family: Arial, "Segoe UI", Tahoma, sans-serif;
      margin: 0;
      padding: 4pt;
      direction: ltr;
    }}
    .excel-paper {{
      background: #ffffff;
      color: #000000;
      width: 100%;
    }}
    .gov-title {{
      text-align: center;
      font-weight: bold;
      font-size: {gov_title_pt}pt;
      margin: 0 0 1pt 0;
    }}
    .gov-sub {{
      text-align: center;
      font-size: {gov_sub_pt}pt;
      font-weight: bold;
      margin: 1pt 0;
      text-decoration: underline;
    }}
    .gov-org {{
      text-align: center;
      font-size: {gov_sub_pt}pt;
      font-weight: bold;
      margin: 1pt 0;
    }}
    .gov-dir {{
      text-align: center;
      font-size: {gov_sub_pt}pt;
      font-weight: bold;
      margin: 1pt 0;
    }}
    .res-title {{
      text-align: left;
      font-size: 9.5pt;
      font-weight: bold;
      margin: 5pt 0 3pt 0;
    }}
    .bon-title {{
      text-align: center;
      font-size: {bon_title_pt}pt;
      font-weight: bold;
      margin: 4pt 0 6pt 0;
      text-decoration: underline;
    }}
    .footer-section {{
      margin-top: {sig_margin_top};
      width: 100%;
    }}
  </style>
</head>
<body>
  <div class="excel-paper">
    <div style="text-align:center; margin-bottom:2pt;">{logo_img_html}</div>
    <div class="gov-title">République Algérienne Démocratique et Populaire</div>
    <div class="gov-sub">MINISTERE DE L'ENSEIGNEMENT SUPERIEUR ET DE LA RECHERCHE SCIENTIFIQUE</div>
    <div class="gov-org">OFFICE NATIONAL DES ŒUVRES UNIVERSITAIRES</div>
    <div class="gov-dir">DIRECTION DES ŒUVRES UNIVERSITAIRES DE OUARGLA POLE</div>
    <div class="res-title">{res_clean}</div>

    <!-- سطر الحصة واسم المورد -->
    <table width="100%" border="0" cellpadding="2" cellspacing="0" style="width: 100%; margin: 3pt 0 4pt 0; border-collapse: collapse;">
      <tr>
        <td width="45%" style="border: none; text-align: left; font-size: 9.5pt; font-weight: bold; color: #000000;">
          LOT : <span style="font-weight: bold;">{lot}</span>
        </td>
        <td width="55%" style="border: none; text-align: right; font-size: 9.5pt; font-weight: bold; color: #000000;">
          Le fournisseur : <span style="font-weight: bold; color: #000000;">{supplier}</span>
        </td>
      </tr>
    </table>

    <div class="bon-title">BON DE COMMANDE N° {bon_num_clean}</div>

    <!-- جدول رسمي واضح ومضبوط الأبعاد للطباعة على ورق A4 -->
    <table border="1" bordercolor="#000000" cellspacing="0" cellpadding="3" width="100%"
           style="border-collapse: collapse; border: 1.2pt solid #000000; width: 100%; background-color: #ffffff; color: #000000;">
      <thead>
        <tr style="background-color: #f8fafc;">
          <th rowspan="2" width="{num_w}" style="border: 1px solid #000000; text-align: center; font-size: {hdr_font_pt}pt; font-weight: bold; padding: 4pt 3pt; color: #000000; background-color: #f8fafc;">N°</th>
          <th rowspan="2" width="{prod_w}" style="border: 1px solid #000000; text-align: center; font-size: {hdr_font_pt}pt; font-weight: bold; padding: 4pt 5pt; color: #000000; background-color: #f8fafc;">Produits</th>
          <th rowspan="2" width="{unit_w}" style="border: 1px solid #000000; text-align: center; font-size: {hdr_font_pt}pt; font-weight: bold; padding: 4pt 3pt; color: #000000; background-color: #f8fafc;">unité</th>
          <th colspan="{colspan_qty}" style="border: 1px solid #000000; text-align: center; font-size: {hdr_font_pt}pt; font-weight: bold; padding: 3.5pt 4pt; color: #000000; background-color: #f8fafc;">
            Quantités {period_clean}
          </th>
        </tr>
        <tr style="background-color: #f8fafc;">
          {col_headers}
        </tr>
      </thead>
      <tbody>
        {rows_html}
      </tbody>
    </table>

    {notes_block}

    <div style="font-size: 5pt; line-height: 5pt;">&nbsp;</div>
    <div class="footer-section">
      <table width="100%" border="0" cellpadding="0" cellspacing="0" style="width: 100%; border-collapse: collapse;">
        <tr>
          <td style="border: none; text-align: center; width: 45%; padding-top: 4pt; font-size: 9.5pt; color: #000000;">
            <b><i>OUARGLA LE :</i></b>
          </td>
          <td style="border: none; text-align: center; width: 55%; padding-top: 4pt; font-size: 9.5pt; color: #000000;">
            <b>LE DIRECTEUR DE RESIDENCE</b>
          </td>
        </tr>
      </table>
    </div>
  </div>
</body>
</html>
"""
    return html


# ─────────────────────────────────────────────────────────────────────────────
# مصدّر ملفات Excel (.xlsx) مطابق للأصل
# ─────────────────────────────────────────────────────────────────────────────

def export_bon_to_excel(filepath: str, lot_data: Dict, residence_name_fr: str,
                        bon_number: str, period_label: str, supplier_name: str,
                        quantities: Dict, products: List[Dict],
                        is_aggregate: bool = False, aggregate_residences: List[str] = None):
    """
    تصدير بون الطلب إلى ملف Excel حقيقي منسق بالكامل (.xlsx):
    - ترويسة وزارية رسمية
    - خلايا مدمجة وتنسيقات خطوط وألوان مطابقة للملف المرفق
    - حدود واضحة وأعمدة كميات
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = lot_data["sheet_name"][:30]

    # أنماط الحدود والخطوط
    thick_border = Border(
        left=Side(style='medium', color='000000'),
        right=Side(style='medium', color='000000'),
        top=Side(style='medium', color='000000'),
        bottom=Side(style='medium', color='000000')
    )
    thin_border = Border(
        left=Side(style='thin', color='000000'),
        right=Side(style='thin', color='000000'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='thin', color='000000')
    )

    qty_cols = lot_data["qty_columns"]
    last_col_idx = 3 + len(qty_cols) + (1 if is_aggregate else 0)
    last_col_letter = get_column_letter(last_col_idx)

    # 1. الترويسة الحكومية
    ws['A1'] = "République Algérienne Démocratique et Populaire"
    ws.merge_cells(f'A1:{last_col_letter}1')
    ws['A1'].font = Font(name='Arial', size=11, bold=True)
    ws['A1'].alignment = Alignment(horizontal='center', vertical='center')

    ws['A2'] = "MINISTERE DE L'ENSEIGNEMENT SUPERIEUR ET DE LA RECHERCHE SCIENTIFIQUE"
    ws.merge_cells(f'A2:{last_col_letter}2')
    ws['A2'].font = Font(name='Arial', size=9, underline='single')
    ws['A2'].alignment = Alignment(horizontal='center', vertical='center')

    ws['A3'] = "OFFICE NATIONAL DES ŒUVRES UNIVERSITAIRES"
    ws.merge_cells(f'A3:{last_col_letter}3')
    ws['A3'].font = Font(name='Arial', size=9, bold=True)
    ws['A3'].alignment = Alignment(horizontal='center', vertical='center')

    ws['A4'] = "DIRECTION DES ŒUVRES UNIVERSITAIRES DE OUARGLA"
    ws.merge_cells(f'A4:{last_col_letter}4')
    ws['A4'].font = Font(name='Arial', size=9)
    ws['A4'].alignment = Alignment(horizontal='center', vertical='center')

    res_clean = residence_name_fr.upper()
    if not res_clean.startswith("RESIDENCE"):
        res_clean = f"RESIDENCE UNIVERSITAIRE DE : {res_clean}"
    ws['A5'] = res_clean
    ws.merge_cells(f'A5:{last_col_letter}5')
    ws['A5'].font = Font(name='Arial', size=10, bold=True)
    ws['A5'].alignment = Alignment(horizontal='left', vertical='center')

    # سطر الحصة والمورد
    supplier = supplier_name if supplier_name else lot_data.get("fournisseur_default", "")
    ws['A7'] = f"LOT : {lot_data['lot']}"
    ws['A7'].font = Font(name='Arial', size=10, bold=True)

    supplier_col_letter = get_column_letter(max(4, last_col_idx - 1))
    ws[f'{supplier_col_letter}7'] = f"Le fournisseur: {supplier}"
    ws[f'{supplier_col_letter}7'].font = Font(name='Arial', size=10, bold=True)
    ws[f'{supplier_col_letter}7'].alignment = Alignment(horizontal='right')

    bon_num_clean = bon_number if bon_number else "023/2026"
    ws['A9'] = f"BON DE COMMANDE DE N° {bon_num_clean}"
    ws.merge_cells(f'A9:{last_col_letter}9')
    ws['A9'].font = Font(name='Arial', size=13, bold=True)
    ws['A9'].alignment = Alignment(horizontal='center', vertical='center')

    # 2. ترويسة الجدول
    period_clean = period_label if period_label else "de 25/31/10/ 2026"
    ws.merge_cells('A11:A12')
    ws['A11'] = 'N°'
    ws.merge_cells('B11:B12')
    ws['B11'] = 'Produits'
    ws.merge_cells('C11:C12')
    ws['C11'] = 'unité'

    # دمج خانة الكميات
    qty_start_letter = get_column_letter(4)
    ws.merge_cells(f'{qty_start_letter}11:{last_col_letter}11')
    ws[f'{qty_start_letter}11'] = f"Quantités {period_clean}"

    # الأعمدة الفرعية في السطر 12
    for c_idx, col_name in enumerate(qty_cols):
        c_letter = get_column_letter(4 + c_idx)
        ws[f'{c_letter}12'] = col_name

    if is_aggregate:
        ws[f'{last_col_letter}12'] = "TOTAL"

    # تطبيق حدود وخطوط الترويسة
    for r in range(11, 13):
        for c in range(1, last_col_idx + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(name='Arial', size=10, bold=True)
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = thick_border

    # 3. ملء بيانات المواد
    start_row = 13
    for p_idx, prod in enumerate(products):
        curr_row = start_row + p_idx
        p_num = prod["product_num"]
        p_name = prod["product_name"]
        p_unit = prod["product_unit"]

        c_num = ws.cell(row=curr_row, column=1, value=p_num)
        c_num.alignment = Alignment(horizontal='center', vertical='center')
        c_num.border = thin_border
        c_num.font = Font(name='Arial', size=10, bold=True)

        c_name = ws.cell(row=curr_row, column=2, value=p_name)
        c_name.alignment = Alignment(horizontal='left', vertical='center')
        c_name.border = thin_border
        c_name.font = Font(name='Arial', size=10)

        c_unit = ws.cell(row=curr_row, column=3, value=p_unit)
        c_unit.alignment = Alignment(horizontal='center', vertical='center')
        c_unit.border = thin_border
        c_unit.font = Font(name='Arial', size=10)

        row_total = 0.0
        for col_i in range(len(qty_cols)):
            q_val = quantities.get((p_num, col_i), 0) or 0
            row_total += float(q_val)
            c_qty = ws.cell(row=curr_row, column=4 + col_i, value=q_val)
            c_qty.alignment = Alignment(horizontal='center', vertical='center')
            c_qty.border = thin_border
            c_qty.font = Font(name='Arial', size=10, bold=True)

        if is_aggregate:
            c_tot = ws.cell(row=curr_row, column=last_col_idx, value=row_total)
            c_tot.alignment = Alignment(horizontal='center', vertical='center')
            c_tot.border = thin_border
            c_tot.font = Font(name='Arial', size=10, bold=True)

    # 4. التذييل والتوقيع
    foot_row = start_row + len(products) + 2
    ws.cell(row=foot_row, column=2, value="OUARGLA LE :").font = Font(name='Arial', size=10, italic=True, bold=True)
    dir_cell = ws.cell(row=foot_row + 1, column=max(4, last_col_idx - 1), value="LE DIRECTEUR DE RESIDENCE")
    dir_cell.font = Font(name='Arial', size=10, bold=True)
    dir_cell.alignment = Alignment(horizontal='center')

    # ضبط عرض الأعمدة بدقة
    ws.column_dimensions['A'].width = 7
    ws.column_dimensions['B'].width = 38
    ws.column_dimensions['C'].width = 12
    for c_i in range(4, last_col_idx + 1):
        ws.column_dimensions[get_column_letter(c_i)].width = 16

    wb.save(filepath)


# ─────────────────────────────────────────────────────────────────────────────
# حوار إضافة مادة جديدة (Add Product Dialog)
# ─────────────────────────────────────────────────────────────────────────────

class AddProductDialog(QDialog):
    """نافذة لإضافة مادة جديدة إلى الحصة الحالية"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("➕ إضافة مادة جديدة — Ajouter un Produit")
        self.resize(380, 160)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.txt_name = QLineEdit()
        self.txt_name.setPlaceholderText("مثال: Tomates fraîches, Pomme de terre...")
        form.addRow("اسم المادة (Produit):", self.txt_name)

        self.cmb_unit = QComboBox()
        self.cmb_unit.setEditable(True)
        self.cmb_unit.addItems([
            "kg", "Kg", "Boite", "Unité", "unité", "Paquet", "1 L", "5 L",
            "25cl", "500g", "boite/65g", "boite/75 cl", "boite 1 l"
        ])
        form.addRow("الوحدة (Unité):", self.cmb_unit)

        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("إضافة ✔")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("إلغاء ✖")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _validate_and_accept(self):
        name = self.txt_name.text().strip()
        unit = self.cmb_unit.currentText().strip()
        if not name:
            QMessageBox.warning(self, "تنبيه", "يرجى كتابة اسم المادة.")
            return
        if not unit:
            QMessageBox.warning(self, "تنبيه", "يرجى تحديد أو كتابة الوحدة.")
            return
        self.accept()

    def get_data(self):
        return self.txt_name.text().strip(), self.cmb_unit.currentText().strip()


# ─────────────────────────────────────────────────────────────────────────────
# تبويب اللوت القابل للتعديل للإقامة (LotTabWidget)
# ─────────────────────────────────────────────────────────────────────────────

class LotTabWidget(QWidget):
    """تبويب لوت واحد — يعرض جدول الكميات القابل للتعديل بمظهر ورقة Excel"""

    data_changed = pyqtSignal()

    def __init__(self, lot_index: int, db: DatabaseManager, residence_id: int,
                 is_admin: bool = False, parent=None):
        super().__init__(parent)
        self.lot_index = lot_index
        self.db = db
        self.residence_id = residence_id
        self.is_admin = is_admin
        self.lot_data = LOTS_METADATA[lot_index]
        self._loading = False
        self.products: List[Dict] = []
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        # ─── شريط المعلومات والأدوات العلوية مع خانة اسم المورد القابلة للكتابة ───
        top_bar = QHBoxLayout()

        lbl_info = QLabel(f"🏷️ <b>LOT :</b> {self.lot_data['lot']}")
        lbl_info.setStyleSheet("font-size:13px; color:#1E293B;")
        lbl_info.setTextFormat(Qt.TextFormat.RichText)
        top_bar.addWidget(lbl_info)

        top_bar.addSpacing(15)

        # حقل اسم المورد القابل للتعديل (طلب المستخدم الخاص)
        top_bar.addWidget(QLabel("<b>المورد )Fournisseur(:</b>"))
        self.txt_supplier = QLineEdit()
        self.txt_supplier.setText(self.lot_data.get("fournisseur_default", ""))
        self.txt_supplier.setPlaceholderText("اكتب اسم المورد...")
        self.txt_supplier.setMinimumWidth(150)
        top_bar.addWidget(self.txt_supplier)

        top_bar.addSpacing(10)

        # حقل رقم البون
        top_bar.addWidget(QLabel("<b>رقم البون:</b>"))
        self.txt_bon_num = QLineEdit()
        self.txt_bon_num.setPlaceholderText("023/2026")
        self.txt_bon_num.setMaximumWidth(100)
        self.txt_bon_num.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        top_bar.addWidget(self.txt_bon_num)

        top_bar.addSpacing(10)

        # حقل الفترة
        top_bar.addWidget(QLabel("<b>الفترة )Période(:</b>"))
        self.txt_period = QLineEdit()
        self.txt_period.setPlaceholderText("de 25/31/10/ 2026")
        self.txt_period.setMaximumWidth(150)
        self.txt_period.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        top_bar.addWidget(self.txt_period)

        top_bar.addStretch()
        layout.addLayout(top_bar)

        # ─── شريط أزرار إدارة المواد والتصدير ───
        action_bar = QHBoxLayout()

        self.btn_add_product = QPushButton("➕ إضافة مادة (Ajouter Produit)")
        self.btn_add_product.setStyleSheet("""
            QPushButton {
                background-color: #10B981;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
                border: 1px solid #059669;
            }
            QPushButton:hover { background-color: #059669; }
        """)
        self.btn_add_product.clicked.connect(self._add_product)
        action_bar.addWidget(self.btn_add_product)

        self.btn_delete_product = QPushButton("🗑️ حذف المادة المحددة (Supprimer)")
        self.btn_delete_product.setStyleSheet("""
            QPushButton {
                background-color: #EF4444;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
                border: 1px solid #DC2626;
            }
            QPushButton:hover { background-color: #DC2626; }
        """)
        self.btn_delete_product.clicked.connect(self._delete_product)
        action_bar.addWidget(self.btn_delete_product)

        action_bar.addStretch()

        self.btn_save = QPushButton("💾 حفظ المعطيات (Enregistrer)")
        self.btn_save.setStyleSheet("""
            QPushButton {
                background-color: #0D9488;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 15px;
                border-radius: 5px;
                border: 1px solid #0F766E;
            }
            QPushButton:hover { background-color: #0F766E; }
        """)
        self.btn_save.clicked.connect(self.save_data)
        action_bar.addWidget(self.btn_save)

        self.btn_export_excel = QPushButton("📊 تصدير Excel (Exporter .xlsx)")
        self.btn_export_excel.setStyleSheet("""
            QPushButton {
                background-color: #16A34A;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 15px;
                border-radius: 5px;
                border: 1px solid #15803D;
            }
            QPushButton:hover { background-color: #15803D; }
        """)
        self.btn_export_excel.clicked.connect(self.export_excel)
        action_bar.addWidget(self.btn_export_excel)

        self.btn_preview = QPushButton("👁️ معاينة البون (Aperçu)")
        self.btn_preview.setStyleSheet("""
            QPushButton {
                background-color: #7C3AED;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 15px;
                border-radius: 5px;
                border: 1px solid #6D28D9;
            }
            QPushButton:hover { background-color: #6D28D9; }
        """)
        self.btn_preview.clicked.connect(self.preview_bon)
        action_bar.addWidget(self.btn_preview)

        self.btn_print = QPushButton("🖨️ طباعة البون (Imprimer)")
        self.btn_print.setStyleSheet("""
            QPushButton {
                background-color: #1D4ED8;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 15px;
                border-radius: 5px;
                border: 1px solid #1E40AF;
            }
            QPushButton:hover { background-color: #1E40AF; }
        """)
        self.btn_print.clicked.connect(self.print_bon)
        action_bar.addWidget(self.btn_print)

        layout.addLayout(action_bar)

        # ─── جدول المواد بمظهر شبكة EXCEL ───
        self.table = QTableWidget()
        self.table.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(True)

        self.table.setStyleSheet("""
            QTableWidget {
                background-color: #FFFFFF;
                color: #000000;
                gridline-color: #94A3B8;
                font-size: 13px;
                border: 2px solid #000000;
                selection-background-color: #BAE6FD;
                selection-color: #000000;
            }
            QHeaderView::section {
                background-color: #F1F5F9;
                color: #000000;
                font-weight: bold;
                font-size: 12px;
                border: 1px solid #000000;
                padding: 5px;
            }
            QTableWidget::item:alternate {
                background-color: #F8FAFC;
            }
        """)

        layout.addWidget(self.table)
        self.table.cellChanged.connect(self._on_cell_changed)

    def _setup_table_headers(self):
        qty_cols = self.lot_data["qty_columns"]
        headers = ["N°", "Produits", "Unité"] + qty_cols
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for i in range(len(qty_cols)):
            self.table.horizontalHeader().setSectionResizeMode(3 + i, QHeaderView.ResizeMode.ResizeToContents)

    def _load_data(self):
        self._loading = True
        try:
            self.products = get_lot_products(self.db, self.lot_index)
            self._setup_table_headers()
            self.table.setRowCount(len(self.products))

            bon = load_bon(self.db, self.residence_id, self.lot_index)
            saved_qtys = bon.get("quantities", {}) if bon else {}

            if bon:
                self.txt_bon_num.setText(bon.get("bon_number", ""))
                self.txt_period.setText(bon.get("period_label", ""))
                saved_sup = bon.get("supplier_name", "").strip()
                if saved_sup:
                    self.txt_supplier.setText(saved_sup)

            qty_cols = self.lot_data["qty_columns"]

            for row_idx, prod in enumerate(self.products):
                p_num = prod["product_num"]
                p_name = prod["product_name"]
                p_unit = prod["product_unit"]

                item_num = QTableWidgetItem(str(p_num))
                item_num.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                item_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row_idx, 0, item_num)

                item_name = QTableWidgetItem(p_name)
                item_name.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row_idx, 1, item_name)

                item_unit = QTableWidgetItem(p_unit)
                item_unit.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row_idx, 2, item_unit)

                for col_idx in range(len(qty_cols)):
                    q_val = saved_qtys.get((p_num, col_idx), 0) or 0
                    txt_q = str(int(q_val)) if q_val == int(q_val) else f"{q_val:.2f}"
                    item_q = QTableWidgetItem(txt_q)
                    item_q.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    item_q.setData(Qt.ItemDataRole.UserRole, (p_num, col_idx))
                    self.table.setItem(row_idx, 3 + col_idx, item_q)

        except Exception as e:
            logger.error(f"Error loading bon data: {e}")
        finally:
            self._loading = False

    def _on_cell_changed(self, row, col):
        if self._loading:
            return
        if col in (1, 2) and row < len(self.products):
            prod = self.products[row]
            item_name = self.table.item(row, 1)
            item_unit = self.table.item(row, 2)
            if item_name and item_unit:
                new_name = item_name.text().strip()
                new_unit = item_unit.text().strip()
                if new_name and new_unit:
                    update_lot_product(self.db, self.lot_index, prod["product_num"], new_name, new_unit)
                    prod["product_name"] = new_name
                    prod["product_unit"] = new_unit
        self.data_changed.emit()

    def _add_product(self):
        dlg = AddProductDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name, unit = dlg.get_data()
            try:
                add_lot_product(self.db, self.lot_index, name, unit)
                self._load_data()
                last_row = self.table.rowCount() - 1
                if last_row >= 0:
                    self.table.selectRow(last_row)
                    self.table.scrollToItem(self.table.item(last_row, 1))
                QMessageBox.information(self, "✅ تم", f"تمت إضافة مادة: {name}")
            except Exception as e:
                QMessageBox.critical(self, "خطأ", f"تعذر إضافة المادة:\n{e}")

    def _delete_product(self):
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            QMessageBox.warning(self, "تنبيه", "يرجى تحديد سطر المادة التي تريد حذفها أولاً.")
            return

        row = selected_rows[0].row()
        if row >= len(self.products):
            return

        prod = self.products[row]
        p_name = prod["product_name"]
        p_num = prod["product_num"]

        confirm = QMessageBox.question(
            self,
            "تأكيد الحذف",
            f"هل تريد بالتأكيد حذف المادة:\n\n{p_num}. {p_name}\n\nسيتم حذفها وإعادة ترقيم المواد تلقائياً.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if confirm == QMessageBox.StandardButton.Yes:
            try:
                delete_lot_product(self.db, self.lot_index, p_num)
                self._load_data()
                QMessageBox.information(self, "✅ تم", f"تم حذف المادة بنجاح.")
            except Exception as e:
                QMessageBox.critical(self, "خطأ", f"تعذر حذف المادة:\n{e}")

    def _collect_quantities(self) -> Dict:
        qtys = {}
        qty_cols = self.lot_data["qty_columns"]
        for row in range(self.table.rowCount()):
            item_num = self.table.item(row, 0)
            if not item_num:
                continue
            try:
                p_num = int(item_num.text().strip())
            except ValueError:
                continue
            for col_idx in range(len(qty_cols)):
                item_q = self.table.item(row, 3 + col_idx)
                if item_q:
                    val_str = item_q.text().replace(",", ".").strip() or "0"
                    try:
                        val = float(val_str)
                    except ValueError:
                        val = 0.0
                else:
                    val = 0.0
                qtys[(p_num, col_idx)] = val
        return qtys

    def save_data(self):
        """حفظ بيانات البون والكميات والمورد"""
        try:
            qtys = self._collect_quantities()
            bon_num = self.txt_bon_num.text().strip()
            period = self.txt_period.text().strip()
            supplier = self.txt_supplier.text().strip()
            save_bon(
                self.db, self.residence_id, self.lot_index,
                bon_num, period, "", "", qtys,
                supplier_name=supplier
            )
            QMessageBox.information(self, "✅ تم الحفظ", "تم حفظ معطيات بون الطلب والمورد والكميات بنجاح.")
        except Exception as e:
            logger.error(f"Error saving bon: {e}")
            QMessageBox.critical(self, "خطأ", f"حدث خطأ أثناء الحفظ:\n{e}")

    def _get_residence_name_fr(self) -> str:
        try:
            res_svc = ResidenceService(self.db)
            res = res_svc.get_residence(self.residence_id)
            if res:
                return res.get("name_fr") or res.get("name") or "MOHAMMED TAHAR OUBAIDI OUARGLA"
        except Exception:
            pass
        return "MOHAMMED TAHAR OUBAIDI OUARGLA"

    def preview_bon(self):
        """معاينة بون الطلب"""
        try:
            qtys = self._collect_quantities()
            html = generate_bon_html(
                lot_data=self.lot_data,
                residence_name_fr=self._get_residence_name_fr(),
                bon_number=self.txt_bon_num.text().strip(),
                period_label=self.txt_period.text().strip(),
                supplier_name=self.txt_supplier.text().strip(),
                quantities=qtys,
                products=self.products
            )
            dlg = BonPreviewDialog(html, export_callback=self.export_excel, parent=self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self, "خطأ", str(e))

    def print_bon(self):
        """طباعة البون بمقياس صفحة A4 حقيقي واضح ومتناسق"""
        try:
            qtys = self._collect_quantities()
            html = generate_bon_html(
                lot_data=self.lot_data,
                residence_name_fr=self._get_residence_name_fr(),
                bon_number=self.txt_bon_num.text().strip(),
                period_label=self.txt_period.text().strip(),
                supplier_name=self.txt_supplier.text().strip(),
                quantities=qtys,
                products=self.products
            )
            print_html_report(
                self,
                html,
                is_landscape=False,
                job_title=f"Bon de Commande - {self.lot_data.get('sheet_name', '')}",
                direct_print=False,
                margins_mm=8.0,
            )
        except Exception as e:
            QMessageBox.critical(self, "خطأ في الطباعة", str(e))

    def export_excel(self):
        """تصدير البون الحالي إلى ملف Excel رسمي"""
        try:
            default_filename = f"Bon_Commande_{self.lot_data['sheet_name']}.xlsx".replace(" ", "_")
            path, _ = QFileDialog.getSaveFileName(
                self, "تصدير إلى ملف Excel", default_filename, "Excel Files (*.xlsx)"
            )
            if not path:
                return

            qtys = self._collect_quantities()
            export_bon_to_excel(
                filepath=path,
                lot_data=self.lot_data,
                residence_name_fr=self._get_residence_name_fr(),
                bon_number=self.txt_bon_num.text().strip(),
                period_label=self.txt_period.text().strip(),
                supplier_name=self.txt_supplier.text().strip(),
                quantities=qtys,
                products=self.products
            )

            res = QMessageBox.information(
                self, "✅ تم التصدير",
                f"تم تصدير ملف Excel بنجاح إلى المسار:\n{path}\n\nهل تريد فتح الملف الآن؟",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if res == QMessageBox.StandardButton.Yes:
                os.startfile(path)

        except Exception as e:
            logger.error(f"Error exporting excel: {e}")
            QMessageBox.critical(self, "خطأ في التصدير", f"تعذر تصدير الملف:\n{e}")


# ─────────────────────────────────────────────────────────────────────────────
# تبويب اللوت الخاص بالمديرية (DirectorateLotTab) - يدعم التعديل الكامل لكل إقامة
# ─────────────────────────────────────────────────────────────────────────────

class DirectorateLotTab(QWidget):
    """
    تبويب اللوت للمديرية:
    - يتيح التعديل المباشر على فواتير وبونات كل إقامة وحفظها بشكل مستقل
    - يتيح عرض وجمع جميع الإقامات في جدول إجمالي وطباعته وتصديره إلى Excel
    """

    def __init__(self, lot_index: int, db: DatabaseManager,
                 residences: List[Dict], parent=None):
        super().__init__(parent)
        self.lot_index = lot_index
        self.db = db
        self.residences = residences
        self.lot_data = LOTS_METADATA[lot_index]
        self.products: List[Dict] = []
        self._loading = False
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)

        # ─── شريط التصفية والخيارات ───
        filter_bar = QHBoxLayout()
        filter_bar.addWidget(QLabel("<b>عرض وتعديل معطيات:</b>"))
        self.cmb_residence = QComboBox()
        self.cmb_residence.addItem("📊 مجموع جميع الإقامات (Total Général)", -1)
        for res in self.residences:
            r_name = res.get("name_fr") or res.get("name", "")
            self.cmb_residence.addItem(f"🏠 {r_name}", res.get("id", 0))
        self.cmb_residence.currentIndexChanged.connect(self._on_residence_changed)
        filter_bar.addWidget(self.cmb_residence)

        filter_bar.addSpacing(10)

        # حقول التعديل الخاصة بالإقامة المختارة من قبل المديرية
        self.lbl_sup = QLabel("<b>المورد:</b>")
        self.txt_supplier = QLineEdit()
        self.txt_supplier.setPlaceholderText("اسم المورد...")
        self.txt_supplier.setMaximumWidth(140)
        filter_bar.addWidget(self.lbl_sup)
        filter_bar.addWidget(self.txt_supplier)

        self.lbl_bon = QLabel("<b>رقم البون:</b>")
        self.txt_bon_num = QLineEdit()
        self.txt_bon_num.setPlaceholderText("023/2026")
        self.txt_bon_num.setMaximumWidth(90)
        filter_bar.addWidget(self.lbl_bon)
        filter_bar.addWidget(self.txt_bon_num)

        self.lbl_per = QLabel("<b>الفترة:</b>")
        self.txt_period = QLineEdit()
        self.txt_period.setPlaceholderText("الفترة...")
        self.txt_period.setMaximumWidth(130)
        filter_bar.addWidget(self.lbl_per)
        filter_bar.addWidget(self.txt_period)

        filter_bar.addStretch()

        # زر حفظ تعديلات الإقامة
        self.btn_save_res = QPushButton("💾 حفظ تعديلات الإقامة")
        self.btn_save_res.setStyleSheet("""
            QPushButton {
                background-color: #0D9488;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #0F766E; }
        """)
        self.btn_save_res.clicked.connect(self._save_current_residence)
        filter_bar.addWidget(self.btn_save_res)

        layout.addLayout(filter_bar)

        # ─── شريط أزرار الإجراءات (إضافة مادة، حذف مادة، تصدير، طباعة) ───
        action_bar = QHBoxLayout()

        self.btn_add_product = QPushButton("➕ إضافة مادة")
        self.btn_add_product.clicked.connect(self._add_product)
        action_bar.addWidget(self.btn_add_product)

        self.btn_del_product = QPushButton("🗑️ حذف مادة")
        self.btn_del_product.clicked.connect(self._delete_product)
        action_bar.addWidget(self.btn_del_product)

        action_bar.addStretch()

        self.btn_refresh = QPushButton("🔄 تحديث")
        self.btn_refresh.clicked.connect(self._load_data)
        action_bar.addWidget(self.btn_refresh)

        self.btn_export_excel = QPushButton("📊 تصدير Excel (.xlsx)")
        self.btn_export_excel.setStyleSheet("""
            QPushButton {
                background-color: #16A34A;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #15803D; }
        """)
        self.btn_export_excel.clicked.connect(self.export_excel)
        action_bar.addWidget(self.btn_export_excel)

        self.btn_preview = QPushButton("👁️ معاينة (Aperçu)")
        self.btn_preview.setStyleSheet("""
            QPushButton {
                background-color: #7C3AED;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #6D28D9; }
        """)
        self.btn_preview.clicked.connect(self.preview_view)
        action_bar.addWidget(self.btn_preview)

        self.btn_print = QPushButton("🖨️ طباعة")
        self.btn_print.setStyleSheet("""
            QPushButton {
                background-color: #1D4ED8;
                color: #FFFFFF;
                font-weight: bold;
                padding: 6px 14px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #1E40AF; }
        """)
        self.btn_print.clicked.connect(self.print_view)
        action_bar.addWidget(self.btn_print)

        layout.addLayout(action_bar)

        # ─── جدول العرض والتعديل ───
        self.table = QTableWidget()
        self.table.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(True)
        self.table.setStyleSheet("""
            QTableWidget {
                background-color: #FFFFFF;
                color: #000000;
                gridline-color: #94A3B8;
                font-size: 13px;
                border: 2px solid #000000;
                selection-background-color: #BAE6FD;
                selection-color: #000000;
            }
            QHeaderView::section {
                background-color: #F1F5F9;
                color: #000000;
                font-weight: bold;
                font-size: 12px;
                border: 1px solid #000000;
                padding: 5px;
            }
            QTableWidget::item:alternate {
                background-color: #F8FAFC;
            }
        """)

        layout.addWidget(self.table)
        self.table.cellChanged.connect(self._on_cell_changed)

    def _setup_table_headers(self, is_aggregate: bool):
        qty_cols = self.lot_data["qty_columns"]
        headers = ["N°", "Produits", "Unité"] + qty_cols
        if is_aggregate:
            headers.append("الإجمالي (TOTAL)")
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for i in range(len(headers) - 3):
            self.table.horizontalHeader().setSectionResizeMode(3 + i, QHeaderView.ResizeMode.ResizeToContents)

    def _load_data(self):
        try:
            self.products = get_lot_products(self.db, self.lot_index)
            self.all_bons = load_all_bons_for_lot(self.db, self.lot_index)
            self.bons_by_res = {b["residence_id"]: b for b in self.all_bons}
            self._refresh_view()
        except Exception as e:
            logger.error(f"Error loading directorate data: {e}")

    def _on_residence_changed(self):
        self._refresh_view()

    def _refresh_view(self):
        self._loading = True
        try:
            selected_id = self.cmb_residence.currentData()
            is_agg = (selected_id == -1)
            self._setup_table_headers(is_agg)
            self.table.setRowCount(len(self.products))

            qty_cols = self.lot_data["qty_columns"]

            if is_agg:
                # وضع المجموع: للقراءة فقط
                self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
                self.btn_save_res.setVisible(False)
                self.lbl_sup.setVisible(False)
                self.txt_supplier.setVisible(False)
                self.lbl_bon.setVisible(False)
                self.txt_bon_num.setVisible(False)
                self.lbl_per.setVisible(False)
                self.txt_period.setVisible(False)

                quantities = aggregate_quantities(self.all_bons, self.products, qty_cols)
            else:
                # وضع إقامة محددة: قابل للتعديل الكامل من طرف المديرية
                self.table.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
                self.btn_save_res.setVisible(True)
                self.lbl_sup.setVisible(True)
                self.txt_supplier.setVisible(True)
                self.lbl_bon.setVisible(True)
                self.txt_bon_num.setVisible(True)
                self.lbl_per.setVisible(True)
                self.txt_period.setVisible(True)

                bon = self.bons_by_res.get(selected_id, {})
                quantities = bon.get("quantities", {}) if bon else {}
                self.txt_supplier.setText(bon.get("supplier_name", "").strip() or self.lot_data.get("fournisseur_default", ""))
                self.txt_bon_num.setText(bon.get("bon_number", ""))
                self.txt_period.setText(bon.get("period_label", ""))

            for row_idx, prod in enumerate(self.products):
                p_num = prod["product_num"]
                p_name = prod["product_name"]
                p_unit = prod["product_unit"]

                item_num = QTableWidgetItem(str(p_num))
                item_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item_num.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(row_idx, 0, item_num)

                item_name = QTableWidgetItem(p_name)
                if is_agg:
                    item_name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(row_idx, 1, item_name)

                item_unit = QTableWidgetItem(p_unit)
                item_unit.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if is_agg:
                    item_unit.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(row_idx, 2, item_unit)

                total_row = 0.0
                for col_idx in range(len(qty_cols)):
                    q_val = quantities.get((p_num, col_idx), 0) or 0
                    total_row += float(q_val)
                    txt_q = str(int(q_val)) if q_val == int(q_val) else f"{q_val:.2f}"
                    item_q = QTableWidgetItem(txt_q)
                    item_q.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if is_agg:
                        item_q.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    self.table.setItem(row_idx, 3 + col_idx, item_q)

                if is_agg:
                    txt_tot = str(int(total_row)) if total_row == int(total_row) else f"{total_row:.2f}"
                    item_tot = QTableWidgetItem(txt_tot)
                    item_tot.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    item_tot.setBackground(QColor("#EFF6FF"))
                    item_tot.setFont(QFont("Arial", 10, QFont.Weight.Bold))
                    item_tot.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    self.table.setItem(row_idx, 3 + len(qty_cols), item_tot)

        finally:
            self._loading = False

    def _on_cell_changed(self, row, col):
        if self._loading:
            return
        selected_id = self.cmb_residence.currentData()
        if selected_id == -1:
            return
        # تحديث المادة إذا عُدل الاسم أو الوحدة
        if col in (1, 2) and row < len(self.products):
            prod = self.products[row]
            item_name = self.table.item(row, 1)
            item_unit = self.table.item(row, 2)
            if item_name and item_unit:
                new_n = item_name.text().strip()
                new_u = item_unit.text().strip()
                if new_n and new_u:
                    update_lot_product(self.db, self.lot_index, prod["product_num"], new_n, new_u)
                    prod["product_name"] = new_n
                    prod["product_unit"] = new_u

    def _collect_quantities(self) -> Dict:
        qtys = {}
        qty_cols = self.lot_data["qty_columns"]
        for row in range(self.table.rowCount()):
            item_num = self.table.item(row, 0)
            if not item_num:
                continue
            try:
                p_num = int(item_num.text().strip())
            except ValueError:
                continue
            for col_idx in range(len(qty_cols)):
                item_q = self.table.item(row, 3 + col_idx)
                if item_q:
                    val_str = item_q.text().replace(",", ".").strip() or "0"
                    try:
                        val = float(val_str)
                    except ValueError:
                        val = 0.0
                else:
                    val = 0.0
                qtys[(p_num, col_idx)] = val
        return qtys

    def _save_current_residence(self):
        """حفظ التعديلات التي أجرتها المديرية على إقامة محددة"""
        selected_id = self.cmb_residence.currentData()
        if selected_id == -1:
            return
        try:
            qtys = self._collect_quantities()
            bon_num = self.txt_bon_num.text().strip()
            period = self.txt_period.text().strip()
            supplier = self.txt_supplier.text().strip()

            save_bon(
                self.db, selected_id, self.lot_index,
                bon_num, period, "", "", qtys,
                supplier_name=supplier
            )

            # إعادة تحميل البيانات لتحديث المجاميع
            self.all_bons = load_all_bons_for_lot(self.db, self.lot_index)
            self.bons_by_res = {b["residence_id"]: b for b in self.all_bons}

            res_name = self.cmb_residence.currentText()
            QMessageBox.information(
                self, "✅ تم الحفظ بنجاح",
                f"تم حفظ تعديلات بون الطلب والمورد والكميات لـ:\n{res_name}"
            )
        except Exception as e:
            logger.error(f"Error saving directorate residence: {e}")
            QMessageBox.critical(self, "خطأ", f"تعذر حفظ التعديلات:\n{e}")

    def _add_product(self):
        dlg = AddProductDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            name, unit = dlg.get_data()
            try:
                add_lot_product(self.db, self.lot_index, name, unit)
                self._load_data()
                QMessageBox.information(self, "✅", f"تمت إضافة: {name}")
            except Exception as e:
                QMessageBox.critical(self, "خطأ", str(e))

    def _delete_product(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.warning(self, "تنبيه", "يرجى تحديد المادة أولاً.")
            return
        row = rows[0].row()
        if row >= len(self.products):
            return
        prod = self.products[row]
        if QMessageBox.question(self, "تأكيد", f"حذف: {prod['product_name']}؟") == QMessageBox.StandardButton.Yes:
            delete_lot_product(self.db, self.lot_index, prod["product_num"])
            self._load_data()

    def _get_current_html(self) -> str:
        selected_id = self.cmb_residence.currentData()
        qty_cols = self.lot_data["qty_columns"]

        if selected_id == -1:
            quantities = aggregate_quantities(self.all_bons, self.products, qty_cols)
            res_name_fr = "TOTAL DIRECTION (TOUTES LES RESIDENCES)"
            agg_names = [r.get("name_fr") or r.get("name", "") for r in self.residences]
            return generate_bon_html(
                lot_data=self.lot_data,
                residence_name_fr=res_name_fr,
                bon_number="MOUV-GLOBAL/2026",
                period_label="Période Globale",
                supplier_name=self.lot_data.get("fournisseur_default", ""),
                quantities=quantities,
                products=self.products,
                is_aggregate=True,
                aggregate_residences=agg_names
            )
        else:
            bon = self.bons_by_res.get(selected_id, {})
            quantities = self._collect_quantities()
            res = next((r for r in self.residences if r.get("id") == selected_id), None)
            res_name_fr = res.get("name_fr") or res.get("name", "") if res else "RESIDENCE"
            bon_num = self.txt_bon_num.text().strip()
            period = self.txt_period.text().strip()
            supplier = self.txt_supplier.text().strip()
            return generate_bon_html(
                lot_data=self.lot_data,
                residence_name_fr=res_name_fr,
                bon_number=bon_num,
                period_label=period,
                supplier_name=supplier,
                quantities=quantities,
                products=self.products
            )

    def preview_view(self):
        try:
            html = self._get_current_html()
            dlg = BonPreviewDialog(html, export_callback=self.export_excel, parent=self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self, "خطأ", str(e))

    def print_view(self):
        try:
            html = self._get_current_html()
            print_html_report(
                self,
                html,
                is_landscape=False,
                job_title=f"Bon de Commande - {self.lot_data.get('sheet_name', '')}",
                direct_print=False,
                margins_mm=8.0,
            )
        except Exception as e:
            QMessageBox.critical(self, "خطأ في الطباعة", str(e))

    def export_excel(self):
        try:
            selected_id = self.cmb_residence.currentData()
            is_agg = (selected_id == -1)

            default_name = f"Bon_Direction_{self.lot_data['sheet_name']}.xlsx".replace(" ", "_")
            path, _ = QFileDialog.getSaveFileName(
                self, "تصدير إلى ملف Excel", default_name, "Excel Files (*.xlsx)"
            )
            if not path:
                return

            qty_cols = self.lot_data["qty_columns"]

            if is_agg:
                quantities = aggregate_quantities(self.all_bons, self.products, qty_cols)
                res_name_fr = "TOTAL DIRECTION (TOUTES LES RESIDENCES)"
                bon_num = "MOUV-GLOBAL/2026"
                period = "Période Globale"
                supplier = self.lot_data.get("fournisseur_default", "")
                agg_names = [r.get("name_fr") or r.get("name", "") for r in self.residences]
            else:
                quantities = self._collect_quantities()
                res = next((r for r in self.residences if r.get("id") == selected_id), None)
                res_name_fr = res.get("name_fr") or res.get("name", "") if res else "RESIDENCE"
                bon_num = self.txt_bon_num.text().strip()
                period = self.txt_period.text().strip()
                supplier = self.txt_supplier.text().strip()
                agg_names = None

            export_bon_to_excel(
                filepath=path,
                lot_data=self.lot_data,
                residence_name_fr=res_name_fr,
                bon_number=bon_num,
                period_label=period,
                supplier_name=supplier,
                quantities=quantities,
                products=self.products,
                is_aggregate=is_agg,
                aggregate_residences=agg_names
            )

            res = QMessageBox.information(
                self, "✅ تم التصدير",
                f"تم تصدير ملف Excel بنجاح إلى:\n{path}\n\nهل تريد فتح الملف الآن؟",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if res == QMessageBox.StandardButton.Yes:
                os.startfile(path)

        except Exception as e:
            logger.error(f"Error exporting excel in directorate tab: {e}")
            QMessageBox.critical(self, "خطأ في التصدير", f"تعذر تصدير الملف:\n{e}")


# ─────────────────────────────────────────────────────────────────────────────
# نافذة المعاينة (BonPreviewDialog) - ورقة بيضاء رسمية مع أزرار الطباعة والتصدير
# ─────────────────────────────────────────────────────────────────────────────

class BonPreviewDialog(QDialog):
    """نافذة معاينة تحاكي ورقة Excel تماماً"""

    def __init__(self, html: str, export_callback=None, parent=None):
        super().__init__(parent)
        self.html = html
        self.export_callback = export_callback
        self.setWindowTitle("معاينة بون الطلب الرسمي (Aperçu Bon de Commande - Excel)")
        self.resize(940, 780)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setStyleSheet("QDialog { background-color: #E2E8F0; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 12, 15, 12)
        layout.setSpacing(10)

        self.browser = QTextBrowser()
        self.browser.setHtml(html)
        self.browser.setOpenExternalLinks(False)
        self.browser.setStyleSheet("""
            QTextBrowser {
                background-color: #FFFFFF !important;
                color: #000000 !important;
                border: 2px solid #64748B;
                border-radius: 4px;
                padding: 15px;
                selection-background-color: #BAE6FD;
                selection-color: #000000;
            }
        """)
        layout.addWidget(self.browser)

        btn_bar = QHBoxLayout()

        btn_print = QPushButton("🖨️ طباعة الآن (Imprimer)")
        btn_print.setStyleSheet("""
            QPushButton {
                background-color: #1D4ED8;
                color: #FFFFFF;
                font-weight: bold;
                padding: 7px 20px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #1E40AF; }
        """)
        btn_print.clicked.connect(self._print)
        btn_bar.addWidget(btn_print)

        if self.export_callback:
            btn_export = QPushButton("📊 تصدير Excel (.xlsx)")
            btn_export.setStyleSheet("""
                QPushButton {
                    background-color: #16A34A;
                    color: #FFFFFF;
                    font-weight: bold;
                    padding: 7px 18px;
                    border-radius: 5px;
                }
                QPushButton:hover { background-color: #15803D; }
            """)
            btn_export.clicked.connect(self._export_excel_action)
            btn_bar.addWidget(btn_export)

        btn_save = QPushButton("💾 حفظ كملف HTML")
        btn_save.setStyleSheet("""
            QPushButton {
                background-color: #0D9488;
                color: #FFFFFF;
                font-weight: bold;
                padding: 7px 18px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #0F766E; }
        """)
        btn_save.clicked.connect(self._save_html)
        btn_bar.addWidget(btn_save)

        btn_bar.addStretch()

        btn_close = QPushButton("✖ إغلاق")
        btn_close.setStyleSheet("""
            QPushButton {
                background-color: #64748B;
                color: #FFFFFF;
                font-weight: bold;
                padding: 7px 18px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #475569; }
        """)
        btn_close.clicked.connect(self.reject)
        btn_bar.addWidget(btn_close)

        layout.addLayout(btn_bar)

    def _export_excel_action(self):
        if self.export_callback:
            self.export_callback()

    def _print(self):
        print_html_report(
            self,
            self.html,
            is_landscape=False,
            job_title="Bon de Commande",
            direct_print=True,
            margins_mm=8.0,
        )

    def _save_html(self):
        path, _ = QFileDialog.getSaveFileName(self, "حفظ ملف HTML", "", "HTML Files (*.html)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self.html)
                QMessageBox.information(self, "✅ تم", "تم حفظ الملف بنجاح.")
            except Exception as e:
                QMessageBox.critical(self, "خطأ", str(e))


# ─────────────────────────────────────────────────────────────────────────────
# الواجهة العامة المدمجة في البرنامج (Main Bon Commande Widget)
# ─────────────────────────────────────────────────────────────────────────────

class BonCommandeWidget(QWidget):
    """الواجهة الرئيسية لبونات الطلب (Bons de Commande)"""

    def __init__(self, db: DatabaseManager, current_user: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.db = db
        self.current_user = current_user
        self.is_admin = current_user.get("role") == "SUPER_ADMIN"
        self.residence_id = current_user.get("residence_id") or 1
        self.res_svc = ResidenceService(db)
        self.residences = self.res_svc.list_residences(only_active=True)

        self._setup_ui()

    def _setup_ui(self):
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        title_bar = QHBoxLayout()
        lbl_title = QLabel("📋 بونات الطلب الرسمية — Bons de Commande (Excel)")
        lbl_title.setStyleSheet("font-size:18px; font-weight:bold; color:#0D9488;")
        title_bar.addWidget(lbl_title)
        title_bar.addStretch()

        if self.is_admin:
            lbl_mode = QLabel("🏛️ وضع المديرية العامة — متابعة وتعديل فواتير كل الإقامات + المجموع الكلي")
            lbl_mode.setStyleSheet("font-size:12px; color:#7C3AED; font-weight:bold;")
            title_bar.addWidget(lbl_mode)
        else:
            res = self.res_svc.get_residence(self.residence_id)
            r_name = res.get("name_fr") or res.get("name", "الإقامة") if res else "الإقامة"
            lbl_mode = QLabel(f"🏠 {r_name}")
            lbl_mode.setStyleSheet("font-size:12px; color:#0D9488; font-weight:bold;")
            title_bar.addWidget(lbl_mode)

        layout.addLayout(title_bar)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #CBD5E1;")
        layout.addWidget(line)

        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        self.tabs.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        for i, lot_meta in enumerate(LOTS_METADATA):
            sheet_name = lot_meta["sheet_name"]
            if self.is_admin:
                tab = DirectorateLotTab(i, self.db, self.residences, self)
            else:
                tab = LotTabWidget(i, self.db, self.residence_id, is_admin=False, parent=self)
            self.tabs.addTab(tab, f"📄 {sheet_name}")

        layout.addWidget(self.tabs)

        hint_bar = QHBoxLayout()
        if self.is_admin:
            hint = QLabel(
                "💡 يمكن للمديرية اختيار أي إقامة لتعديل بونها وموردها وحفظه مباشرة، أو اختيار 'مجموع جميع الإقامات' للتصدير والطباعة الإجمالية."
            )
        else:
            hint = QLabel(
                "💡 يمكنك تعديل الكميات واسم المورد، أو استخدام زري ➕ إضافة مادة و 🗑️ حذف مادة، وتصدير البون إلى Excel."
            )
        hint.setStyleSheet("color: #64748B; font-size:11px;")
        hint_bar.addWidget(hint)
        hint_bar.addStretch()
        layout.addLayout(hint_bar)

    def refresh(self):
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if hasattr(tab, "_load_data"):
                tab._load_data()
