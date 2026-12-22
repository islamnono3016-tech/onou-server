try:
    from core.time_service import TimeService
except Exception:
    TimeService = None
import sqlite3
import datetime
import math
from typing import List, Dict, Any, Optional, Tuple
from database.db_manager import DatabaseManager

class InsufficientStockError(Exception):
    """خطأ عدم كفاية المخزون لمنع الرصيد السالب"""
    def __init__(self, article_name: str, requested: float, available: float):
        self.article_name = article_name
        self.requested = requested
        self.available = available
        super().__init__(f"المخزون غير كافٍ للمادة '{article_name}': الكمية المطلوبة ({requested}) تتجاوز المتوفر ({available})")

class StockService:
    """محرك إدارة العمليات المحاسبية والمخزنية"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None, residence_id: int = 1):
        self.db = db_manager or DatabaseManager()
        self.residence_id = residence_id

    def set_residence(self, residence_id: int):
        self.residence_id = residence_id

    def get_residences_list(self, only_active: bool = True) -> List[Dict[str, Any]]:
        from core.cache_service import CacheService
        return CacheService.get_residences(self.db, only_active=only_active)

    def _enqueue_sync(self, entity_type: str, action: str, entity_id: Any, payload: Dict[str, Any], residence_id: Optional[int] = None):
        """إضافة حركة إلى رتل المزامنة في الخلفية عند العمل كعميل إقامة"""
        if getattr(self, "_skip_enqueue", False):
            return
        try:
            from core.config import AppConfig
            if AppConfig.is_client_mode() or AppConfig.get("auto_sync", True):
                r_id = residence_id or self.residence_id
                from core.sync_service import SyncService
                sync_s = SyncService(self.db)
                sync_s.enqueue(
                    residence_id=r_id,
                    entity_type=entity_type,
                    action=action,
                    entity_id=str(entity_id),
                    payload=payload
                )

                # إرسال فوري فائق السرعة في الخلفية بمجرد الحفظ دون أي تأخير
                import threading
                def _instant_push():
                    try:
                        sync_s.push_pending(residence_id=r_id)
                    except Exception:
                        pass
                    try:
                        # رفع الحزمة الكاملة للإقامة لضمان وصول جميع الأيام المحفوظة مع كافة الأيام السابقة فوراً للسحابة
                        sync_s.push_full_residence_data(residence_id=r_id)
                    except Exception:
                        pass
                threading.Thread(target=_instant_push, daemon=True).start()
        except Exception:
            pass

    # -------------------------------------------------------------
    # إدارة المواد والأسعار (Articles & Catalog)
    # -------------------------------------------------------------
    def get_articles(self, search: str = "", category_id: Optional[int] = None, only_active: bool = True, residence_id: Optional[int] = None) -> List[Dict[str, Any]]:
        r_id = residence_id or self.residence_id
        from core.cache_service import CacheService
        all_articles = CacheService.get_articles(self.db, residence_id=r_id, only_active=only_active)

        if not search and category_id is None:
            return all_articles

        results = all_articles
        if category_id is not None:
            results = [a for a in results if a.get("category_id") == category_id]
        if search:
            s = search.lower().strip()
            results = [a for a in results if s in (a.get("name") or "").lower() or s in (a.get("code") or "").lower()]
        return results

    def get_article(self, article_id: int, residence_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            cur = conn.execute("""
                SELECT a.id, a.code, a.name, a.category_id, a.unit,
                       COALESCE(ra.price_ht, a.price_ht) as price_ht,
                       COALESCE(ra.discount_rate, a.discount_rate) as discount_rate,
                       COALESCE(ra.discount_amount, a.discount_amount) as discount_amount,
                       COALESCE(ra.price_after_discount, a.price_after_discount) as price_after_discount,
                       COALESCE(ra.tva_rate, a.tva_rate) as tva_rate,
                       COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_pmp, a.current_pmp, a.price_ttc) as current_pmp,
                       COALESCE(ra.safety_stock, a.safety_stock) as safety_stock,
                       COALESCE(ra.initial_stock, a.initial_stock) as initial_stock,
                       COALESCE(ra.current_stock, a.current_stock) as current_stock,
                       a.is_active, c.name as category_name
                FROM articles a
                LEFT JOIN categories c ON a.category_id = c.id
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.id = ?
            """, (r_id, article_id))
            row = cur.fetchone()
            return dict(row) if row else None

    def recalculate_residence_costs_from_prices(self, residence_id: Optional[int] = None):
        """
        إعادة حساب وتحديث كافة تكاليف ومصاريف ورقة الاستهلاك والوصولات والحركات
        للإقامة المحددة استناداً إلى الأسعار الجديدة المعزولة بدقة متناهية
        """
        with self.db.get_connection() as conn:
            target_ids = [residence_id] if residence_id else [r["id"] for r in conn.execute("SELECT id FROM residences").fetchall()]
            for r_id in target_ids:
                # 1. تحديث أسعار وتكاليف عناصر وصولات الإخراج (exit_voucher_items) بدقة سنتيمين
                conn.execute("""
                    UPDATE exit_voucher_items
                    SET 
                        unit_price_ttc = ROUND(COALESCE(
                            (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                             FROM articles a 
                             LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                             WHERE a.id = exit_voucher_items.article_id),
                            unit_price_ttc
                        ), 2),
                        total_cost = ROUND(
                            ROUND(qty_breakfast * ROUND(COALESCE(
                                (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                                 FROM articles a 
                                 LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                                 WHERE a.id = exit_voucher_items.article_id),
                                unit_price_ttc
                            ), 2), 2) +
                            ROUND(qty_lunch * ROUND(COALESCE(
                                (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                                 FROM articles a 
                                 LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                                 WHERE a.id = exit_voucher_items.article_id),
                                unit_price_ttc
                            ), 2), 2) +
                            ROUND(qty_dinner * ROUND(COALESCE(
                                (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                                 FROM articles a 
                                 LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                                 WHERE a.id = exit_voucher_items.article_id),
                                unit_price_ttc
                            ), 2), 2) +
                            ROUND(qty_other * ROUND(COALESCE(
                                (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                                 FROM articles a 
                                 LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                                 WHERE a.id = exit_voucher_items.article_id),
                                unit_price_ttc
                            ), 2), 2)
                        , 2)
                    WHERE voucher_id IN (SELECT id FROM exit_vouchers WHERE residence_id = ?)
                """, (r_id, r_id, r_id, r_id, r_id, r_id))

                # 2. تحديث مجاميع وصولات الإخراج (exit_vouchers)
                conn.execute("""
                    UPDATE exit_vouchers
                    SET
                        total_breakfast_cost = COALESCE((
                            SELECT ROUND(SUM(ROUND(evi.qty_breakfast * evi.unit_price_ttc, 2)), 2)
                            FROM exit_voucher_items evi
                            WHERE evi.voucher_id = exit_vouchers.id
                        ), 0.0),
                        total_lunch_cost = COALESCE((
                            SELECT ROUND(SUM(ROUND(evi.qty_lunch * evi.unit_price_ttc, 2)), 2)
                            FROM exit_voucher_items evi
                            WHERE evi.voucher_id = exit_vouchers.id
                        ), 0.0),
                        total_dinner_cost = COALESCE((
                            SELECT ROUND(SUM(ROUND(evi.qty_dinner * evi.unit_price_ttc, 2)), 2)
                            FROM exit_voucher_items evi
                            WHERE evi.voucher_id = exit_vouchers.id
                        ), 0.0),
                        total_amount = COALESCE((
                            SELECT ROUND(SUM(ROUND(evi.total_cost, 2)), 2)
                            FROM exit_voucher_items evi
                            WHERE evi.voucher_id = exit_vouchers.id
                        ), 0.0)
                    WHERE residence_id = ?
                """, (r_id,))

                # 3. تحديث مصاريف وتكاليف الوجبات اليومية (daily_meals_tracking)
                conn.execute("""
                    UPDATE daily_meals_tracking
                    SET
                        bf_expense = COALESCE((
                            SELECT SUM(ev.total_breakfast_cost)
                            FROM exit_vouchers ev
                            WHERE ev.date = daily_meals_tracking.date AND ev.residence_id = daily_meals_tracking.residence_id AND ev.voucher_type = 'KITCHEN'
                        ), bf_expense),
                        lu_expense = COALESCE((
                            SELECT SUM(ev.total_lunch_cost)
                            FROM exit_vouchers ev
                            WHERE ev.date = daily_meals_tracking.date AND ev.residence_id = daily_meals_tracking.residence_id AND ev.voucher_type = 'KITCHEN'
                        ), lu_expense),
                        di_expense = COALESCE((
                            SELECT SUM(ev.total_dinner_cost)
                            FROM exit_vouchers ev
                            WHERE ev.date = daily_meals_tracking.date AND ev.residence_id = daily_meals_tracking.residence_id AND ev.voucher_type = 'KITCHEN'
                        ), di_expense)
                    WHERE residence_id = ?
                """, (r_id,))

                conn.execute("""
                    UPDATE daily_meals_tracking
                    SET
                        daily_food_expense = bf_expense + lu_expense + di_expense,
                        student_daily_cost = CASE 
                            WHEN di_total > 0 AND (lu_total + di_total) > 0 THEN (bf_expense + lu_expense + di_expense) / CAST(lu_total + di_total AS REAL)
                            WHEN lu_total > 0 THEN (bf_expense + lu_expense + di_expense) / CAST(lu_total AS REAL)
                            ELSE 0.0
                        END
                    WHERE residence_id = ?
                """, (r_id,))

                # 4. تحديث حركات المخزون (stock_movements)
                conn.execute("""
                    UPDATE stock_movements
                    SET
                        unit_price = COALESCE(
                            (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                             FROM articles a 
                             LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = stock_movements.residence_id
                             WHERE a.id = stock_movements.article_id),
                            unit_price
                        ),
                        total_value = (qty_in + qty_out) * COALESCE(
                            (SELECT COALESCE(ra.price_ttc, a.price_ttc) 
                             FROM articles a 
                             LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = stock_movements.residence_id
                             WHERE a.id = stock_movements.article_id),
                            unit_price
                        )
                    WHERE residence_id = ? AND movement_type IN ('KITCHEN_OUT', 'LOAN_OUT')
                """, (r_id,))

            conn.commit()

        try:
            from core.cache_service import CacheService
            CacheService.invalidate_all()
        except Exception:
            pass

    def save_article(self, data: Dict[str, Any], residence_id: Optional[int] = None, apply_to_all_residences: bool = False, auto_recalculate: bool = True) -> int:
        """إضافة أو تعديل مادة مع حساب وحفظ الأسعار الخاصة بالإقامة أو تعميمها بدقة وعزل تام"""
        r_id = residence_id or data.get("residence_id") or self.residence_id
        price_ht = round(float(data.get("price_ht", 0.0)), 2)
        discount_rate = float(data.get("discount_rate", 0.0)) # مثلاً 0.05
        discount_amount = round(price_ht * discount_rate, 2)
        price_after_discount = round(price_ht - discount_amount, 2)
        tva_raw = float(data.get("tva_rate", 0.0))
        tva_rate = (tva_raw * 100.0) if (0.0 < tva_raw <= 1.0) else tva_raw
        price_ttc = round(price_after_discount * (1.0 + (tva_rate / 100.0)), 2)

        article_id = data.get("id")
        with self.db.get_connection() as conn:
            if article_id:
                if "name" in data:
                    if apply_to_all_residences:
                        conn.execute("""
                            UPDATE articles SET
                                code = ?, name = ?, category_id = ?, unit = ?,
                                price_ht = ?, discount_rate = ?, discount_amount = ?,
                                price_after_discount = ?, tva_rate = ?, price_ttc = ?,
                                safety_stock = ?, is_active = ?
                            WHERE id = ?
                        """, (
                            data.get("code", ""), data["name"], data.get("category_id"),
                            data.get("unit", "كلغ"), price_ht, discount_rate, discount_amount,
                            price_after_discount, tva_rate, price_ttc,
                            float(data.get("safety_stock", 0.0)), int(data.get("is_active", 1)),
                            article_id
                        ))
                    else:
                        conn.execute("""
                            UPDATE articles SET
                                code = ?, name = ?, category_id = ?, unit = ?,
                                safety_stock = ?, is_active = ?
                            WHERE id = ?
                        """, (
                            data.get("code", ""), data["name"], data.get("category_id"),
                            data.get("unit", "كلغ"),
                            float(data.get("safety_stock", 0.0)), int(data.get("is_active", 1)),
                            article_id
                        ))

                if apply_to_all_residences:
                    conn.execute("""
                        UPDATE residence_articles SET
                            price_ht = ?, discount_rate = ?, discount_amount = ?,
                            price_after_discount = ?, tva_rate = ?, price_ttc = ?
                        WHERE article_id = ?
                    """, (price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc, article_id))
                else:
                    conn.execute("""
                        INSERT INTO residence_articles (
                            residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp,
                            price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                        ) VALUES (?, ?, 0.0, 0.0, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(residence_id, article_id) DO UPDATE SET
                            price_ht = excluded.price_ht,
                            discount_rate = excluded.discount_rate,
                            discount_amount = excluded.discount_amount,
                            price_after_discount = excluded.price_after_discount,
                            tva_rate = excluded.tva_rate,
                            price_ttc = excluded.price_ttc
                    """, (
                        r_id, article_id, float(data.get("safety_stock", 0.0)), price_ttc,
                        price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                    ))
            else:
                initial_stock = float(data.get("initial_stock", 0.0))
                cur = conn.execute("""
                    INSERT INTO articles (
                        code, name, category_id, unit,
                        price_ht, discount_rate, discount_amount,
                        price_after_discount, tva_rate, price_ttc,
                        current_pmp, safety_stock, initial_stock, current_stock, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    data.get("code", ""), data["name"], data.get("category_id"),
                    data.get("unit", "كلغ"), price_ht, discount_rate, discount_amount,
                    price_after_discount, tva_rate, price_ttc,
                    price_ttc, float(data.get("safety_stock", 0.0)),
                    initial_stock, initial_stock, int(data.get("is_active", 1))
                ))
                article_id = cur.lastrowid
                if apply_to_all_residences:
                    res_rows = conn.execute("SELECT id FROM residences").fetchall()
                    for r_row in res_rows:
                        cur_rid = r_row["id"]
                        conn.execute("""
                            INSERT OR REPLACE INTO residence_articles (
                                residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp,
                                price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            cur_rid, article_id,
                            initial_stock if cur_rid == r_id else 0.0,
                            initial_stock if cur_rid == r_id else 0.0,
                            float(data.get("safety_stock", 0.0)), price_ttc,
                            price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                        ))
                else:
                    conn.execute("""
                        INSERT OR REPLACE INTO residence_articles (
                            residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp,
                            price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        r_id, article_id, initial_stock, initial_stock,
                        float(data.get("safety_stock", 0.0)), price_ttc,
                        price_ht, discount_rate, discount_amount, price_after_discount, tva_rate, price_ttc
                    ))
                # الأرصدة الافتتاحية للمواد تحفظ حصراً في residence_articles و articles
                # ولا تدرج كحركة في stock_movements منعاً لتكرارها أو مضاعفة الرصيد في الأيام اللاحقة
                pass
            conn.commit()
            try:
                from core.cache_service import CacheService
                if apply_to_all_residences:
                    CacheService.invalidate_all()
                else:
                    CacheService.invalidate_articles(r_id)
            except Exception:
                pass

            if auto_recalculate:
                try:
                    self.recalculate_residence_costs_from_prices(r_id if not apply_to_all_residences else None)
                except Exception as ex_rc:
                    logger.warning(f"Notice recalculate_residence_costs_from_prices: {ex_rc}")

            # رفع التحديث إلى السحابة ورتل المزامنة فوراً لتحديث المديرية تلقائياً
            try:
                with self.db.get_connection() as conn:
                    cur = conn.execute("SELECT * FROM residence_articles WHERE residence_id = ?", (r_id,))
                    cols = [c[0] for c in cur.description] if cur.description else []
                    prices_list = [dict(zip(cols, r)) for r in cur.fetchall()]

                self._enqueue_sync(
                    "residence_prices",
                    "UPSERT",
                    f"prices_{r_id}_{article_id}",
                    {"residence_id": r_id, "residence_articles": prices_list},
                    residence_id=r_id
                )

                import threading
                def _async_push_price():
                    try:
                        from core.sync_service import SyncService
                        s_svc = SyncService(self.db)
                        s_svc.push_residence_prices(r_id)
                        s_svc.push_full_residence_data(r_id)
                    except Exception as ex_p:
                        logger.warning(f"Async push after save_article failed: {ex_p}")
                threading.Thread(target=_async_push_price, daemon=True).start()
            except Exception:
                pass

            return article_id

    def delete_article(self, article_id: int, residence_id: Optional[int] = None) -> Dict[str, Any]:
        """
        حذف مادة غذائية بأمان: إخفاؤها وحذفها مع الحفاظ التام على سلامة العمليات السابقة في الأرشيف
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            # التحقق من وجود حركات سابقة
            try:
                used_entry = conn.execute("SELECT COUNT(*) FROM entry_voucher_items WHERE article_id = ?", (article_id,)).fetchone()[0]
            except Exception:
                used_entry = 0
            try:
                used_exit = conn.execute("SELECT COUNT(*) FROM exit_voucher_items WHERE article_id = ?", (article_id,)).fetchone()[0]
            except Exception:
                used_exit = 0
            try:
                used_mv = conn.execute("SELECT COUNT(*) FROM stock_movements WHERE article_id = ?", (article_id,)).fetchone()[0]
            except Exception:
                used_mv = 0
            total_used = used_entry + used_exit + used_mv

            if total_used > 0:
                # المادة مستخدمة في عمليات سابقة -> تعطيل وإخفاء المادة لمنع ظهورها مستقبلاً دون إفساد الأرشيف
                conn.execute("UPDATE articles SET is_active = 0 WHERE id = ?", (article_id,))
                conn.execute("DELETE FROM residence_articles WHERE article_id = ? AND residence_id = ?", (article_id, r_id))
                conn.commit()
                msg = f"تم إخفاء وتعطيل المادة بنجاح من قائمة الأسعار (تم الحفاظ على {total_used} حركة سابقة مسجلة في الأرشيف)."
            else:
                # المادة جديدة ولم تسجل عليها أي حركة -> حذف فيزيائي نهائي كامل
                conn.execute("DELETE FROM residence_articles WHERE article_id = ?", (article_id,))
                conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
                conn.commit()
                msg = "تم حذف المادة الغذائية نهائياً بنجاح."

        try:
            from core.cache_service import CacheService
            CacheService.invalidate_all()
        except Exception:
            pass

        # مزامنة الحذف مع السحابة فوراً في خيط مستقل
        try:
            import threading
            def _async_push_del():
                try:
                    from core.sync_service import SyncService
                    s_svc = SyncService(self.db)
                    s_svc.push_residence_prices(r_id)
                    s_svc.push_full_residence_data(r_id)
                except Exception as ex_p:
                    logger.warning(f"Async push after delete_article failed: {ex_p}")
            threading.Thread(target=_async_push_del, daemon=True).start()
        except Exception:
            pass

        return {"success": True, "message": msg}

    # -------------------------------------------------------------
    # وصولات الدخول / التوريد والاستعارة (Entry Vouchers)
    # -------------------------------------------------------------
    def create_entry_voucher(self, voucher: Dict[str, Any], items: List[Dict[str, Any]]) -> int:
        """
        تسجيل وصل دخول بضاعة مع زيادة المخزون آلياً وتحديث PMP وسجل الحركات
        """
        total_amount = 0.0
        calculated_items = []
        for it in items:
            q = float(it["quantity"])
            p_ht = float(it.get("unit_price_ht", 0.0))
            tva = float(it.get("tva_rate", 0.0))
            p_ttc = float(it.get("unit_price_ttc", 0.0))
            if p_ttc <= 0 and p_ht > 0:
                p_ttc = p_ht * (1.0 + (tva / 100.0))
            item_tot = q * p_ttc
            total_amount += item_tot
            calculated_items.append({
                "article_id": it["article_id"],
                "quantity": q,
                "unit_price_ht": p_ht,
                "tva_rate": tva,
                "unit_price_ttc": p_ttc,
                "total_price": item_tot
            })

        voucher_type = voucher.get("voucher_type", "SUPPLIER") # SUPPLIER أو LOAN_IN
        v_date = voucher["date"]
        r_id = voucher.get("residence_id") or self.residence_id

        with self.db.get_connection() as conn:
            cur = conn.execute("""
                INSERT INTO entry_vouchers (
                    voucher_number, date, voucher_type, supplier_id,
                    source_residence, delivery_note_ref, total_amount, notes, residence_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                voucher.get("voucher_number", f"BE-{v_date}"),
                v_date, voucher_type, voucher.get("supplier_id"),
                voucher.get("source_residence", ""),
                voucher.get("delivery_note_ref", ""),
                total_amount, voucher.get("notes", ""),
                r_id
            ))
            voucher_id = cur.lastrowid

            for it in calculated_items:
                conn.execute("""
                    INSERT INTO entry_voucher_items (
                        voucher_id, article_id, quantity,
                        unit_price_ht, tva_rate, unit_price_ttc, total_price
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    voucher_id, it["article_id"], it["quantity"],
                    it["unit_price_ht"], it["tva_rate"], it["unit_price_ttc"], it["total_price"]
                ))

                # تحديث رصيد المادة والتكلفة المتوسطة PMP للإقامة
                art_cur = conn.execute("""
                    SELECT a.name, COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                           COALESCE(ra.current_stock, a.current_stock) as current_stock,
                           COALESCE(ra.current_pmp, a.current_pmp, a.price_ttc) as current_pmp
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (r_id, it["article_id"]))
                art_row = art_cur.fetchone()
                old_stock = art_row["current_stock"] if art_row else 0.0
                old_pmp = (art_row["current_pmp"] if art_row else 0.0) or (art_row["price_ttc"] if art_row else it["unit_price_ttc"])
                new_stock = old_stock + it["quantity"]

                # معادلة PMP:
                if new_stock > 0:
                    new_pmp = ((old_stock * old_pmp) + (it["quantity"] * it["unit_price_ttc"])) / new_stock
                else:
                    new_pmp = it["unit_price_ttc"]

                if r_id == 1:
                    conn.execute("""
                        UPDATE articles
                        SET current_stock = ?, current_pmp = ?
                        WHERE id = ?
                    """, (new_stock, new_pmp, it["article_id"]))

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock, current_pmp)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET
                        current_stock = excluded.current_stock,
                        current_pmp = excluded.current_pmp
                """, (r_id, it["article_id"], new_stock, new_pmp))

                # إضافة حركة إلى سجل المراجعة مع تحديد الإقامة
                m_type = "SUPPLY_IN" if voucher_type == "SUPPLIER" else "LOAN_IN"
                conn.execute("""
                    INSERT INTO stock_movements (
                        date, article_id, movement_type, voucher_id,
                        qty_in, qty_out, unit_price, total_value, balance_after, residence_id
                    ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """, (
                    v_date, it["article_id"], m_type, voucher_id,
                    it["quantity"], it["unit_price_ttc"], it["total_price"], new_stock, r_id
                ))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass
            from core.cache_service import CacheService
            CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            self._enqueue_sync("entry_voucher", "CREATE", voucher_id, {"voucher": voucher, "items": items})
            return voucher_id

    def get_entry_voucher_details(self, voucher_id: int) -> Dict[str, Any]:
        """جلب تفاصيل وصل الدخول وبنوده للاطلاع والرقابة والتتبع من طرف المديرية"""
        with self.db.get_connection() as conn:
            v_cur = conn.execute("""
                SELECT ev.*, s.name as supplier_name, r.name as residence_name
                FROM entry_vouchers ev
                LEFT JOIN suppliers s ON ev.supplier_id = s.id
                LEFT JOIN residences r ON ev.residence_id = r.id
                WHERE ev.id = ?
            """, (voucher_id,))
            v_row = v_cur.fetchone()
            if not v_row:
                return {}
            voucher_data = dict(v_row)

            items_cur = conn.execute("""
                SELECT evi.*, a.name as article_name, a.code as article_code, a.unit
                FROM entry_voucher_items evi
                JOIN articles a ON evi.article_id = a.id
                WHERE evi.voucher_id = ?
                ORDER BY evi.id ASC
            """, (voucher_id,))
            voucher_data["items"] = [dict(r) for r in items_cur.fetchall()]
            return voucher_data

    def get_next_voucher_number(self, voucher_kind: str = "ENTRY", year: Optional[int] = None) -> str:
        """
        توليد رقم تسلسلي تلقائي ومنظم للوصولات لمنع تكرار أو تداخل الأرقام
        (مثال: BE-2026-0001 أو BS-2026-0001)
        """
        target_year = year or (TimeService.today().year if TimeService else datetime.date.today().year)
        prefix = "BE" if voucher_kind.upper() == "ENTRY" else "BS"
        tbl = "entry_vouchers" if voucher_kind.upper() == "ENTRY" else "exit_vouchers"
        r_id = self.residence_id

        with self.db.get_connection() as conn:
            cur = conn.execute(f"""
                SELECT COUNT(*) FROM {tbl}
                WHERE (residence_id = ? OR residence_id IS NULL)
                  AND (date LIKE ? OR voucher_number LIKE ?)
            """, (r_id, f"{target_year}-%", f"{prefix}-{target_year}-%"))
            cnt = cur.fetchone()[0]
            next_num = cnt + 1
            return f"{prefix}-{target_year}-{next_num:04d}"

    # -------------------------------------------------------------
    # وصولات الإخراج والاستهلاك للمطبخ والإعارة (Exit Vouchers)
    # -------------------------------------------------------------
    def create_exit_voucher(self, voucher: Dict[str, Any], items: List[Dict[str, Any]]) -> int:
        """
        تسجيل وصل إخراج مع التحقق الصارم من توفر المخزون وخصم الكميات وحساب التكلفة
        """
        v_date = voucher["date"]
        voucher_type = voucher.get("voucher_type", "KITCHEN") # KITCHEN أو LOAN_OUT
        r_id = voucher.get("residence_id") or self.residence_id

        total_bf_cost = 0.0
        total_lu_cost = 0.0
        total_di_cost = 0.0
        total_voucher_cost = 0.0

        with self.db.get_connection() as conn:
            # 1. فحص كفاية المخزون أولاً لمنع الرصيد السالب بشكل قاطع
            check_stock_setting = self.db.get_setting("alert_on_negative_stock", "1") == "1"

            # تجميع الكميات الإجمالية لكل مادة لفحص كفاية المخزون تراكمياً
            req_by_art = {}
            for it in items:
                aid = it.get("article_id")
                if aid:
                    tot_req = float(it.get("qty_breakfast", 0.0) or 0.0) + float(it.get("qty_lunch", 0.0) or 0.0) + float(it.get("qty_dinner", 0.0) or 0.0) + float(it.get("qty_other", 0.0) or 0.0)
                    req_by_art[aid] = req_by_art.get(aid, 0.0) + tot_req

            validated_items = []
            for it in items:
                art_id = it["article_id"]
                art_cur = conn.execute("""
                    SELECT a.name, COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                           COALESCE(ra.current_stock, a.current_stock) as current_stock,
                           COALESCE(ra.current_pmp, a.current_pmp, a.price_ttc) as current_pmp
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (r_id, art_id))
                art_row = art_cur.fetchone()
                if not art_row:
                    continue

                q_bf = float(it.get("qty_breakfast", 0.0))
                q_lu = float(it.get("qty_lunch", 0.0))
                q_di = float(it.get("qty_dinner", 0.0))
                q_ot = float(it.get("qty_other", 0.0))
                tot_q = q_bf + q_lu + q_di + q_ot

                if tot_q <= 0:
                    continue

                avail = float(art_row["current_stock"] or 0.0)
                cumulative_q = req_by_art.get(art_id, tot_q)
                if not getattr(self, "_skip_enqueue", False) and check_stock_setting and cumulative_q > (avail + 1e-6):
                    raise InsufficientStockError(art_row["name"], cumulative_q, avail)

                # تحديد السعر المعتمد (تعاقدي أو PMP)
                cost_mode = self.db.get_setting("cost_calculation_mode", "FIXED")
                unit_price = art_row["current_pmp"] if (cost_mode == "PMP" and art_row["current_pmp"] > 0) else art_row["price_ttc"]

                bf_cost = q_bf * unit_price
                lu_cost = q_lu * unit_price
                di_cost = q_di * unit_price
                tot_item_cost = tot_q * unit_price

                total_bf_cost += bf_cost
                total_lu_cost += lu_cost
                total_di_cost += di_cost
                total_voucher_cost += tot_item_cost

                validated_items.append({
                    "article_id": art_id,
                    "name": art_row["name"],
                    "current_stock": avail,
                    "qty_breakfast": q_bf,
                    "qty_lunch": q_lu,
                    "qty_dinner": q_di,
                    "qty_other": q_ot,
                    "total_qty": tot_q,
                    "unit_price_ttc": unit_price,
                    "total_cost": tot_item_cost
                })

            # 2. إنشاء رأس الوصل
            cur = conn.execute("""
                INSERT INTO exit_vouchers (
                    voucher_number, date, voucher_type, destination_residence,
                    total_breakfast_cost, total_lunch_cost, total_dinner_cost,
                    total_amount, notes, residence_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                voucher.get("voucher_number", f"BS-{v_date}"),
                v_date, voucher_type, voucher.get("destination_residence", ""),
                total_bf_cost, total_lu_cost, total_di_cost,
                total_voucher_cost, voucher.get("notes", ""),
                r_id
            ))
            voucher_id = cur.lastrowid

            # 3. تسجيل البنود وتحديث المخزون وسجل الحركات
            for it in validated_items:
                conn.execute("""
                    INSERT INTO exit_voucher_items (
                        voucher_id, article_id, qty_breakfast, qty_lunch,
                        qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    voucher_id, it["article_id"], it["qty_breakfast"], it["qty_lunch"],
                    it["qty_dinner"], it["qty_other"], it["total_qty"],
                    it["unit_price_ttc"], it["total_cost"]
                ))

                new_stock = it["current_stock"] - it["total_qty"]
                if r_id == 1:
                    conn.execute("UPDATE articles SET current_stock = ? WHERE id = ?", (new_stock, it["article_id"]))

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET
                        current_stock = excluded.current_stock
                """, (r_id, it["article_id"], new_stock))

                m_type = "KITCHEN_OUT" if voucher_type == "KITCHEN" else "LOAN_OUT"
                conn.execute("""
                    INSERT INTO stock_movements (
                        date, article_id, movement_type, voucher_id,
                        qty_in, qty_out, unit_price, total_value, balance_after, residence_id
                    ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """, (
                    v_date, it["article_id"], m_type, voucher_id,
                    it["total_qty"], it["unit_price_ttc"], it["total_cost"], new_stock, r_id
                ))

            # 4. تحديث المصاريف اليومية في جدول متابعة الوجبات لهذا اليوم آلياً
            if voucher_type == "KITCHEN":
                conn.execute("""
                    INSERT INTO daily_meals_tracking (date, residence_id, daily_food_expense)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, date) DO UPDATE SET
                        daily_food_expense = daily_food_expense + excluded.daily_food_expense,
                        student_daily_cost = CASE
                            WHEN average_daily_meals > 0 THEN (daily_food_expense + excluded.daily_food_expense) / (average_daily_meals * 2)
                            ELSE 0
                        END
                """, (v_date, r_id, total_voucher_cost))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass
            from core.cache_service import CacheService
            CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            self._enqueue_sync("exit_voucher", "CREATE", voucher_id, {"voucher": voucher, "items": items})
            return voucher_id

    # -------------------------------------------------------------
    # تقارير وبطاقات المخزون (Inventory & Stock Cards)
    # -------------------------------------------------------------
    def get_stock_card(self, article_id: int, year: Optional[int] = None, month: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None, residence_id: Optional[int] = None) -> Dict[str, Any]:
        """
        توليد بطاقة المخزون الشهرية أو لفترة مخصصة لمادة معينة (مكافئ ورقة بطاقة مخزون)
        تعرض حركة الأيام مع تتبع الأرصدة التراكمية
        """
        if start_date and end_date:
            d_start = datetime.datetime.strptime(start_date, "%Y-%m-%d").date()
            d_end = datetime.datetime.strptime(end_date, "%Y-%m-%d").date()
            rep_year = int(year or d_start.year)
            rep_month = int(month or d_start.month)
        else:
            rep_year = int(year or (TimeService.today().year if TimeService else datetime.date.today().year))
            rep_month = int(month or (TimeService.today().month if TimeService else datetime.date.today().month))
            if rep_month in [1, 3, 5, 7, 8, 10, 12]:
                last_day = 31
            elif rep_month in [4, 6, 9, 11]:
                last_day = 30
            else:
                last_day = 29 if (rep_year % 4 == 0 and (rep_year % 100 != 0 or rep_year % 400 == 0)) else 28
            d_start = datetime.date(rep_year, rep_month, 1)
            d_end = datetime.date(rep_year, rep_month, last_day)

        start_date_str = d_start.isoformat()
        end_date_str = d_end.isoformat()

        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            art = conn.execute("""
                SELECT a.*,
                       COALESCE(ra.price_ht, a.price_ht) as price_ht,
                       COALESCE(ra.discount_rate, a.discount_rate) as discount_rate,
                       COALESCE(ra.discount_amount, a.discount_amount) as discount_amount,
                       COALESCE(ra.price_after_discount, a.price_after_discount) as price_after_discount,
                       COALESCE(ra.tva_rate, a.tva_rate) as tva_rate,
                       COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_stock, a.current_stock) as current_stock,
                       COALESCE(ra.safety_stock, a.safety_stock) as safety_stock,
                       COALESCE(ra.initial_stock, a.initial_stock) as initial_stock
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.id = ?
            """, (r_id, article_id)).fetchone()
            if not art:
                return {}

            init_base = float(art["initial_stock"] or 0.0)

            # حساب رصيد بداية الفترة
            prior_in = conn.execute("""
                SELECT COALESCE(SUM(qty_in), 0) FROM stock_movements
                WHERE article_id = ? AND date < ? AND residence_id = ? AND movement_type != 'INITIAL'
            """, (article_id, start_date_str, r_id)).fetchone()[0]
            prior_out = conn.execute("""
                SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements
                WHERE article_id = ? AND date < ? AND residence_id = ? AND movement_type != 'INITIAL'
            """, (article_id, start_date_str, r_id)).fetchone()[0]
            opening_stock = init_base + prior_in - prior_out

            # جلب تفاصيل حركات الفترة مقسمة بالأيام
            cur_sup = conn.execute("""
                SELECT ev.date, SUM(evi.quantity) as qty
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE evi.article_id = ? AND ev.voucher_type = 'SUPPLIER' AND ev.date BETWEEN ? AND ? AND ev.residence_id = ?
                GROUP BY ev.date
            """, (article_id, start_date_str, end_date_str, r_id))
            sup_by_date = {r["date"]: r["qty"] for r in cur_sup.fetchall()}

            cur_li = conn.execute("""
                SELECT ev.date, SUM(evi.quantity) as qty
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE evi.article_id = ? AND ev.voucher_type = 'LOAN_IN' AND ev.date BETWEEN ? AND ? AND ev.residence_id = ?
                GROUP BY ev.date
            """, (article_id, start_date_str, end_date_str, r_id))
            li_by_date = {r["date"]: r["qty"] for r in cur_li.fetchall()}

            cur_lo = conn.execute("""
                SELECT ev.date, SUM(evi.total_qty) as qty
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE evi.article_id = ? AND ev.voucher_type = 'LOAN_OUT' AND ev.date BETWEEN ? AND ? AND ev.residence_id = ?
                GROUP BY ev.date
            """, (article_id, start_date_str, end_date_str, r_id))
            lo_by_date = {r["date"]: r["qty"] for r in cur_lo.fetchall()}

            cur_k = conn.execute("""
                SELECT ev.date,
                       SUM(evi.qty_breakfast) as bf,
                       SUM(evi.qty_lunch) as lu,
                       SUM(evi.qty_dinner) as di
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE evi.article_id = ? AND ev.voucher_type = 'KITCHEN' AND ev.date BETWEEN ? AND ? AND ev.residence_id = ?
                GROUP BY ev.date
            """, (article_id, start_date_str, end_date_str, r_id))
            k_by_date = {r["date"]: {"bf": r["bf"], "lu": r["lu"], "di": r["di"]} for r in cur_k.fetchall()}

            cur_w = conn.execute("""
                SELECT date, SUM(quantity) as qty
                FROM daily_waste_records
                WHERE article_id = ? AND date BETWEEN ? AND ? AND residence_id = ?
                GROUP BY date
            """, (article_id, start_date_str, end_date_str, r_id))
            waste_by_date = {r["date"]: r["qty"] for r in cur_w.fetchall()}

            # بناء جدول الأيام مع تتبع الأرصدة
            running_stock = opening_stock
            daily_rows = []
            tot_sup = 0.0
            tot_li = 0.0
            tot_bf = 0.0
            tot_lu = 0.0
            tot_di = 0.0
            tot_lo = 0.0

            cur_d = d_start
            while cur_d <= d_end:
                d_str = cur_d.isoformat()
                d_day = cur_d.day
                sup = float(sup_by_date.get(d_str, 0.0))
                lin = float(li_by_date.get(d_str, 0.0))
                lout = float(lo_by_date.get(d_str, 0.0))
                k_data = k_by_date.get(d_str, {"bf": 0.0, "lu": 0.0, "di": 0.0})
                bf = float(k_data["bf"])
                lu = float(k_data["lu"])
                di = float(k_data["di"])
                waste = float(waste_by_date.get(d_str, 0.0))

                init_stock = running_stock
                fin_stock = (init_stock + sup + lin) - (bf + lu + di + lout + waste)
                running_stock = fin_stock

                tot_sup += sup
                tot_li += lin
                tot_bf += bf
                tot_lu += lu
                tot_di += di
                tot_lo += lout

                daily_rows.append({
                    "day": d_day,
                    "date": d_str,
                    "initial_stock": init_stock,
                    "supply_in": sup,
                    "loan_in": lin,
                    "bf_out": bf,
                    "lu_out": lu,
                    "di_out": di,
                    "loan_out": lout,
                    "waste": waste,
                    "kitchen_out": bf + lu + di,
                    "final_stock": fin_stock
                })
                cur_d += datetime.timedelta(days=1)

            return {
                "article": dict(art),
                "year": rep_year,
                "month": rep_month,
                "start_date": start_date_str,
                "end_date": end_date_str,
                "opening_stock": opening_stock,
                "closing_stock": running_stock,
                "totals": {
                    "supply_in": tot_sup,
                    "loan_in": tot_li,
                    "bf_out": tot_bf,
                    "lu_out": tot_lu,
                    "di_out": tot_di,
                    "loan_out": tot_lo,
                    "total_out": tot_bf + tot_lu + tot_di + tot_lo
                },
                "days": daily_rows
            }

    def get_monthly_inventory(self, year: Optional[int] = None, month: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None, residence_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        توليد بطاقة الجرد لجميع المواد (مكافئ ورقة جرد)
        يدعم العرض الشهري الافتراضي أو فترة مخصصة من تاريخ إلى تاريخ
        """
        if start_date and end_date:
            d_start = datetime.datetime.strptime(start_date, "%Y-%m-%d").date()
            d_end = datetime.datetime.strptime(end_date, "%Y-%m-%d").date()
        else:
            rep_year = int(year or (TimeService.today().year if TimeService else datetime.date.today().year))
            rep_month = int(month or (TimeService.today().month if TimeService else datetime.date.today().month))
            if rep_month in [1, 3, 5, 7, 8, 10, 12]: last_day = 31
            elif rep_month in [4, 6, 9, 11]: last_day = 30
            else: last_day = 29 if (rep_year % 4 == 0 and (rep_year % 100 != 0 or rep_year % 400 == 0)) else 28
            d_start = datetime.date(rep_year, rep_month, 1)
            d_end = datetime.date(rep_year, rep_month, last_day)

        start_date_str = d_start.isoformat()
        end_date_str = d_end.isoformat()

        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            articles = conn.execute("""
                SELECT a.id, a.code, a.name, a.unit, a.category_id,
                       COALESCE(ra.price_ht, a.price_ht) as price_ht,
                       COALESCE(ra.discount_rate, a.discount_rate) as discount_rate,
                       COALESCE(ra.discount_amount, a.discount_amount) as discount_amount,
                       COALESCE(ra.price_after_discount, a.price_after_discount) as price_after_discount,
                       COALESCE(ra.tva_rate, a.tva_rate) as tva_rate,
                       COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_stock, a.current_stock) as current_stock,
                       COALESCE(ra.safety_stock, a.safety_stock) as safety_stock,
                       COALESCE(ra.initial_stock, a.initial_stock) as initial_stock
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.is_active = 1
                ORDER BY a.id ASC
            """, (r_id,)).fetchall()

            init_stocks = {
                r["id"]: float(r["initial_stock"] or 0.0)
                for r in articles
            }

            # 1. تجميع كل حركات ما قبل هذه الفترة لجميع المواد
            prior_moves = {
                r["article_id"]: (r["tot_in"] - r["tot_out"])
                for r in conn.execute("""
                    SELECT article_id,
                           COALESCE(SUM(qty_in), 0) as tot_in,
                           COALESCE(SUM(qty_out), 0) as tot_out
                    FROM stock_movements
                    WHERE date < ? AND residence_id = ? AND movement_type != 'INITIAL'
                    GROUP BY article_id
                """, (start_date_str, r_id)).fetchall()
            }

            # 2. تجميع كل حركات الفترة لجميع المواد
            period_moves = {
                r["article_id"]: r
                for r in conn.execute("""
                    SELECT
                        article_id,
                        COALESCE(SUM(CASE WHEN movement_type = 'SUPPLY_IN' THEN qty_in ELSE 0 END), 0) as sup_qty,
                        COALESCE(SUM(CASE WHEN movement_type = 'LOAN_IN' THEN qty_in ELSE 0 END), 0) as loan_in_qty,
                        COALESCE(SUM(CASE WHEN movement_type IN ('KITCHEN_OUT', 'BREAKFAST_OUT', 'LUNCH_OUT', 'DINNER_OUT') THEN qty_out ELSE 0 END), 0) as cons_qty,
                        COALESCE(SUM(CASE WHEN movement_type = 'LOAN_OUT' THEN qty_out ELSE 0 END), 0) as loan_out_qty,
                        COALESCE(SUM(CASE WHEN movement_type = 'WASTE_OUT' THEN qty_out ELSE 0 END), 0) as waste_qty
                    FROM stock_movements
                    WHERE date BETWEEN ? AND ? AND residence_id = ?
                    GROUP BY article_id
                """, (start_date_str, end_date_str, r_id)).fetchall()
            }

            inventory_rows = []
            for art in articles:
                art_id = art["id"]
                p_ttc = art["price_ttc"]

                init_base = init_stocks.get(art_id, 0.0)
                init_qty = init_base + prior_moves.get(art_id, 0.0)
                m_row = period_moves.get(art_id)
                sup_qty = m_row["sup_qty"] if m_row else 0.0
                loan_in_qty = m_row["loan_in_qty"] if m_row else 0.0
                cons_qty = m_row["cons_qty"] if m_row else 0.0
                loan_out_qty = m_row["loan_out_qty"] if m_row else 0.0
                waste_qty = m_row["waste_qty"] if m_row else 0.0

                final_qty = (init_qty + sup_qty + loan_in_qty) - (cons_qty + loan_out_qty + waste_qty)

                p_ttc = round(float(p_ttc or 0.0), 2)
                inventory_rows.append({
                    "article_id": art_id,
                    "code": art["code"],
                    "name": art["name"],
                    "unit": art["unit"],
                    "price_ttc": p_ttc,
                    "initial_qty": init_qty,
                    "initial_val": round(init_qty * p_ttc, 2),
                    "supply_qty": sup_qty,
                    "supply_val": round(sup_qty * p_ttc, 2),
                    "loan_in_qty": loan_in_qty,
                    "loan_in_val": round(loan_in_qty * p_ttc, 2),
                    "cons_qty": cons_qty,
                    "cons_val": round(cons_qty * p_ttc, 2),
                    "loan_out_qty": loan_out_qty,
                    "loan_out_val": round(loan_out_qty * p_ttc, 2),
                    "waste_qty": waste_qty,
                    "waste_val": round(waste_qty * p_ttc, 2),
                    "final_qty": final_qty,
                    "final_val": round(final_qty * p_ttc, 2)
                })

            return inventory_rows

    def get_low_stock_articles(self, residence_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """المواد التي اقترب مخزونها من الحد الأدنى أو نفدت للتنبيه الفوري للإقامة المحددة"""
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            cur = conn.execute("""
                SELECT a.id, a.code, a.name, a.category_id, a.unit,
                       COALESCE(ra.price_ht, a.price_ht) as price_ht,
                       COALESCE(ra.discount_rate, a.discount_rate) as discount_rate,
                       COALESCE(ra.discount_amount, a.discount_amount) as discount_amount,
                       COALESCE(ra.price_after_discount, a.price_after_discount) as price_after_discount,
                       COALESCE(ra.tva_rate, a.tva_rate) as tva_rate,
                       COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_pmp, a.current_pmp, a.price_ttc) as current_pmp,
                       COALESCE(ra.safety_stock, a.safety_stock, 0.0) as safety_stock,
                       COALESCE(ra.initial_stock, a.initial_stock, 0.0) as initial_stock,
                       COALESCE(ra.current_stock, a.current_stock, 0.0) as current_stock,
                       a.is_active, c.name as category_name
                FROM articles a
                LEFT JOIN categories c ON a.category_id = c.id
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.is_active = 1 AND COALESCE(ra.current_stock, a.current_stock, 0.0) <= COALESCE(ra.safety_stock, a.safety_stock, 0.0)
                ORDER BY COALESCE(ra.current_stock, a.current_stock, 0.0) ASC
            """, (r_id,))
            return [dict(r) for r in cur.fetchall()]

    def get_dashboard_kpis(self, residence_id: Optional[int] = None) -> Dict[str, Any]:
        """إحصائيات لوحة التحكم السريعة للإقامة المحددة"""
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            # 1. عدد المواد النشطة التابعة للإقامة (أو بالدليل العام)
            res_arts_count = conn.execute("""
                SELECT COUNT(DISTINCT a.id)
                FROM articles a
                JOIN residence_articles ra ON a.id = ra.article_id
                WHERE ra.residence_id = ? AND a.is_active = 1
            """, (r_id,)).fetchone()
            tot_articles = res_arts_count[0] if (res_arts_count and res_arts_count[0] > 0) else conn.execute("SELECT COUNT(*) FROM articles WHERE is_active = 1").fetchone()[0]

            # 2. القيمة الإجمالية للمخزون للإقامة المحددة
            tot_val_row = conn.execute("""
                SELECT SUM(COALESCE(ra.current_stock, a.current_stock, 0.0) * COALESCE(ra.price_ttc, a.price_ttc))
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.is_active = 1
            """, (r_id,)).fetchone()
            tot_val = max(0.0, float(tot_val_row[0])) if (tot_val_row and tot_val_row[0] is not None) else 0.0

            # 3. عدد المواد التي اقترب مخزونها من الحد الأدنى أو نفدت للإقامة المحددة
            low_stock_row = conn.execute("""
                SELECT COUNT(*)
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE a.is_active = 1 AND COALESCE(ra.current_stock, a.current_stock, 0.0) <= COALESCE(ra.safety_stock, a.safety_stock, 0.0)
            """, (r_id,)).fetchone()
            low_stock_count = low_stock_row[0] if (low_stock_row and low_stock_row[0] is not None) else 0

            # 4. مصاريف إطعام اليوم الحالي للإقامة المحددة
            today_str = TimeService.today_str() if TimeService else datetime.date.today().isoformat()
            today_expense = conn.execute("""
                SELECT COALESCE(daily_food_expense, 0)
                FROM daily_meals_tracking
                WHERE date = ? AND residence_id = ?
            """, (today_str, r_id)).fetchone()
            today_exp_val = float(today_expense[0]) if (today_expense and today_expense[0] is not None) else 0.0

            # في حال لم تسجل ورقة الوجبات بعد، جلب مجموع وصولات الخروج لليوم الحالي
            if today_exp_val == 0.0:
                v_exp = conn.execute("""
                    SELECT COALESCE(SUM(total_amount), 0)
                    FROM exit_vouchers
                    WHERE date = ? AND residence_id = ? AND voucher_type = 'DAILY_CONSUMPTION'
                """, (today_str, r_id)).fetchone()
                if v_exp and v_exp[0]:
                    today_exp_val = float(v_exp[0])

            return {
                "total_articles": tot_articles,
                "total_stock_value": tot_val,
                "low_stock_alerts": low_stock_count,
                "today_expense": today_exp_val
            }

    # -------------------------------------------------------------
    # 7. ورقة اليوم الواحد المتكاملة (Sheets 01-31 في Excel)
    # -------------------------------------------------------------
    def get_daily_sheet_data(self, date_str: str, residence_id: Optional[int] = None) -> Dict[str, Any]:
        """جلب جميع بيانات ورقة اليوم: المواد، المخزون، الحركات، التذاكر، وقائمة الطعام"""
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            # 1. قائمة كل المواد الخاصة بهذه الإقامة
            articles = conn.execute("""
                SELECT a.id, a.code, a.name, a.unit, COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_stock, a.current_stock) as current_stock,
                       COALESCE(ra.initial_stock, a.initial_stock) as initial_stock
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE (a.is_active = 1
                   OR a.id IN (
                       SELECT evi.article_id FROM exit_voucher_items evi
                       JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                       WHERE ev.date = ? AND ev.residence_id = ?
                   )
                   OR a.id IN (
                       SELECT eni.article_id FROM entry_voucher_items eni
                       JOIN entry_vouchers ev ON eni.voucher_id = ev.id
                       WHERE ev.date = ? AND ev.residence_id = ?
                   )
                   OR COALESCE(ra.current_stock, a.current_stock) != 0
                   OR COALESCE(ra.initial_stock, a.initial_stock) > 0
                )
                ORDER BY a.id ASC
            """, (r_id, date_str, r_id, date_str, r_id)).fetchall()

            # 2. الحركات المسجلة في هذا اليوم
            # خروج المطبخ (فطور، غداء، عشاء)
            kitchen_items = {}
            k_cur = conn.execute("""
                SELECT evi.article_id, evi.qty_breakfast, evi.qty_lunch, evi.qty_dinner, evi.qty_other, evi.unit_price_ttc
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'KITCHEN' AND ev.residence_id = ?
            """, (date_str, r_id))
            for r in k_cur.fetchall():
                kitchen_items[r["article_id"]] = {
                    "bf": r["qty_breakfast"], "lu": r["qty_lunch"],
                    "di": r["qty_dinner"], "other": r["qty_other"],
                    "unit_price_ttc": r["unit_price_ttc"]
                }

            # إعارة خارجية (LOAN_OUT)
            loan_out_items = {}
            lo_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.total_qty) as total_lo
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'LOAN_OUT' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id))
            for r in lo_cur.fetchall():
                loan_out_items[r["article_id"]] = r["total_lo"]

            # توريد اليوم (SUPPLY)
            supply_items = {}
            sup_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.quantity) as total_sup
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type IN ('SUPPLIER', 'SUPPLY') AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id))
            for r in sup_cur.fetchall():
                supply_items[r["article_id"]] = r["total_sup"]

            # استعارة اليوم (LOAN_IN)
            loan_in_items = {}
            li_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.quantity) as total_li
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'LOAN_IN' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id))
            for r in li_cur.fetchall():
                loan_in_items[r["article_id"]] = r["total_li"]

            # إتلاف اليوم (WASTE)
            waste_items = {}
            waste_meta = {}
            w_cur = conn.execute("""
                SELECT article_id, SUM(quantity) as total_waste, MAX(reason) as reason, MAX(notes) as notes
                FROM daily_waste_records
                WHERE date = ? AND residence_id = ?
                GROUP BY article_id
            """, (date_str, r_id))
            for r in w_cur.fetchall():
                art_w_id = r["article_id"]
                waste_items[art_w_id] = float(r["total_waste"] or 0.0)
                waste_meta[art_w_id] = {"reason": r["reason"] or "تالف", "notes": r["notes"] or ""}

            # حساب مخزون بداية هذا اليوم دفعة واحدة لجميع المواد
            prior_moves = {
                r["article_id"]: (r["tot_in"] - r["tot_out"])
                for r in conn.execute("""
                    SELECT article_id,
                           COALESCE(SUM(qty_in), 0) as tot_in,
                           COALESCE(SUM(qty_out), 0) as tot_out
                    FROM stock_movements
                    WHERE date < ? AND residence_id = ? AND movement_type != 'INITIAL'
                    GROUP BY article_id
                """, (date_str, r_id)).fetchall()
            }

            articles_rows = []
            tot_bf_expense = 0.0
            tot_lu_expense = 0.0
            tot_di_expense = 0.0

            for a in articles:
                art_id = a["id"]
                p_ttc = a["price_ttc"]

                init_base = a["initial_stock"] or 0.0
                initial_day_stock = init_base + prior_moves.get(art_id, 0.0)

                sup_qty = supply_items.get(art_id, 0.0)

                li_qty = loan_in_items.get(art_id, 0.0)

                k_info = kitchen_items.get(art_id, {"bf": 0.0, "lu": 0.0, "di": 0.0, "other": 0.0, "unit_price_ttc": None})
                bf_qty = k_info["bf"]
                lu_qty = k_info["lu"]
                di_qty = k_info["di"]
                lo_qty = loan_out_items.get(art_id, 0.0) + k_info["other"]
                waste_qty = waste_items.get(art_id, 0.0)

                final_day_stock = initial_day_stock + sup_qty + li_qty - (bf_qty + lu_qty + di_qty + lo_qty + waste_qty)

                eff_price = round(float(p_ttc or 0.0), 2)

                cost_bf = round(bf_qty * eff_price, 2)
                cost_lu = round(lu_qty * eff_price, 2)
                cost_di = round(di_qty * eff_price, 2)
                tot_expense_row = round(cost_bf + cost_lu + cost_di, 2)

                tot_bf_expense = round(tot_bf_expense + cost_bf, 2)
                tot_lu_expense = round(tot_lu_expense + cost_lu, 2)
                tot_di_expense = round(tot_di_expense + cost_di, 2)

                articles_rows.append({
                    "id": art_id,
                    "code": a["code"] or "",
                    "name": a["name"],
                    "unit": a["unit"],
                    "price_ttc": eff_price,
                    "initial_stock": initial_day_stock,
                    "supply_qty": sup_qty,
                    "loan_in_qty": li_qty,
                    "bf_qty": bf_qty,
                    "lu_qty": lu_qty,
                    "di_qty": di_qty,
                    "loan_out_qty": lo_qty,
                    "waste_qty": waste_qty,
                    "waste_reason": waste_meta.get(art_id, {}).get("reason", "تالف"),
                    "waste_notes": waste_meta.get(art_id, {}).get("notes", ""),
                    "final_stock": final_day_stock,
                    "cost_bf": cost_bf,
                    "cost_lu": cost_lu,
                    "cost_di": cost_di,
                    "total_expense": tot_expense_row
                })

            grand_total_expense = round(tot_bf_expense + tot_lu_expense + tot_di_expense, 2)

            # 3. إحصائيات التذاكر وقائمة الطعام
            meal_cur = conn.execute("SELECT * FROM daily_meals_tracking WHERE date = ? AND residence_id = ?", (date_str, r_id))
            meal_row = meal_cur.fetchone()
            if meal_row:
                meal_data = dict(meal_row)
                raw_avg = meal_data.get("average_daily_meals", 0.0)
                if raw_avg > 0:
                    meal_data["average_daily_meals"] = float(raw_avg)
            else:
                meal_data = {
                "date": date_str,
                "residence_id": r_id,
                "bf_students": 0, "bf_staff": 0, "bf_professors": 0, "bf_guests": 0, "bf_free": 0, "bf_total": 0,
                "lu_students": 0, "lu_staff": 0, "lu_professors": 0, "lu_guests": 0, "lu_free": 0, "lu_total": 0,
                "di_students": 0, "di_staff": 0, "di_professors": 0, "di_guests": 0, "di_free": 0, "di_total": 0,
                "average_daily_meals": 0.0,
                "daily_food_expense": grand_total_expense,
                "student_daily_cost": 0.0,
                "menu_breakfast": "", "menu_lunch": "", "menu_dinner": "",
                "notes": ""
            }
            if "notes" not in meal_data or meal_data["notes"] is None:
                meal_data["notes"] = ""

            ev_row = conn.execute("""
                SELECT total_breakfast_cost, total_lunch_cost, total_dinner_cost, total_amount
                FROM exit_vouchers
                WHERE date = ? AND voucher_type = 'KITCHEN' AND residence_id = ?
            """, (date_str, r_id)).fetchone()
            if ev_row and float(ev_row["total_amount"] or 0) > 0:
                if grand_total_expense == 0:
                    tot_bf_expense = float(ev_row["total_breakfast_cost"] or 0.0)
                    tot_lu_expense = float(ev_row["total_lunch_cost"] or 0.0)
                    tot_di_expense = float(ev_row["total_dinner_cost"] or 0.0)
                    grand_total_expense = float(ev_row["total_amount"] or (tot_bf_expense + tot_lu_expense + tot_di_expense))
            elif grand_total_expense == 0 and meal_data.get("daily_food_expense", 0) > 0:
                tot_bf_expense = float(meal_data.get("bf_expense") or 0.0)
                tot_lu_expense = float(meal_data.get("lu_expense") or 0.0)
                tot_di_expense = float(meal_data.get("di_expense") or 0.0)
                grand_total_expense = float(meal_data.get("daily_food_expense") or (tot_bf_expense + tot_lu_expense + tot_di_expense))

            return {
                "date": date_str,
                "residence_id": r_id,
                "articles": articles_rows,
                "tot_bf_expense": tot_bf_expense,
                "tot_lu_expense": tot_lu_expense,
                "tot_di_expense": tot_di_expense,
                "grand_total_expense": grand_total_expense,
                "meals": meal_data
            }

    def get_latest_active_date(self, residence_id: Optional[int] = None) -> Optional[str]:
        """
        الحصول على آخر تاريخ مسجل به بيانات استهلاك (خروج مطبخ) أو تتبع تذاكر الوجبات أو حركات مخزون للإقامة.
        يضمن التحويل التلقائي للتواريخ المسجلة حتى لا يفتح البرنامج على شاشة فارغة.
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            cur = conn.execute("""
                SELECT MAX(d) FROM (
                    SELECT MAX(date) as d FROM exit_vouchers WHERE residence_id = ? AND voucher_type = 'KITCHEN'
                    UNION
                    SELECT MAX(date) as d FROM daily_meals_tracking WHERE residence_id = ? AND (bf_total > 0 OR lu_total > 0 OR di_total > 0)
                    UNION
                    SELECT MAX(date) as d FROM entry_vouchers WHERE residence_id = ?
                    UNION
                    SELECT MAX(date) as d FROM stock_movements WHERE residence_id = ?
                )
            """, (r_id, r_id, r_id, r_id))
            row = cur.fetchone()
            if row and row[0]:
                return str(row[0])
            return None

    def get_active_dates_in_month(self, year_month: str, residence_id: Optional[int] = None) -> List[str]:
        """
        جلب قائمة التواريخ النشطة (التي تحتوي على حركات استهلاك مطبخ أو تذاكر وجبات) في شهر محدد.
        تُستخدم لتلوين أزرار الأيام (01 إلى 31) بالأخضر لتمييز الأيام المسجلة فورياً.
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            cur = conn.execute("""
                SELECT DISTINCT date FROM exit_vouchers 
                WHERE residence_id = ? AND voucher_type = 'KITCHEN' AND strftime('%Y-%m', date) = ?
                UNION
                SELECT DISTINCT date FROM daily_meals_tracking
                WHERE residence_id = ? AND (bf_total > 0 OR lu_total > 0 OR di_total > 0) AND strftime('%Y-%m', date) = ?
                ORDER BY date ASC
            """, (r_id, year_month, r_id, year_month))
            return [str(r[0]) for r in cur.fetchall() if r[0]]

    def get_available_months_with_data(self, residence_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        جلب قائمة الأشهر المتاحة التي تحتوي على بيانات استهلاك أو تذاكر مسجلة للإقامة،
        مع إحصائية عدد الأيام المسجلة في كل شهر.
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            cur = conn.execute("""
                SELECT strftime('%Y-%m', date) as ym, COUNT(DISTINCT date) as cnt
                FROM (
                    SELECT date FROM exit_vouchers WHERE residence_id = ? AND voucher_type = 'KITCHEN'
                    UNION
                    SELECT date FROM daily_meals_tracking WHERE residence_id = ? AND (bf_total > 0 OR lu_total > 0 OR di_total > 0)
                )
                WHERE ym IS NOT NULL
                GROUP BY ym
                ORDER BY ym DESC
            """, (r_id, r_id))
            months = []
            arabic_months = {
                "01": "جانفي", "02": "فيفري", "03": "مارس", "04": "أفريل",
                "05": "ماي", "06": "جوان", "07": "جويلية", "08": "أوت",
                "09": "سبتمبر", "10": "أكتوبر", "11": "نوفمبر", "12": "ديسمبر"
            }
            for r in cur.fetchall():
                ym = r["ym"]
                cnt = r["cnt"]
                parts = ym.split("-")
                if len(parts) == 2:
                    y, m = parts
                    m_name = arabic_months.get(m, m)
                    label = f"{m_name} {y} ({cnt} يوماً مسجلاً)"
                    months.append({"ym": ym, "year": int(y), "month": int(m), "label": label, "count": cnt})
            return months

    def save_daily_sheet_full(self, date_str: str, articles_input: List[Dict[str, Any]], tickets_input: Optional[Dict[str, Any]] = None, menu_input: Optional[Dict[str, str]] = None, residence_id: Optional[int] = None, notes: Optional[str] = None) -> None:
        """حفظ ورقة اليوم بالكامل: الاستهلاك، التوريد، التذاكر، وتحديث الأرصدة دفعة واحدة"""
        r_id = residence_id or self.residence_id

        # 0. التحقق الصارم من كفاية المخزون ومنع الرصيد السالب بشكل قاطع
        for it in articles_input:
            init = float(it.get("initial_stock", 0.0) or 0.0)
            sup = float(it.get("supply_qty", 0.0) or 0.0)
            li = float(it.get("loan_in_qty", 0.0) or 0.0)
            avail = init + sup + li

            bf = float(it.get("bf_qty", 0.0) or 0.0)
            lu = float(it.get("lu_qty", 0.0) or 0.0)
            di = float(it.get("di_qty", 0.0) or 0.0)
            lo = float(it.get("loan_out_qty", 0.0) or 0.0)
            waste = float(it.get("waste_qty", 0.0) or 0.0)
            tot_out = bf + lu + di + lo + waste

            if tot_out > 1e-6 and tot_out > (avail + 1e-6):
                art_name = it.get("name", f"المادة #{it.get('id')}")
                raise InsufficientStockError(art_name, tot_out, max(0.0, avail))

        with self.db.get_connection() as conn:
            # 1. معالجة خروج المطبخ (KITCHEN)
            kitchen_items = [it for it in articles_input if (it.get("bf_qty", 0) > 0 or it.get("lu_qty", 0) > 0 or it.get("di_qty", 0) > 0)]

            # حذف وصولات الاستهلاك السابقة لهذا اليوم لإعادة بنائها بدقة مع تطهير أي حركات يتيمة لنفس اليوم
            old_ev = conn.execute("SELECT id FROM exit_vouchers WHERE date = ? AND voucher_type = 'KITCHEN' AND residence_id = ?", (date_str, r_id)).fetchall()
            for r in old_ev:
                conn.execute("DELETE FROM exit_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM exit_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type IN ('BREAKFAST_OUT', 'LUNCH_OUT', 'DINNER_OUT', 'KITCHEN_OUT') AND residence_id = ?", (r["id"], r_id))
            conn.execute("""
                DELETE FROM stock_movements
                WHERE residence_id = ? AND date = ?
                  AND movement_type IN ('BREAKFAST_OUT', 'LUNCH_OUT', 'DINNER_OUT', 'KITCHEN_OUT')
            """, (r_id, date_str))

            if kitchen_items:
                tot_bf = round(sum(round(float(it.get("bf_qty", 0.0) or 0.0) * round(float(it.get("price_ttc", 0.0) or 0.0), 2), 2) for it in kitchen_items), 2)
                tot_lu = round(sum(round(float(it.get("lu_qty", 0.0) or 0.0) * round(float(it.get("price_ttc", 0.0) or 0.0), 2), 2) for it in kitchen_items), 2)
                tot_di = round(sum(round(float(it.get("di_qty", 0.0) or 0.0) * round(float(it.get("price_ttc", 0.0) or 0.0), 2), 2) for it in kitchen_items), 2)
                tot_k = round(tot_bf + tot_lu + tot_di, 2)

                v_num = f"BS-{r_id}-{date_str}-KITCHEN"
                cur = conn.execute("""
                    INSERT INTO exit_vouchers (
                        voucher_number, date, voucher_type, residence_id,
                        total_breakfast_cost, total_lunch_cost, total_dinner_cost, total_amount, notes
                    ) VALUES (?, ?, 'KITCHEN', ?, ?, ?, ?, ?, 'استهلاك ورقة اليوم')
                """, (v_num, date_str, r_id, tot_bf, tot_lu, tot_di, tot_k))
                voucher_id = cur.lastrowid

                for it in kitchen_items:
                    bf = float(it.get("bf_qty", 0))
                    lu = float(it.get("lu_qty", 0))
                    di = float(it.get("di_qty", 0))
                    t_qty = bf + lu + di
                    p = round(float(it.get("price_ttc", 0.0) or 0.0), 2)
                    c_bf = round(bf * p, 2)
                    c_lu = round(lu * p, 2)
                    c_di = round(di * p, 2)
                    t_cost = round(c_bf + c_lu + c_di, 2)

                    conn.execute("""
                        INSERT INTO exit_voucher_items (
                            voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other,
                            total_qty, unit_price_ttc, total_cost
                        ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """, (voucher_id, it["id"], bf, lu, di, t_qty, p, t_cost))

                    if bf > 0:
                        conn.execute("""
                            INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                            VALUES (?, ?, 'BREAKFAST_OUT', ?, ?, 0, ?, ?, ?, 0)
                        """, (date_str, it["id"], voucher_id, r_id, bf, p, bf * p))
                    if lu > 0:
                        conn.execute("""
                            INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                            VALUES (?, ?, 'LUNCH_OUT', ?, ?, 0, ?, ?, ?, 0)
                        """, (date_str, it["id"], voucher_id, r_id, lu, p, lu * p))
                    if di > 0:
                        conn.execute("""
                            INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                            VALUES (?, ?, 'DINNER_OUT', ?, ?, 0, ?, ?, ?, 0)
                        """, (date_str, it["id"], voucher_id, r_id, di, p, di * p))

            # 2. معالجة الاستعارة (LOAN_IN) المسجلة يدوياً في ورقة اليوم
            loan_in_items = [it for it in articles_input if it.get("loan_in_qty", 0) > 0]
            old_li = conn.execute("""
                SELECT id FROM entry_vouchers
                WHERE date = ? AND voucher_type = 'LOAN_IN' AND residence_id = ?
                  AND (delivery_note_ref = 'AUTO-DAILY'
                       OR voucher_number LIKE 'BE-%-LOAN-IN%'
                       OR notes LIKE '%استعارة ورقة اليوم%')
            """, (date_str, r_id)).fetchall()

            for r in old_li:
                conn.execute("DELETE FROM entry_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM entry_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'LOAN_IN' AND residence_id = ?", (r["id"], r_id))
            conn.execute("""
                DELETE FROM stock_movements
                WHERE residence_id = ? AND date = ? AND movement_type = 'LOAN_IN'
                  AND (voucher_id IS NULL OR voucher_id NOT IN (
                      SELECT id FROM entry_vouchers WHERE residence_id = ? AND date = ? AND voucher_type = 'LOAN_IN'
                  ))
            """, (r_id, date_str, r_id, date_str))

            if loan_in_items:
                tot_li = sum(float(it.get("loan_in_qty", 0)) * float(it["price_ttc"]) for it in loan_in_items)
                cur = conn.execute("""
                    INSERT INTO entry_vouchers (voucher_number, date, voucher_type, residence_id, delivery_note_ref, total_amount, notes)
                    VALUES (?, ?, 'LOAN_IN', ?, 'AUTO-DAILY', ?, 'استعارة ورقة اليوم')
                """, (f"BE-{r_id}-{date_str}-LOAN-IN", date_str, r_id, tot_li))
                li_id = cur.lastrowid
                for it in loan_in_items:
                    q = float(it["loan_in_qty"])
                    p = float(it["price_ttc"])
                    conn.execute("""
                        INSERT INTO entry_voucher_items (voucher_id, article_id, quantity, unit_price_ttc, total_price)
                        VALUES (?, ?, ?, ?, ?)
                    """, (li_id, it["id"], q, p, q * p))
                    conn.execute("""
                        INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, 'LOAN_IN', ?, ?, ?, 0, ?, ?, 0)
                    """, (date_str, it["id"], li_id, r_id, q, p, q * p))

            # 2.2 معالجة الإعارة (LOAN_OUT) المسجلة يدوياً في ورقة اليوم
            loan_out_items = [it for it in articles_input if it.get("loan_out_qty", 0) > 0]
            old_lo = conn.execute("""
                SELECT id FROM exit_vouchers
                WHERE date = ? AND voucher_type = 'LOAN_OUT' AND residence_id = ?
                  AND (voucher_number LIKE 'BS-%-LOAN-OUT%'
                       OR notes LIKE '%إعارة ورقة اليوم%')
            """, (date_str, r_id)).fetchall()

            for r in old_lo:
                conn.execute("DELETE FROM exit_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM exit_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'LOAN_OUT' AND residence_id = ?", (r["id"], r_id))
            conn.execute("""
                DELETE FROM stock_movements
                WHERE residence_id = ? AND date = ? AND movement_type = 'LOAN_OUT'
                  AND (voucher_id IS NULL OR voucher_id NOT IN (
                      SELECT id FROM exit_vouchers WHERE residence_id = ? AND date = ? AND voucher_type = 'LOAN_OUT'
                  ))
            """, (r_id, date_str, r_id, date_str))

            if loan_out_items:
                tot_lo = sum(float(it.get("loan_out_qty", 0)) * float(it["price_ttc"]) for it in loan_out_items)
                cur = conn.execute("""
                    INSERT INTO exit_vouchers (voucher_number, date, voucher_type, residence_id, total_amount, notes)
                    VALUES (?, ?, 'LOAN_OUT', ?, ?, 'إعارة ورقة اليوم')
                """, (f"BS-{r_id}-{date_str}-LOAN-OUT", date_str, r_id, tot_lo))
                lo_id = cur.lastrowid
                for it in loan_out_items:
                    q = float(it["loan_out_qty"])
                    p = float(it["price_ttc"])
                    conn.execute("""
                        INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost)
                        VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?)
                    """, (lo_id, it["id"], q, q, p, q * p))
                    conn.execute("""
                        INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, 'LOAN_OUT', ?, ?, 0, ?, ?, ?, 0)
                    """, (date_str, it["id"], lo_id, r_id, q, p, q * p))

            # 2.3 معالجة الإتلاف (WASTE) المسجل في ورقة اليوم
            waste_items_input = [it for it in articles_input if it.get("waste_qty", 0) > 0]
            old_waste = conn.execute("""
                SELECT id FROM exit_vouchers
                WHERE date = ? AND voucher_type = 'WASTE' AND residence_id = ?
            """, (date_str, r_id)).fetchall()

            for r in old_waste:
                conn.execute("DELETE FROM exit_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM exit_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'WASTE_OUT' AND residence_id = ?", (r["id"], r_id))
            conn.execute("DELETE FROM stock_movements WHERE residence_id = ? AND date = ? AND movement_type = 'WASTE_OUT'", (r_id, date_str))

            prev_waste_recs = {
                r["article_id"]: (r["reason"], r["notes"])
                for r in conn.execute("SELECT article_id, reason, notes FROM daily_waste_records WHERE date = ? AND residence_id = ?", (date_str, r_id)).fetchall()
            }
            conn.execute("DELETE FROM daily_waste_records WHERE date = ? AND residence_id = ?", (date_str, r_id))

            if waste_items_input:
                tot_waste_val = sum(float(it.get("waste_qty", 0)) * float(it.get("price_ttc", 0.0) or 0.0) for it in waste_items_input)
                cur = conn.execute("""
                    INSERT INTO exit_vouchers (voucher_number, date, voucher_type, residence_id, total_amount, notes)
                    VALUES (?, ?, 'WASTE', ?, ?, 'إتلاف ورقة اليوم')
                """, (f"BS-{r_id}-{date_str}-WASTE", date_str, r_id, tot_waste_val))
                w_id = cur.lastrowid
                for it in waste_items_input:
                    q = float(it["waste_qty"])
                    p = round(float(it.get("price_ttc", 0.0) or 0.0), 2)
                    t_val = round(q * p, 2)
                    prev_r, prev_n = prev_waste_recs.get(it["id"], ("تالف", ""))
                    reason = it.get("waste_reason") or prev_r or "تالف"
                    notes_w = it.get("waste_notes") or prev_n or ""
                    conn.execute("""
                        INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost, notes)
                        VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?, ?)
                    """, (w_id, it["id"], q, q, p, t_val, notes_w))
                    conn.execute("""
                        INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, 'WASTE_OUT', ?, ?, 0, ?, ?, ?, 0)
                    """, (date_str, it["id"], w_id, r_id, q, p, t_val))
                    conn.execute("""
                        INSERT INTO daily_waste_records (residence_id, date, article_id, quantity, unit_price_ttc, total_value, reason, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (r_id, date_str, it["id"], q, p, t_val, reason, notes_w))

            # في يوم 01/09/2026 حصراً: حفظ وتثبيت مخزون أول مدة المسجل يدوياً في عمود (مخزون أول مدة)
            if date_str in ("2026-09-01", "01-09-2026"):
                for it in articles_input:
                    init_q = float(it.get("initial_stock", 0.0) or 0.0)
                    conn.execute("""
                        INSERT INTO residence_articles (residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp)
                        VALUES (?, ?, ?, ?, 10.0, ?)
                        ON CONFLICT(residence_id, article_id) DO UPDATE SET
                            initial_stock = excluded.initial_stock
                    """, (r_id, it["id"], init_q, init_q, float(it.get("price_ttc", 0.0) or 0.0)))
                    if r_id == 1:
                        conn.execute("UPDATE articles SET initial_stock = ? WHERE id = ?", (init_q, it["id"]))

            # 3. معالجة التوريد (SUPPLY) كحركة مدخولات معتمدة ومستقلة لجميع الأيام بما فيها 01/09/2026
            supply_items = [it for it in articles_input if it.get("supply_qty", 0) > 0]
            old_sup = conn.execute("""
                SELECT id FROM entry_vouchers
                WHERE date = ? AND voucher_type IN ('SUPPLIER', 'SUPPLY') AND residence_id = ?
                  AND (delivery_note_ref = 'AUTO-DAILY'
                       OR voucher_number LIKE 'BE-%-SUP%'
                       OR voucher_number LIKE 'BE-SUPP-%'
                       OR notes LIKE '%ورقة اليوم%'
                       OR notes LIKE '%إكسل%')
            """, (date_str, r_id)).fetchall()

            for r in old_sup:
                conn.execute("DELETE FROM entry_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM entry_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'SUPPLY_IN' AND residence_id = ?", (r["id"], r_id))
            conn.execute("""
                DELETE FROM stock_movements
                WHERE residence_id = ? AND date = ? AND movement_type = 'SUPPLY_IN'
                  AND (voucher_id IS NULL OR voucher_id NOT IN (
                      SELECT id FROM entry_vouchers WHERE residence_id = ? AND date = ?
                  ))
            """, (r_id, date_str, r_id, date_str))

            if supply_items:
                tot_sup = sum(it["supply_qty"] * it["price_ttc"] for it in supply_items)
                cur = conn.execute("""
                    INSERT INTO entry_vouchers (voucher_number, date, voucher_type, residence_id, delivery_note_ref, total_amount, notes)
                    VALUES (?, ?, 'SUPPLIER', ?, 'AUTO-DAILY', ?, 'توريد ورقة اليوم')
                """, (f"BE-{r_id}-{date_str}-SUP", date_str, r_id, tot_sup))
                sup_id = cur.lastrowid
                for it in supply_items:
                    q = float(it["supply_qty"])
                    p = float(it["price_ttc"])
                    conn.execute("""
                        INSERT INTO entry_voucher_items (voucher_id, article_id, quantity, unit_price_ttc, total_price)
                        VALUES (?, ?, ?, ?, ?)
                    """, (sup_id, it["id"], q, p, q * p))
                    conn.execute("""
                        INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, 'SUPPLY_IN', ?, ?, ?, 0, ?, ?, 0)
                    """, (date_str, it["id"], sup_id, r_id, q, p, q * p))

            # 4. تحديث الأرصدة الحالية في جدول residence_articles وجدول articles دفعة واحدة (Batch High Performance)
            inits_map = {
                r["article_id"]: r["initial_stock"]
                for r in conn.execute("SELECT article_id, initial_stock FROM residence_articles WHERE residence_id = ?", (r_id,)).fetchall()
            }
            moves_map = {
                r["article_id"]: (r["tot_in"], r["tot_out"])
                for r in conn.execute("""
                    SELECT article_id, COALESCE(SUM(qty_in), 0) as tot_in, COALESCE(SUM(qty_out), 0) as tot_out
                    FROM stock_movements WHERE residence_id = ? AND movement_type != 'INITIAL' GROUP BY article_id
                """, (r_id,)).fetchall()
            }
            batch_updates = []
            for it in articles_input:
                art_id = it["id"]
                init_stk = inits_map.get(art_id, 0.0)
                tot_in, tot_out = moves_map.get(art_id, (0.0, 0.0))
                new_current = init_stk + tot_in - tot_out
                batch_updates.append((r_id, art_id, init_stk, new_current, it.get("safety_stock", 0.0), it["price_ttc"]))

            conn.executemany("""
                INSERT INTO residence_articles (residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
            """, batch_updates)

            if r_id == 1:
                conn.executemany("UPDATE articles SET current_stock = ? WHERE id = ?", [(b[3], b[1]) for b in batch_updates])

            # 5. حفظ بيانات التذاكر والمعدلات وقائمة الطعام
            tot_bf_exp = sum(it.get("bf_qty", 0) * it["price_ttc"] for it in kitchen_items)
            tot_lu_exp = sum(it.get("lu_qty", 0) * it["price_ttc"] for it in kitchen_items)
            tot_di_exp = sum(it.get("di_qty", 0) * it["price_ttc"] for it in kitchen_items)
            exp_val = tot_bf_exp + tot_lu_exp + tot_di_exp

            existing_meal = conn.execute("SELECT id, average_daily_meals, bf_total, lu_total, di_total FROM daily_meals_tracking WHERE date = ? AND residence_id = ?", (date_str, r_id)).fetchone()

            if tickets_input is not None:
                bf_tot = tickets_input.get("bf_students", 0) + tickets_input.get("bf_staff", 0) + tickets_input.get("bf_professors", 0) + tickets_input.get("bf_guests", 0) + tickets_input.get("bf_free", 0)
                lu_tot = tickets_input.get("lu_students", 0) + tickets_input.get("lu_staff", 0) + tickets_input.get("lu_professors", 0) + tickets_input.get("lu_guests", 0) + tickets_input.get("lu_free", 0)
                di_tot = tickets_input.get("di_students", 0) + tickets_input.get("di_staff", 0) + tickets_input.get("di_professors", 0) + tickets_input.get("di_guests", 0) + tickets_input.get("di_free", 0)

                if di_tot == 0:
                    avg_m = float(lu_tot)
                else:
                    avg_m = float((lu_tot + di_tot) / 2.0)
                tot_lu_di = lu_tot + di_tot
                if di_tot > 0 and tot_lu_di > 0:
                    cost_stud = exp_val / float(tot_lu_di)
                elif lu_tot > 0:
                    cost_stud = exp_val / float(lu_tot)
                else:
                    cost_stud = 0.0
                menu_in = menu_input or {}

                if existing_meal:
                    conn.execute("""
                        UPDATE daily_meals_tracking SET
                            bf_students = ?, bf_staff = ?, bf_professors = ?, bf_guests = ?, bf_free = ?, bf_total = ?,
                            lu_students = ?, lu_staff = ?, lu_professors = ?, lu_guests = ?, lu_free = ?, lu_total = ?,
                            di_students = ?, di_staff = ?, di_professors = ?, di_guests = ?, di_free = ?, di_total = ?,
                            average_daily_meals = ?, daily_food_expense = ?, student_daily_cost = ?,
                            bf_expense = ?, lu_expense = ?, di_expense = ?,
                            menu_breakfast = ?, menu_lunch = ?, menu_dinner = ?,
                            notes = CASE WHEN ? IS NOT NULL THEN ? ELSE notes END
                        WHERE id = ?
                    """, (
                        tickets_input.get("bf_students", 0), tickets_input.get("bf_staff", 0), tickets_input.get("bf_professors", 0), tickets_input.get("bf_guests", 0), tickets_input.get("bf_free", 0), bf_tot,
                        tickets_input.get("lu_students", 0), tickets_input.get("lu_staff", 0), tickets_input.get("lu_professors", 0), tickets_input.get("lu_guests", 0), tickets_input.get("lu_free", 0), lu_tot,
                        tickets_input.get("di_students", 0), tickets_input.get("di_staff", 0), tickets_input.get("di_professors", 0), tickets_input.get("di_guests", 0), tickets_input.get("di_free", 0), di_tot,
                        avg_m, exp_val, cost_stud,
                        tot_bf_exp, tot_lu_exp, tot_di_exp,
                        menu_in.get("menu_breakfast", ""), menu_in.get("menu_lunch", ""), menu_in.get("menu_dinner", ""),
                        notes, notes,
                        existing_meal["id"]
                    ))
                else:
                    conn.execute("""
                        INSERT INTO daily_meals_tracking (
                            date, residence_id,
                            bf_students, bf_staff, bf_professors, bf_guests, bf_free, bf_total,
                            lu_students, lu_staff, lu_professors, lu_guests, lu_free, lu_total,
                            di_students, di_staff, di_professors, di_guests, di_free, di_total,
                            average_daily_meals, daily_food_expense, student_daily_cost,
                            bf_expense, lu_expense, di_expense,
                            menu_breakfast, menu_lunch, menu_dinner, notes
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        date_str, r_id,
                        tickets_input.get("bf_students", 0), tickets_input.get("bf_staff", 0), tickets_input.get("bf_professors", 0), tickets_input.get("bf_guests", 0), tickets_input.get("bf_free", 0), bf_tot,
                        tickets_input.get("lu_students", 0), tickets_input.get("lu_staff", 0), tickets_input.get("lu_professors", 0), tickets_input.get("lu_guests", 0), tickets_input.get("lu_free", 0), lu_tot,
                        tickets_input.get("di_students", 0), tickets_input.get("di_staff", 0), tickets_input.get("di_professors", 0), tickets_input.get("di_guests", 0), tickets_input.get("di_free", 0), di_tot,
                        avg_m, exp_val, cost_stud,
                        tot_bf_exp, tot_lu_exp, tot_di_exp,
                        menu_in.get("menu_breakfast", ""), menu_in.get("menu_lunch", ""), menu_in.get("menu_dinner", ""),
                        notes or ""
                    ))
            else:
                # إذا كانت tickets_input فارغة أو None نحدث المصاريف فقط ونحافظ على التذاكر وقائمة الطعام السابقة
                if existing_meal:
                    lu_cnt = existing_meal["lu_total"] or 0
                    di_cnt = existing_meal["di_total"] or 0
                    tot_lu_di = lu_cnt + di_cnt
                    if di_cnt > 0 and tot_lu_di > 0:
                        cost_stud = exp_val / float(tot_lu_di)
                    elif lu_cnt > 0:
                        cost_stud = exp_val / float(lu_cnt)
                    else:
                        cost_stud = 0.0

                    if notes is not None:
                        conn.execute("""
                            UPDATE daily_meals_tracking 
                            SET bf_expense = ?, lu_expense = ?, di_expense = ?, daily_food_expense = ?, student_daily_cost = ?, notes = ? 
                            WHERE id = ?
                        """, (tot_bf_exp, tot_lu_exp, tot_di_exp, exp_val, cost_stud, notes, existing_meal["id"]))
                    else:
                        conn.execute("""
                            UPDATE daily_meals_tracking 
                            SET bf_expense = ?, lu_expense = ?, di_expense = ?, daily_food_expense = ?, student_daily_cost = ? 
                            WHERE id = ?
                        """, (tot_bf_exp, tot_lu_exp, tot_di_exp, exp_val, cost_stud, existing_meal["id"]))
                else:
                    conn.execute("""
                        INSERT INTO daily_meals_tracking (date, residence_id, bf_expense, lu_expense, di_expense, daily_food_expense, student_daily_cost, notes)
                        VALUES (?, ?, ?, ?, ?, ?, 0.0, ?)
                    """, (date_str, r_id, tot_bf_exp, tot_lu_exp, tot_di_exp, exp_val, notes or ""))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass

        self._enqueue_sync("daily_sheet_full", "UPSERT", f"{r_id}_{date_str}", {
            "date": date_str,
            "articles": articles_input,
            "tickets": tickets_input,
            "menus": menu_input,
            "notes": notes
        }, residence_id=r_id)

    def save_daily_general_info(self, date_str: str, tickets_input: Dict[str, Any], menu_input: Dict[str, str], expenses_input: Optional[Dict[str, float]] = None, residence_id: Optional[int] = None) -> None:
        """حفظ بيانات واجهة معلومات عامة: التذاكر، قوائم الوجبات، وتحديث التكاليف بناءً على مصاريف استهلاك اليوم"""
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            bf_tot = sum(int(tickets_input.get(f"bf_{k}", 0)) for k in ["students", "staff", "professors", "guests", "free"])
            lu_tot = sum(int(tickets_input.get(f"lu_{k}", 0)) for k in ["students", "staff", "professors", "guests", "free"])
            di_tot = sum(int(tickets_input.get(f"di_{k}", 0)) for k in ["students", "staff", "professors", "guests", "free"])

            # معدل الوجبات بدقة تامة (مثال: 78.5 و 120.5)
            if di_tot == 0:
                avg_m = float(lu_tot)
            else:
                avg_m = float((lu_tot + di_tot) / 2.0)

            # التحقق أولاً من وجود وصولات خروج مطبخ معتمدة KITCHEN لهذا اليوم
            exp_row = conn.execute("""
                SELECT COALESCE(SUM(total_amount), 0),
                       COALESCE(SUM(total_breakfast_cost), 0),
                       COALESCE(SUM(total_lunch_cost), 0),
                       COALESCE(SUM(total_dinner_cost), 0)
                FROM exit_vouchers
                WHERE date = ? AND voucher_type = 'KITCHEN' AND residence_id = ?
            """, (date_str, r_id)).fetchone()
            v_tot = float(exp_row[0]) if exp_row else 0.0

            if v_tot > 0:
                exp_val = v_tot
                bf_exp = float(exp_row[1])
                lu_exp = float(exp_row[2])
                di_exp = float(exp_row[3])
            elif expenses_input:
                bf_exp = float(expenses_input.get("bf_expense", 0.0))
                lu_exp = float(expenses_input.get("lu_expense", 0.0))
                di_exp = float(expenses_input.get("di_expense", 0.0))
                exp_val = float(expenses_input.get("grand_total", bf_exp + lu_exp + di_exp))
                if (bf_exp + lu_exp + di_exp) > 0 and abs(exp_val - (bf_exp + lu_exp + di_exp)) > 0.01:
                    exp_val = bf_exp + lu_exp + di_exp
            else:
                exp_val = 0.0
                bf_exp = 0.0
                lu_exp = 0.0
                di_exp = 0.0

            tot_lu_di = lu_tot + di_tot
            if di_tot > 0 and tot_lu_di > 0:
                cost_stud = exp_val / float(tot_lu_di)
            elif lu_tot > 0:
                cost_stud = exp_val / float(lu_tot)
            else:
                cost_stud = 0.0

            existing = conn.execute("SELECT id FROM daily_meals_tracking WHERE date = ? AND residence_id = ?", (date_str, r_id)).fetchone()
            if existing:
                conn.execute("""
                    UPDATE daily_meals_tracking SET
                        bf_students = ?, bf_staff = ?, bf_professors = ?, bf_guests = ?, bf_free = ?, bf_total = ?,
                        lu_students = ?, lu_staff = ?, lu_professors = ?, lu_guests = ?, lu_free = ?, lu_total = ?,
                        di_students = ?, di_staff = ?, di_professors = ?, di_guests = ?, di_free = ?, di_total = ?,
                        average_daily_meals = ?, daily_food_expense = ?, student_daily_cost = ?,
                        menu_breakfast = ?, menu_lunch = ?, menu_dinner = ?,
                        bf_expense = ?, lu_expense = ?, di_expense = ?
                    WHERE id = ?
                """, (
                    int(tickets_input.get("bf_students", 0)), int(tickets_input.get("bf_staff", 0)), int(tickets_input.get("bf_professors", 0)), int(tickets_input.get("bf_guests", 0)), int(tickets_input.get("bf_free", 0)), bf_tot,
                    int(tickets_input.get("lu_students", 0)), int(tickets_input.get("lu_staff", 0)), int(tickets_input.get("lu_professors", 0)), int(tickets_input.get("lu_guests", 0)), int(tickets_input.get("lu_free", 0)), lu_tot,
                    int(tickets_input.get("di_students", 0)), int(tickets_input.get("di_staff", 0)), int(tickets_input.get("di_professors", 0)), int(tickets_input.get("di_guests", 0)), int(tickets_input.get("di_free", 0)), di_tot,
                    avg_m, exp_val, cost_stud,
                    menu_input.get("menu_breakfast", ""), menu_input.get("menu_lunch", ""), menu_input.get("menu_dinner", ""),
                    bf_exp, lu_exp, di_exp,
                    existing["id"]
                ))
            else:
                conn.execute("""
                    INSERT INTO daily_meals_tracking (
                        date, residence_id,
                        bf_students, bf_staff, bf_professors, bf_guests, bf_free, bf_total,
                        lu_students, lu_staff, lu_professors, lu_guests, lu_free, lu_total,
                        di_students, di_staff, di_professors, di_guests, di_free, di_total,
                        average_daily_meals, daily_food_expense, student_daily_cost,
                        menu_breakfast, menu_lunch, menu_dinner,
                        bf_expense, lu_expense, di_expense
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    date_str, r_id,
                    int(tickets_input.get("bf_students", 0)), int(tickets_input.get("bf_staff", 0)), int(tickets_input.get("bf_professors", 0)), int(tickets_input.get("bf_guests", 0)), int(tickets_input.get("bf_free", 0)), bf_tot,
                    int(tickets_input.get("lu_students", 0)), int(tickets_input.get("lu_staff", 0)), int(tickets_input.get("lu_professors", 0)), int(tickets_input.get("lu_guests", 0)), int(tickets_input.get("lu_free", 0)), lu_tot,
                    int(tickets_input.get("di_students", 0)), int(tickets_input.get("di_staff", 0)), int(tickets_input.get("di_professors", 0)), int(tickets_input.get("di_guests", 0)), int(tickets_input.get("di_free", 0)), di_tot,
                    avg_m, exp_val, cost_stud,
                    menu_input.get("menu_breakfast", ""), menu_input.get("menu_lunch", ""), menu_input.get("menu_dinner", ""),
                    bf_exp, lu_exp, di_exp
                ))
            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass

        self._enqueue_sync("daily_general_info", "UPSERT", f"{r_id}_{date_str}", {
            "date": date_str,
            "tickets": tickets_input,
            "menus": menu_input,
            "expenses": expenses_input
        }, residence_id=r_id)

    # -------------------------------------------------------------
    # 8. شبكات التتبع الشهرية (أوراق: نوريد، إستعارة، إستهلاك، عارة)
    # -------------------------------------------------------------
    def get_monthly_movement_matrix(self, year: int, month: int, matrix_type: str) -> Dict[str, Any]:
        """
        مصفوفة 31 يوماً مطابقة لأوراق الإكسل:
        matrix_type: 'SUPPLY' (نوريد), 'LOAN_IN' (إستعارة), 'CONSUMPTION' (إستهلاك), 'LOAN_OUT' (عارة)
        """
        import calendar
        num_days = calendar.monthrange(year, month)[1]

        articles = self.get_articles(only_active=True, residence_id=self.residence_id)

        start_date = f"{year:04d}-{month:02d}-01"
        end_date = f"{year:04d}-{month:02d}-{num_days:02d}"

        # تحديد أنواع الحركات
        if matrix_type == "SUPPLY":
            mv_types = ("'SUPPLY_IN'",)
            is_in = True
        elif matrix_type == "LOAN_IN":
            mv_types = ("'LOAN_IN'",)
            is_in = True
        elif matrix_type == "CONSUMPTION":
            mv_types = ("'BREAKFAST_OUT'", "'LUNCH_OUT'", "'DINNER_OUT'", "'KITCHEN_OUT'")
            is_in = False
        elif matrix_type == "LOAN_OUT":
            mv_types = ("'LOAN_OUT'",)
            is_in = False
        else:
            mv_types = ("'SUPPLY_IN'",)
            is_in = True

        qty_col = "qty_in" if is_in else "qty_out"
        r_id = self.residence_id
        sql = f"""
            SELECT article_id, strftime('%d', date) as day_num, SUM({qty_col}) as day_qty
            FROM stock_movements
            WHERE date >= ? AND date <= ? AND movement_type IN ({','.join(mv_types)})
              AND (residence_id = ? OR residence_id IS NULL)
            GROUP BY article_id, day_num
        """
        with self.db.get_connection() as conn:
            cur = conn.execute(sql, (start_date, end_date, r_id))
            moves = cur.fetchall()

            # خريطة: (art_id, day_int) -> qty
            move_map = {}
            for r in moves:
                art_id = r["article_id"]
                day_int = int(r["day_num"])
                move_map[(art_id, day_int)] = r["day_qty"]

            matrix_rows = []
            daily_totals = {d: 0.0 for d in range(1, num_days + 1)}
            grand_total_qty = 0.0
            grand_total_val = 0.0

            for a in articles:
                art_id = a["id"]
                p = a["price_ttc"]
                days_dict = {}
                row_qty = 0.0

                for d in range(1, num_days + 1):
                    q = move_map.get((art_id, d), 0.0)
                    days_dict[d] = q
                    row_qty += q
                    daily_totals[d] += q

                row_val = row_qty * p
                grand_total_qty += row_qty
                grand_total_val += row_val

                matrix_rows.append({
                    "id": art_id,
                    "code": a["code"] or "",
                    "name": a["name"],
                    "unit": a["unit"],
                    "price_ttc": p,
                    "days": days_dict,
                    "total_qty": row_qty,
                    "total_val": row_val
                })

            return {
                "year": year,
                "month": month,
                "num_days": num_days,
                "matrix_type": matrix_type,
                "articles": matrix_rows,
                "daily_totals": daily_totals,
                "grand_total_qty": grand_total_qty,
                "grand_total_val": grand_total_val
            }

    # -------------------------------------------------------------
    # 9. الجدول التفصيلي الشهري (ورقة جدول تفصيلي في Excel)
    # -------------------------------------------------------------
    def get_detailed_table(self, year: Optional[int] = None, month: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None, residence_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        الجدول التفصيلي الرقابي الشهري أو لفترة مخصصة:
        المواد | الوحدة | مخزون أول الشهر | المدخولات (توريد + إستعارة) | المخروجات (إستهلاك + إعارة) | باقي المخزون
        """
        r_id = residence_id or self.residence_id
        jard = self.get_monthly_inventory(year, month, start_date=start_date, end_date=end_date, residence_id=r_id)
        detailed_rows = []
        for it in jard:
            detailed_rows.append({
                "name": it["name"],
                "unit": it["unit"],
                "initial_stock": it["initial_qty"],
                "supply_in": it["supply_qty"],
                "loan_in": it["loan_in_qty"],
                "total_in": it["supply_qty"] + it["loan_in_qty"],
                "cons_out": it["cons_qty"],
                "loan_out": it["loan_out_qty"],
                "waste_out": it.get("waste_qty", 0.0),
                "total_out": it["cons_qty"] + it["loan_out_qty"] + it.get("waste_qty", 0.0),
                "final_stock": it["final_qty"],
                "price_ttc": it["price_ttc"],
                "final_val": it["final_val"]
            })
        return detailed_rows

    # -------------------------------------------------------------
    # 10. وضعية الحصص الثلاثية والموردين (ملف عبد الحميد الوضعية.xlsx)
    # -------------------------------------------------------------
    def get_trimester_situation(self, year: Optional[int] = None, trimester: Optional[int] = None, supplier_id: Optional[int] = None, lot_name: Optional[str] = None, residence_id: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None) -> Dict[str, Any]:
        """
        وضعية المدخولات للثلاثي (1، 2، 3) أو لفترة مخصصة ومقارنتها مع حصص المديرية:
        الحصة الممنوحة vs المدخولات الفعلية + الفوارق بالكمية والمبلغ
        مطابقة 100% لملف عبد الحميد الوضعية.xlsx المعتمد في مديرية الخدمات الجامعية
        مع عزل وتطبيق الأسعار المعدلة لكل إقامة فورياً وتحديث تلقائي لجميع الحصص والموردين
        """
        r_id = residence_id or self.residence_id
        if start_date and end_date:
            d_start = datetime.datetime.strptime(start_date, "%Y-%m-%d").date()
            d_end = datetime.datetime.strptime(end_date, "%Y-%m-%d").date()
            rep_year = year or d_start.year
            t_name = f"الفترة الممتدة من {start_date} إلى {end_date}"
            start_date_str = start_date
            end_date_str = end_date
        else:
            rep_year = year or (TimeService.today().year if TimeService else datetime.date.today().year)
            tri = trimester or 1
            if tri == 1:
                months = (1, 2, 3)
                t_name = "الثلاثي الأول"
            elif tri == 2:
                months = (4, 5, 6)
                t_name = "الثلاثي الثاني"
            else:
                months = (7, 8, 9, 10, 11, 12)
                t_name = "الثلاثي الثالث"

            start_date_str = f"{rep_year:04d}-{months[0]:02d}-01"
            import calendar
            last_m = months[-1]
            last_d = calendar.monthrange(rep_year, last_m)[1]
            end_date_str = f"{rep_year:04d}-{last_m:02d}-{last_d:02d}"

        with self.db.get_connection() as conn:
            # 1. بناء استعلام جلب الحصص المخصصة للإقامة المحددة مع سحب أسعار الإقامة بدقة
            if trimester:
                query = """
                    SELECT sa.*, a.name as article_name, a.unit, a.code,
                           COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                           s.name as supplier_name
                    FROM supplier_allocations sa
                    JOIN articles a ON sa.article_id = a.id
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    LEFT JOIN suppliers s ON sa.supplier_id = s.id
                    WHERE sa.year = ? AND sa.trimester = ? AND sa.residence_id = ?
                """
                params = [r_id, rep_year, trimester, r_id]
            else:
                query = """
                    SELECT sa.*, a.name as article_name, a.unit, a.code,
                           COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                           s.name as supplier_name
                    FROM supplier_allocations sa
                    JOIN articles a ON sa.article_id = a.id
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    LEFT JOIN suppliers s ON sa.supplier_id = s.id
                    WHERE sa.year = ? AND sa.residence_id = ?
                """
                params = [r_id, rep_year, r_id]

            if lot_name and lot_name != "ALL":
                query += " AND sa.lot_name = ?"
                params.append(lot_name)
            if supplier_id:
                query += " AND sa.supplier_id = ?"
                params.append(supplier_id)

            query += " ORDER BY sa.lot_name ASC, a.id ASC"
            alloc_rows = conn.execute(query, params).fetchall()

            # 2. جلب المدخولات الفعلية من وصولات الاستلام المخصصة لهذه الإقامة حصراً
            sup_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.quantity) as actual_qty, SUM(evi.total_price) as actual_amount
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date >= ? AND ev.date <= ? AND ev.voucher_type = 'SUPPLIER' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (start_date_str, end_date_str, r_id))
            sup_map = {r["article_id"]: {"qty": float(r["actual_qty"] or 0.0), "amt": float(r["actual_amount"] or 0.0)} for r in sup_cur.fetchall()}

            items_list = []
            lots_dict = {}

            tot_allocated_qty = 0.0
            tot_allocated_amt = 0.0
            tot_actual_qty = 0.0
            tot_actual_amt = 0.0
            tot_diff_qty_excess = 0.0
            tot_diff_qty_deficit = 0.0
            tot_diff_amt_excess = 0.0
            tot_diff_amt_deficit = 0.0

            for i, sa in enumerate(alloc_rows, 1):
                art_id = sa["article_id"]
                p = round(float(sa["contract_price"] if (sa["contract_price"] and sa["contract_price"] > 0) else (sa["price_ttc"] or 0.0)), 2)
                alloc_q = float(sa["allocated_qty"] or 0.0)
                alloc_a = round(alloc_q * p, 2)

                # المدخول الفعلي: الأولوية لوصولات التوريد إن وجدت، وإلا المدخول المسجل في جدول التخصيص
                actual = sup_map.get(art_id, {"qty": 0.0, "amt": 0.0})
                excel_act_q = float(sa["excel_actual_qty"]) if ("excel_actual_qty" in sa.keys() and sa["excel_actual_qty"]) else 0.0
                act_q = actual["qty"] if actual["qty"] > 0 else excel_act_q
                act_a = round(act_q * p, 2)

                diff_q = act_q - alloc_q
                diff_a = round(act_a - alloc_a, 2)

                diff_q_excess = diff_q if diff_q > 0 else 0.0
                diff_q_deficit = abs(diff_q) if diff_q < 0 else 0.0

                diff_a_excess = diff_a if diff_a > 0 else 0.0
                diff_a_deficit = abs(diff_a) if diff_a < 0 else 0.0

                tot_allocated_qty += alloc_q
                tot_allocated_amt = round(tot_allocated_amt + alloc_a, 2)
                tot_actual_qty += act_q
                tot_actual_amt = round(tot_actual_amt + act_a, 2)
                tot_diff_qty_excess += diff_q_excess
                tot_diff_qty_deficit += diff_q_deficit
                tot_diff_amt_excess = round(tot_diff_amt_excess + diff_a_excess, 2)
                tot_diff_amt_deficit = round(tot_diff_amt_deficit + diff_a_deficit, 2)

                c_lot = sa["lot_name"] or "حصة عامة"
                c_supp = sa["supplier_name"] or "المورد العام"

                item_obj = {
                    "index": i,
                    "article_id": art_id,
                    "code": sa["code"] or f"{i:02d}",
                    "name": sa["article_name"],
                    "lot_name": c_lot,
                    "supplier_name": c_supp,
                    "unit": sa["unit"],
                    "price_ttc": p,
                    "allocated_qty": alloc_q,
                    "allocated_amt": alloc_a,
                    "actual_qty": act_q,
                    "actual_amt": act_a,
                    "diff_qty_excess": diff_q_excess,
                    "diff_qty_deficit": diff_q_deficit,
                    "diff_amt_excess": diff_a_excess,
                    "diff_amt_deficit": diff_a_deficit
                }
                items_list.append(item_obj)

                # تجميع حسب الحصص
                if c_lot not in lots_dict:
                    lots_dict[c_lot] = {
                        "lot_name": c_lot,
                        "supplier_name": c_supp,
                        "items": [],
                        "tot_allocated_qty": 0.0,
                        "tot_allocated_amt": 0.0,
                        "tot_actual_qty": 0.0,
                        "tot_actual_amt": 0.0,
                        "tot_diff_qty_excess": 0.0,
                        "tot_diff_qty_deficit": 0.0,
                        "tot_diff_amt_excess": 0.0,
                        "tot_diff_amt_deficit": 0.0
                    }
                l_grp = lots_dict[c_lot]
                l_grp["items"].append(item_obj)
                l_grp["tot_allocated_qty"] += alloc_q
                l_grp["tot_allocated_amt"] = round(l_grp["tot_allocated_amt"] + alloc_a, 2)
                l_grp["tot_actual_qty"] += act_q
                l_grp["tot_actual_amt"] = round(l_grp["tot_actual_amt"] + act_a, 2)
                l_grp["tot_diff_qty_excess"] += diff_q_excess
                l_grp["tot_diff_qty_deficit"] += diff_q_deficit
                l_grp["tot_diff_amt_excess"] = round(l_grp["tot_diff_amt_excess"] + diff_a_excess, 2)
                l_grp["tot_diff_amt_deficit"] = round(l_grp["tot_diff_amt_deficit"] + diff_a_deficit, 2)

            # 3. إدراج المواد الموردة فعلياً لهذه الإقامة والتي لم تسجل مسبقاً في جدول التخصيص
            allocated_art_ids = {sa["article_id"] for sa in alloc_rows}
            unallocated_art_ids = [aid for aid in sup_map.keys() if aid not in allocated_art_ids]
            if unallocated_art_ids:
                q_extra = f"""
                    SELECT a.id, a.code, a.name as article_name, a.unit,
                           COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                           c.name as category_name
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    LEFT JOIN categories c ON a.category_id = c.id
                    WHERE a.id IN ({','.join(['?']*len(unallocated_art_ids))})
                """
                extra_arts = {a["id"]: a for a in conn.execute(q_extra, [r_id] + unallocated_art_ids).fetchall()}
                for aid in unallocated_art_ids:
                    a_info = extra_arts.get(aid)
                    if not a_info:
                        continue
                    actual = sup_map[aid]
                    act_q = actual["qty"]
                    act_a_raw = actual["amt"]
                    if act_q <= 0 and act_a_raw <= 0:
                        continue
                    p = round(float(a_info["price_ttc"] or 0.0), 2)
                    if p <= 0 and act_q > 0:
                        p = round(float(act_a_raw / act_q), 2)
                    act_a = round(act_q * p, 2)

                    c_lot = a_info["category_name"] if ("category_name" in a_info.keys() and a_info["category_name"]) else "حصة المواد الغذائية الموردة"
                    if lot_name and lot_name != "ALL" and c_lot != lot_name:
                        continue

                    tot_actual_qty += act_q
                    tot_actual_amt = round(tot_actual_amt + act_a, 2)
                    tot_diff_qty_excess += act_q
                    tot_diff_amt_excess = round(tot_diff_amt_excess + act_a, 2)
                    c_supp = "المورد المعتمد"

                    item_obj = {
                        "index": len(items_list) + 1,
                        "article_id": aid,
                        "code": a_info["code"] or f"{len(items_list)+1:02d}",
                        "name": a_info["article_name"],
                        "lot_name": c_lot,
                        "supplier_name": c_supp,
                        "unit": a_info["unit"],
                        "price_ttc": p,
                        "allocated_qty": 0.0,
                        "allocated_amt": 0.0,
                        "actual_qty": act_q,
                        "actual_amt": act_a,
                        "diff_qty_excess": act_q,
                        "diff_qty_deficit": 0.0,
                        "diff_amt_excess": act_a,
                        "diff_amt_deficit": 0.0
                    }
                    items_list.append(item_obj)

                    if c_lot not in lots_dict:
                        lots_dict[c_lot] = {
                            "lot_name": c_lot,
                            "supplier_name": c_supp,
                            "items": [],
                            "tot_allocated_qty": 0.0,
                            "tot_allocated_amt": 0.0,
                            "tot_actual_qty": 0.0,
                            "tot_actual_amt": 0.0,
                            "tot_diff_qty_excess": 0.0,
                            "tot_diff_qty_deficit": 0.0,
                            "tot_diff_amt_excess": 0.0,
                            "tot_diff_amt_deficit": 0.0
                        }
                    l_grp = lots_dict[c_lot]
                    l_grp["items"].append(item_obj)
                    l_grp["tot_actual_qty"] += act_q
                    l_grp["tot_actual_amt"] = round(l_grp["tot_actual_amt"] + act_a, 2)
                    l_grp["tot_diff_qty_excess"] += act_q
                    l_grp["tot_diff_amt_excess"] = round(l_grp["tot_diff_amt_excess"] + act_a, 2)

            # 4. بناء قائمة الحصص الشاملة لملء القائمة المنسدلة بدقة:
            # الحصص التي بها مدخولات فعلية لهذه الإقامة أولاً، ثم حصص التخصيص، ثم الحصص الرسمية
            active_lots = [k for k in lots_dict.keys() if k]
            alloc_lots = [
                r[0] for r in conn.execute("""
                    SELECT DISTINCT lot_name FROM supplier_allocations
                    WHERE lot_name IS NOT NULL AND lot_name != ''
                    ORDER BY lot_name ASC
                """).fetchall()
            ]
            standard_lots = [
                "حصة المواد الغذائية",
                "حصة الحليب و مشتقاته",
                "حصة الخضر و الفواكه",
                "حصة الحلويات و الخبز العادي",
                "حصة مخبوزات وحلويات",
                "حصة اللحوم الحمراء الطازجة",
                "حصة اللحوم البيضاء الطازجة",
                "حصة السمك الطازج",
                "حصة الماء المعدني 0.5 ل",
                "حصة الحبوب",
                "حصة الكاشير والباتي"
            ]
            all_lots = []
            for l_n in active_lots + alloc_lots + standard_lots:
                if l_n and l_n not in all_lots:
                    all_lots.append(l_n)
            dist_lots = all_lots

            return {
                "year": rep_year,
                "trimester": trimester,
                "trimester_name": t_name,
                "start_date": start_date_str,
                "end_date": end_date_str,
                "distinct_lots": dist_lots,
                "lots": list(lots_dict.values()),
                "items": items_list,
                "tot_allocated_qty": tot_allocated_qty,
                "tot_allocated_amt": tot_allocated_amt,
                "tot_actual_qty": tot_actual_qty,
                "tot_actual_amt": tot_actual_amt,
                "tot_diff_qty_excess": tot_diff_qty_excess,
                "tot_diff_qty_deficit": tot_diff_qty_deficit,
                "tot_diff_amt_excess": tot_diff_amt_excess,
                "tot_diff_amt_deficit": tot_diff_amt_deficit
            }

    def import_wad3iya_excel(self, file_path: str = r"F:\2026\عبد الحميد الوضعية.xlsx", residence_id: Optional[int] = None) -> Dict[str, Any]:
        """
        استيراد وتحديث وضعية الحصص والموردين من ملف عبد الحميد الوضعية.xlsx
        يقوم باستخراج كافة الحصص والبنود والأسعار والكميات الممنوحة والفعلية لجميع الثلاثيات
        """
        import os
        import re
        import openpyxl

        if not os.path.exists(file_path):
            raise FileNotFoundError(f"ملف الوضعية غير موجود في المسار: {file_path}")

        r_id = residence_id or self.residence_id
        wb = openpyxl.load_workbook(file_path, data_only=True)

        alias_map = {
            "حليب غبرة 500 غ": "حليب بودرة جاف",
            "سكر مبلور": "سكر مبلور كلغ",
            "قهوة معلبة": "قهوة مطحونة",
            "الذرة معلبة": "ذرة معلبة كلغ",
            "زيتون اسود": "زيتون المائدة",
            "زيتون بدون نواة": "زيتون بدون علف",
            "الديول": "ديول 10 ورقات",
            "الفطر المعلب": "فطر معلب",
            "بطاطا مرحية": "مسحوق البطاطا",
            "ماء الزهر 75 سل": "ماء الزهر 1 ل",
            "مرغرين نباتية": "مرغرين نباتية 500 غ",
            "تونة بالزيت 65 غ": "تونة معلبة 65غ",
            "شمندر": "شمندر بدون اوراق",
            "الجزر": "جزر",
            "الكرنب الأخضر": "كرنب",
            "الكرنب الزهري": "كرنب زهري",
            "كوسة": "جريوات",
            "بصل جاف": "بصل",
            "فلفل اخضر": "فلفل حلو وفلفل حار",
            "خس اخضر": "خس أخضر",
            "الموز": "موز",
            "الليمون": "ليمون",
            "البرتقال": "برتقال موسمي",
            "العنب": "عنب",
            "خبز عادي": "خبز عادي 250غ",
            "خبز محسن": "خبز محسن 250غ",
            "حلويات جافة": "حلويات جافة ( كروكي )",
            "خبز محسن صغير بالشيكولاطة": "خبز صغير بالشيكولاطة",
            "قلب الوز": "قلب اللوز",
            "لحم الدجاج الطازج": "دجاج منزوع الاحشاء",
            "ماء المعدني 0.5 لتر": "ماء معدني 0,5 ل",
            "حليب الأكياس المدعم 1 لتر": "حليب مبستر 1ل",
            "حلوى قشدية 90 غ": "حلوى قشدية 100 غ",
            "جبن محلى 16 قطعة": "جبن علبة 16 قطعة",
            "لوبيا بيضاء الجافة": "لوبياء بيضاء",
            "طماطم مصبرة 28%": "طماطم 4/4 تركيز 28 %",
            "دجاج كامل": "دجاج منزوع الاحشاء",
            "طماطم طازجة": "طماطم طازجة",
        }

        lot_cat_map = {
            "حصة المواد الغذائية": 3,
            "حصة الخضر و الفواكه": 2,
            "حصة الحلويات و الخبز العادي": 5,
            "حصة اللحوم الحمراء الطازجة": 1,
            "حصة اللحوم البيضاء الطازجة": 1,
            "حصة الماء المعدني 0.5 ل": 6,
            "حصة السمك الطازج": 1,
            "حصة الحليب و مشتقاته": 4,
            "حصة الحبوب": 3,
            "حصة الكاشير والباتي": 1
        }

        def _clean_str(txt):
            if not txt: return ""
            txt = re.sub(r"[\u0640\ufe8e\ufe8f\ufe90\ufe91\ufe92]", "", str(txt))
            return re.sub(r"\s+", " ", txt).strip()

        stats = {"suppliers": 0, "articles_created": 0, "allocations": 0}

        with self.db.get_connection() as conn:
            # التأكد من وجود الأعمدة
            col_names = [r["name"] for r in conn.execute("PRAGMA table_info(supplier_allocations)").fetchall()]
            if "lot_name" not in col_names:
                conn.execute("ALTER TABLE supplier_allocations ADD COLUMN lot_name TEXT")
            if "excel_actual_qty" not in col_names:
                conn.execute("ALTER TABLE supplier_allocations ADD COLUMN excel_actual_qty REAL NOT NULL DEFAULT 0.0")

            db_arts = {_clean_str(r["name"]): r["id"] for r in conn.execute("SELECT id, name FROM articles").fetchall()}

            sheets = [("ثلاثي ول", 1), ("ثلاثي ثاني", 2), ("ثلاثي الثالث", 3)]
            for sheet_name, tri_idx in sheets:
                if sheet_name not in wb.sheetnames:
                    continue
                ws = wb[sheet_name]
                curr_lot = "حصة المواد الغذائية"
                curr_supp = "قريشي بلخير"
                curr_supp_id = 1

                for r in range(1, ws.max_row + 1):
                    c1 = _clean_str(ws.cell(r, 1).value)
                    c2 = _clean_str(ws.cell(r, 2).value)

                    header_text = None
                    if "حصة" in c1: header_text = c1
                    elif "حصة" in c2: header_text = c2

                    if header_text:
                        lot_name = header_text
                        supp_name = "غير محدد"
                        if "المورد" in header_text:
                            parts = re.split(r"للمورد\s*[/:\-]?|المورد\s*[/:\-]?", header_text)
                            lot_name = parts[0].strip()
                            if len(parts) > 1: supp_name = parts[1].replace("/", "").strip()
                        elif "/" in header_text:
                            parts = header_text.split("/")
                            lot_name = parts[0].strip()
                            supp_name = parts[1].strip()

                        lot_name = re.sub(r"\s*للمورد\s*$", "", lot_name).strip()
                        lot_name = re.sub(r"\s+", " ", lot_name)
                        supp_name = re.sub(r"\s+", " ", supp_name)

                        if "الماء المعدني" in lot_name:
                            lot_name = "حصة الماء المعدني 0.5 ل"
                        if "مرجي لخضر" in supp_name or "ش ذ م م برجي" in supp_name:
                            supp_name = "ش ذ م م برجي (مرجي لخضر)"

                        curr_lot = lot_name
                        curr_supp = supp_name

                        conn.execute("""
                            INSERT OR IGNORE INTO suppliers (name, phone, lot_number, notes)
                            VALUES (?, '0660000000', ?, 'مورد معتمد من مديرية الخدمات الجامعية')
                        """, (curr_supp, curr_lot))
                        supp_row = conn.execute("SELECT id FROM suppliers WHERE name = ?", (curr_supp,)).fetchone()
                        curr_supp_id = supp_row["id"]
                        stats["suppliers"] += 1
                        continue

                    if c1.isdigit() and c2 and c2 not in ["None", "المواد", "الرقم"]:
                        unit = _clean_str(ws.cell(r, 3).value) or "كلغ"
                        try: price_ttc = float(ws.cell(r, 4).value or 0.0)
                        except: price_ttc = 0.0
                        try: alloc_qty = float(ws.cell(r, 5).value or 0.0)
                        except: alloc_qty = 0.0
                        try: act_qty = float(ws.cell(r, 7).value or 0.0)
                        except: act_qty = 0.0

                        art_id = None
                        if c2 in db_arts:
                            art_id = db_arts[c2]
                        elif c2 in alias_map and alias_map[c2] in db_arts:
                            art_id = db_arts[alias_map[c2]]
                        else:
                            c2_no_al = c2[2:] if c2.startswith("ال") else c2
                            for k, vid in db_arts.items():
                                if c2_no_al and (c2_no_al == k or c2_no_al in k or k in c2_no_al):
                                    art_id = vid
                                    break

                        if not art_id:
                            cat_id = lot_cat_map.get(curr_lot, 3)
                            cur = conn.execute("""
                                INSERT INTO articles (
                                    code, name, category_id, unit, price_ht, discount_rate,
                                    discount_amount, price_after_discount, tva_rate, price_ttc,
                                    current_pmp, safety_stock, initial_stock, current_stock, is_active
                                ) VALUES (?, ?, ?, ?, ?, 0.0, 0.0, ?, 0.0, ?, ?, 10.0, 0.0, 0.0, 1)
                            """, (c1, c2, cat_id, unit, price_ttc, price_ttc, price_ttc, price_ttc))
                            art_id = cur.lastrowid
                            db_arts[c2] = art_id
                            stats["articles_created"] += 1

                        conn.execute("""
                            INSERT INTO supplier_allocations (
                                trimester, year, supplier_id, article_id, allocated_qty,
                                contract_price, lot_name, excel_actual_qty, residence_id
                            ) VALUES (?, 2026, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(residence_id, trimester, year, supplier_id, article_id) DO UPDATE SET
                                allocated_qty = excluded.allocated_qty,
                                contract_price = excluded.contract_price,
                                lot_name = excluded.lot_name,
                                excel_actual_qty = excluded.excel_actual_qty
                        """, (tri_idx, curr_supp_id, art_id, alloc_qty, price_ttc, curr_lot, act_qty, r_id))
                        stats["allocations"] += 1

        return stats

    # -------------------------------------------------------------
    # نظام حركة الإعارة والاستعارة التبادلية بين الإقامات الجامعية
    # (Inter-Residence Loans System)
    # -------------------------------------------------------------
    def get_next_loan_number(self, year: Optional[int] = None) -> str:
        """توليد رقم تسلسلي لإعارة المواد بين الإقامات (مثال: LOAN-2026-0001)"""
        target_year = year or (TimeService.today().year if TimeService else datetime.date.today().year)
        with self.db.get_connection() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM residence_loans WHERE date LIKE ?",
                (f"{target_year}-%",)
            ).fetchone()[0]
            return f"LOAN-{target_year}-{(cnt + 1):04d}"

    def create_residence_loan(
        self,
        from_residence_id: int,
        to_residence_id: int,
        date_str: str,
        items: List[Dict[str, Any]],
        notes: str = "",
        created_by: str = ""
    ) -> int:
        """
        تسجيل إعارة مواد من إقامة مانحة إلى إقامة مستفيدة (بحالة معلقة PENDING).
        يتم التحقق من توفر المخزون في الإقامة المانحة أولاً.
        """
        if from_residence_id == to_residence_id:
            raise ValueError("لا يمكن إعارة المواد لنفس الإقامة.")
        if not items:
            raise ValueError("يجب تحديد مادة واحدة على الأقل للإعارة.")

        loan_number = self.get_next_loan_number()

        with self.db.get_connection() as conn:
            # التحقق من كفاية المخزون في الإقامة المانحة
            for it in items:
                art_id = it["article_id"]
                req_qty = float(it["quantity"])
                if req_qty <= 0:
                    continue

                cur_art = conn.execute("""
                    SELECT a.name, COALESCE(ra.current_stock, a.current_stock, 0.0) as current_stock
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (from_residence_id, art_id)).fetchone()

                if not cur_art:
                    raise ValueError(f"المادة رقم {art_id} غير موجودة.")
                avail = float(cur_art["current_stock"])
                if req_qty > avail:
                    raise InsufficientStockError(cur_art["name"], req_qty, avail)

            # إدراج ترويسة الإعارة
            cur = conn.execute("""
                INSERT INTO residence_loans (
                    loan_number, from_residence_id, to_residence_id, date, status, notes, created_by
                ) VALUES (?, ?, ?, ?, 'PENDING', ?, ?)
            """, (loan_number, from_residence_id, to_residence_id, date_str, notes, created_by))
            loan_id = cur.lastrowid

            # إدراج بنود الإعارة
            for it in items:
                art_id = it["article_id"]
                qty = float(it["quantity"])
                if qty <= 0:
                    continue
                p_ttc = float(it.get("unit_price_ttc", 0.0))
                if p_ttc <= 0:
                    p_row = conn.execute("SELECT price_ttc FROM articles WHERE id = ?", (art_id,)).fetchone()
                    p_ttc = float(p_row[0]) if p_row else 0.0
                tot_p = qty * p_ttc

                conn.execute("""
                    INSERT INTO residence_loan_items (loan_id, article_id, quantity, unit_price_ttc, total_price)
                    VALUES (?, ?, ?, ?, ?)
                """, (loan_id, art_id, qty, p_ttc, tot_p))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_all()
            except Exception:
                pass

            import threading
            def _push_loan_create_async():
                try:
                    from core.sync_service import SyncService
                    s_svc = SyncService(self.db)
                    s_svc.push_full_residence_data(from_residence_id)
                    s_svc.push_full_residence_data(to_residence_id)
                except Exception:
                    pass
            threading.Thread(target=_push_loan_create_async, daemon=True).start()

            return loan_id

    def get_outgoing_loans(
        self,
        residence_id: Optional[int] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """جلب قائمة الإعارات الصادرة من الإقامة المحددة"""
        r_id = residence_id or self.residence_id
        query = """
            SELECT rl.id, rl.loan_number, rl.from_residence_id, rl.to_residence_id,
                   rl.date, rl.status, rl.notes, rl.created_by, rl.created_at, rl.received_at,
                   r_to.name as to_residence_name,
                   COUNT(rli.id) as items_count,
                   COALESCE(SUM(rli.total_price), 0.0) as total_amount
            FROM residence_loans rl
            JOIN residences r_to ON rl.to_residence_id = r_to.id
            LEFT JOIN residence_loan_items rli ON rl.id = rli.loan_id
            WHERE rl.from_residence_id = ?
        """
        params = [r_id]
        if date_from:
            query += " AND rl.date >= ?"
            params.append(date_from)
        if date_to:
            query += " AND rl.date <= ?"
            params.append(date_to)
        if status:
            query += " AND rl.status = ?"
            params.append(status)

        query += " GROUP BY rl.id ORDER BY rl.date DESC, rl.id DESC"

        with self.db.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            loans = []
            for r in rows:
                loan_d = dict(r)
                cur_items = conn.execute("""
                    SELECT rli.id, rli.article_id, rli.quantity, rli.unit_price_ttc, rli.total_price,
                           a.name as article_name, a.unit
                    FROM residence_loan_items rli
                    JOIN articles a ON rli.article_id = a.id
                    WHERE rli.loan_id = ?
                """, (r["id"],)).fetchall()
                loan_d["items"] = [dict(it) for it in cur_items]
                summary_parts = [f"{it['article_name']} ({it['quantity']:g} {it['unit']})" for it in loan_d["items"]]
                loan_d["items_summary"] = "، ".join(summary_parts) if summary_parts else "لا توجد مواد"
                loans.append(loan_d)
            return loans

    def get_incoming_loans(
        self,
        residence_id: Optional[int] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        status: Optional[str] = None,
        from_residence_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """جلب قائمة الاستعارات الواردة إلى الإقامة المحددة (تظهر له المنتجات والكميات من كل إقامة على حدا)"""
        r_id = residence_id or self.residence_id
        query = """
            SELECT rl.id, rl.loan_number, rl.from_residence_id, rl.to_residence_id,
                   rl.date, rl.status, rl.notes, rl.created_by, rl.created_at, rl.received_at,
                   r_from.name as from_residence_name,
                   COUNT(rli.id) as items_count,
                   COALESCE(SUM(rli.total_price), 0.0) as total_amount
            FROM residence_loans rl
            JOIN residences r_from ON rl.from_residence_id = r_from.id
            LEFT JOIN residence_loan_items rli ON rl.id = rli.loan_id
            WHERE rl.to_residence_id = ?
        """
        params = [r_id]
        if from_residence_id:
            query += " AND rl.from_residence_id = ?"
            params.append(from_residence_id)
        if date_from:
            query += " AND rl.date >= ?"
            params.append(date_from)
        if date_to:
            query += " AND rl.date <= ?"
            params.append(date_to)
        if status:
            query += " AND rl.status = ?"
            params.append(status)

        query += " GROUP BY rl.id ORDER BY rl.date DESC, rl.id DESC"

        with self.db.get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            loans = []
            for r in rows:
                loan_d = dict(r)
                cur_items = conn.execute("""
                    SELECT rli.id, rli.article_id, rli.quantity, rli.unit_price_ttc, rli.total_price,
                           a.name as article_name, a.unit
                    FROM residence_loan_items rli
                    JOIN articles a ON rli.article_id = a.id
                    WHERE rli.loan_id = ?
                """, (r["id"],)).fetchall()
                loan_d["items"] = [dict(it) for it in cur_items]
                summary_parts = [f"{it['article_name']} ({it['quantity']:g} {it['unit']})" for it in loan_d["items"]]
                loan_d["items_summary"] = "، ".join(summary_parts) if summary_parts else "لا توجد مواد"
                loans.append(loan_d)
            return loans

    def confirm_receive_loan(self, loan_id: int, received_by: str = "") -> bool:
        """
        تأكيد استلام الإعارة من قبل الإقامة المستفيدة:
        1. تضاف الكمية لمخزون الإقامة المستفيدة (LOAN_IN).
        2. تنقص الكمية من مخزون الإقامة المانحة (LOAN_OUT).
        3. تنشأ وصولات LOAN_IN و LOAN_OUT تلقائياً لتظهر فوراً في ورقة الاستهلاك وشبكات التتبع الشهرية.
        4. تحديث حالة الإعارة إلى RECEIVED وتخزين معرفات الوصولات.
        """
        with self.db.get_connection() as conn:
            loan = conn.execute("SELECT * FROM residence_loans WHERE id = ?", (loan_id,)).fetchone()
            if not loan:
                raise ValueError("عملية الإعارة غير موجودة.")
            if loan["status"] != "PENDING":
                raise ValueError(f"لا يمكن استلام إعارة بحالة: {loan['status']}")

            from_res_id = loan["from_residence_id"]
            to_res_id = loan["to_residence_id"]
            l_date = loan["date"]
            l_num = loan["loan_number"]

            # جلب أسماء الإقامات
            from_name = conn.execute("SELECT name FROM residences WHERE id = ?", (from_res_id,)).fetchone()["name"]
            to_name = conn.execute("SELECT name FROM residences WHERE id = ?", (to_res_id,)).fetchone()["name"]

            # جلب بنود الإعارة
            items = conn.execute("""
                SELECT rli.article_id, rli.quantity, rli.unit_price_ttc, rli.total_price,
                       a.name as article_name, a.unit
                FROM residence_loan_items rli
                JOIN articles a ON rli.article_id = a.id
                WHERE rli.loan_id = ?
            """, (loan_id,)).fetchall()

            if not items:
                raise ValueError("لا توجد بنود في هذه الإعارة.")

            # التحقق مرة أخرى من توفر المخزون في الإقامة المانحة
            for it in items:
                cur_art = conn.execute("""
                    SELECT a.name, COALESCE(ra.current_stock, a.current_stock, 0.0) as current_stock
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (from_res_id, it["article_id"])).fetchone()
                avail = float(cur_art["current_stock"])
                req_qty = float(it["quantity"])
                if req_qty > avail:
                    raise InsufficientStockError(cur_art["name"], req_qty, avail)

            tot_amount = sum(float(it["total_price"]) for it in items)

            # 1. إنشاء وصل إخراج LOAN_OUT للإقامة المانحة
            v_num_out = f"BS-{from_res_id}-{l_date}-LOAN-{loan_id}"
            cur_out = conn.execute("""
                INSERT INTO exit_vouchers (
                    voucher_number, date, voucher_type, residence_id, destination_residence,
                    total_breakfast_cost, total_lunch_cost, total_dinner_cost, total_amount, notes
                ) VALUES (?, ?, 'LOAN_OUT', ?, ?, 0, 0, 0, ?, ?)
            """, (v_num_out, l_date, from_res_id, to_name, tot_amount, f"إعارة رسمية برقم {l_num} لفائدة {to_name}"))
            exit_v_id = cur_out.lastrowid

            # 2. إنشاء وصل دخول LOAN_IN للإقامة المستفيدة
            v_num_in = f"BE-{to_res_id}-{l_date}-LOAN-{loan_id}"
            cur_in = conn.execute("""
                INSERT INTO entry_vouchers (
                    voucher_number, date, voucher_type, residence_id, source_residence,
                    delivery_note_ref, total_amount, notes
                ) VALUES (?, ?, 'LOAN_IN', ?, ?, ?, ?, ?)
            """, (v_num_in, l_date, to_res_id, from_name, l_num, tot_amount, f"استعارة رسمية برقم {l_num} من {from_name}"))
            entry_v_id = cur_in.lastrowid

            # 3. معالجة حركة كل مادة وتحديث الأرصدة
            for it in items:
                art_id = it["article_id"]
                qty = float(it["quantity"])
                p_ttc = float(it["unit_price_ttc"])
                tot_p = float(it["total_price"])

                # بند الإخراج
                conn.execute("""
                    INSERT INTO exit_voucher_items (
                        voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other,
                        total_qty, unit_price_ttc, total_cost
                    ) VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?)
                """, (exit_v_id, art_id, qty, qty, p_ttc, tot_p))

                # بند الدخول
                conn.execute("""
                    INSERT INTO entry_voucher_items (
                        voucher_id, article_id, quantity, unit_price_ttc, total_price
                    ) VALUES (?, ?, ?, ?, ?)
                """, (entry_v_id, art_id, qty, p_ttc, tot_p))

                # تحديث رصيد الإقامة المانحة (نقصان)
                from_stock_cur = conn.execute("""
                    SELECT COALESCE(ra.current_stock, a.current_stock, 0.0)
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (from_res_id, art_id)).fetchone()[0]
                new_from_stock = float(from_stock_cur) - qty

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
                """, (from_res_id, art_id, new_from_stock))
                if from_res_id == 1:
                    conn.execute("UPDATE articles SET current_stock = ? WHERE id = ?", (new_from_stock, art_id))

                # حركة مخزون الإخراج
                conn.execute("""
                    INSERT INTO stock_movements (
                        date, article_id, movement_type, voucher_id, residence_id,
                        qty_in, qty_out, unit_price, total_value, balance_after
                    ) VALUES (?, ?, 'LOAN_OUT', ?, ?, 0, ?, ?, ?, ?)
                """, (l_date, art_id, exit_v_id, from_res_id, qty, p_ttc, tot_p, new_from_stock))

                # تحديث رصيد الإقامة المستفيدة (زيادة)
                to_stock_cur = conn.execute("""
                    SELECT COALESCE(ra.current_stock, a.current_stock, 0.0)
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (to_res_id, art_id)).fetchone()[0]
                new_to_stock = float(to_stock_cur) + qty

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
                """, (to_res_id, art_id, new_to_stock))
                if to_res_id == 1:
                    conn.execute("UPDATE articles SET current_stock = ? WHERE id = ?", (new_to_stock, art_id))

                # حركة مخزون الدخول
                conn.execute("""
                    INSERT INTO stock_movements (
                        date, article_id, movement_type, voucher_id, residence_id,
                        qty_in, qty_out, unit_price, total_value, balance_after
                    ) VALUES (?, ?, 'LOAN_IN', ?, ?, ?, 0, ?, ?, ?)
                """, (l_date, art_id, entry_v_id, to_res_id, qty, p_ttc, tot_p, new_to_stock))

            # 4. تحديث حالة الإعارة إلى RECEIVED
            conn.execute("""
                UPDATE residence_loans SET
                    status = 'RECEIVED',
                    received_at = CURRENT_TIMESTAMP,
                    exit_voucher_id = ?,
                    entry_voucher_id = ?
                WHERE id = ?
            """, (exit_v_id, entry_v_id, loan_id))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass

        # إبطال الذاكرة المؤقتة للإقامتَين
        from core.cache_service import CacheService
        CacheService.invalidate_all()

        import threading
        def _push_loan_confirm_async():
            try:
                from core.sync_service import SyncService
                s_svc = SyncService(self.db)
                s_svc.push_full_residence_data(from_res_id)
                s_svc.push_full_residence_data(to_res_id)
            except Exception:
                pass
        threading.Thread(target=_push_loan_confirm_async, daemon=True).start()

        return True

    def cancel_residence_loan(self, loan_id: int, user_name: str = "") -> bool:
        """إلغاء طلب إعارة معلق لم يتم استلامه بعد"""
        with self.db.get_connection() as conn:
            loan = conn.execute("SELECT status FROM residence_loans WHERE id = ?", (loan_id,)).fetchone()
            if not loan:
                raise ValueError("عملية الإعارة غير موجودة.")
            if loan["status"] != "PENDING":
                raise ValueError("لا يمكن إلغاء إعارة تم استلامها بالفعل أو ملغاة.")

            conn.execute("UPDATE residence_loans SET status = 'CANCELLED' WHERE id = ?", (loan_id,))
            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass
            return True

    def revert_confirmed_loan(
        self,
        loan_id: int,
        target_status: str = "CANCELLED",
        reason: str = "",
        reverted_by: str = "المديرية"
    ) -> bool:
        """
        استرجاع وإلغاء إعارة مؤكدة ومستلمة مسبقاً (خاصية استثنائية محصورة بإدارة المديرية):
        1. التحقق من وجود الإعارة وأن حالتها RECEIVED.
        2. خصم الكميات من مخزون الإقامة المستفيدة (إلغاء أثر الاستلام).
        3. إعادة الكميات إلى مخزون الإقامة المعيرة (استرداد المواد إلى المخزن الأصلي).
        4. حذف وصولات LOAN_IN و LOAN_OUT وحركات المخزون المقابلة تلقائياً.
        5. تحديث حالة الإعارة في السجل إلى CANCELLED أو PENDING حسب خيار المديرية.
        6. إبطال الذاكرة المؤقتة للأرصدة في الإقامتَين.
        """
        with self.db.get_connection() as conn:
            loan = conn.execute("SELECT * FROM residence_loans WHERE id = ?", (loan_id,)).fetchone()
            if not loan:
                raise ValueError("عملية الإعارة غير موجودة.")
            if loan["status"] != "RECEIVED":
                raise ValueError(f"لا يمكن استرجاع هذه الإعارة لأن حالتها الحالية ليست (مستلمة) بل ({loan['status']}).")

            from_res_id = loan["from_residence_id"]
            to_res_id = loan["to_residence_id"]
            l_date = loan["date"]
            l_num = loan["loan_number"]

            # جلب بنود الإعارة
            items = conn.execute("""
                SELECT rli.article_id, rli.quantity, rli.unit_price_ttc, rli.total_price,
                       a.name as article_name, a.unit
                FROM residence_loan_items rli
                JOIN articles a ON rli.article_id = a.id
                WHERE rli.loan_id = ?
            """, (loan_id,)).fetchall()

            if not items:
                raise ValueError("لا توجد بنود مسجلة لهذه الإعارة.")

            # معالجة تصحيح أرصدة المواد في كلا الإقامتَين
            for it in items:
                art_id = it["article_id"]
                qty = float(it["quantity"])

                # 1. خصم الكمية من الإقامة المستفيدة (إلغاء الزيادة السابقة)
                to_stock_cur = conn.execute("""
                    SELECT COALESCE(ra.current_stock, a.current_stock, 0.0)
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (to_res_id, art_id)).fetchone()[0]
                new_to_stock = float(to_stock_cur) - qty

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
                """, (to_res_id, art_id, new_to_stock))
                if to_res_id == 1:
                    conn.execute("UPDATE articles SET current_stock = ? WHERE id = ?", (new_to_stock, art_id))

                # 2. إعادة الكمية إلى الإقامة المعيرة (استرجاع النقصان السابق)
                from_stock_cur = conn.execute("""
                    SELECT COALESCE(ra.current_stock, a.current_stock, 0.0)
                    FROM articles a
                    LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                    WHERE a.id = ?
                """, (from_res_id, art_id)).fetchone()[0]
                new_from_stock = float(from_stock_cur) + qty

                conn.execute("""
                    INSERT INTO residence_articles (residence_id, article_id, current_stock)
                    VALUES (?, ?, ?)
                    ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
                """, (from_res_id, art_id, new_from_stock))
                if from_res_id == 1:
                    conn.execute("UPDATE articles SET current_stock = ? WHERE id = ?", (new_from_stock, art_id))

            # حذف وصولات الخروج والدخول وحركات المخزون المرتبطة بها
            exit_v_id = loan["exit_voucher_id"]
            entry_v_id = loan["entry_voucher_id"]

            v_num_out = f"BS-{from_res_id}-{l_date}-LOAN-{loan_id}"
            v_num_in = f"BE-{to_res_id}-{l_date}-LOAN-{loan_id}"

            if not exit_v_id:
                row_ex = conn.execute("SELECT id FROM exit_vouchers WHERE voucher_number = ?", (v_num_out,)).fetchone()
                if row_ex:
                    exit_v_id = row_ex["id"]

            if not entry_v_id:
                row_en = conn.execute("SELECT id FROM entry_vouchers WHERE voucher_number = ?", (v_num_in,)).fetchone()
                if row_en:
                    entry_v_id = row_en["id"]

            if exit_v_id:
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'LOAN_OUT' AND residence_id = ?", (exit_v_id, from_res_id))
                conn.execute("DELETE FROM exit_voucher_items WHERE voucher_id = ?", (exit_v_id,))
                conn.execute("DELETE FROM exit_vouchers WHERE id = ?", (exit_v_id,))

            if entry_v_id:
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'LOAN_IN' AND residence_id = ?", (entry_v_id, to_res_id))
                conn.execute("DELETE FROM entry_voucher_items WHERE voucher_id = ?", (entry_v_id,))
                conn.execute("DELETE FROM entry_vouchers WHERE id = ?", (entry_v_id,))

            # تحديث حالة الإعارة وملاحظات التدقيق
            now_str = (TimeService.now() if TimeService else datetime.datetime.now()).strftime('%Y-%m-%d %H:%M')
            audit_msg = f"تم إرجاع الإعارة وتصحيح المخزون بقرار من المديرية ({reverted_by}) بتاريخ {now_str}"
            if reason:
                audit_msg += f" [السبب: {reason}]"

            old_notes = loan["notes"] or ""
            updated_notes = f"{old_notes} | {audit_msg}" if old_notes else audit_msg

            final_status = 'CANCELLED' if target_status == 'CANCELLED' else 'PENDING'
            conn.execute("""
                UPDATE residence_loans SET
                    status = ?,
                    exit_voucher_id = NULL,
                    entry_voucher_id = NULL,
                    notes = ?
                WHERE id = ?
            """, (final_status, updated_notes, loan_id))

            conn.commit()
            try:
                from core.cache_service import CacheService
                CacheService.invalidate_articles(r_id if "r_id" in locals() else getattr(self, "residence_id", 1))
            except Exception:
                pass

        # إبطال كاش الأرصدة للإقامتَين
        from core.cache_service import CacheService
        CacheService.invalidate_articles(from_res_id)
        CacheService.invalidate_articles(to_res_id)
        return True

    def get_loan_notes_for_daily_sheet(self, date_str: str, residence_id: Optional[int] = None) -> List[str]:
        """
        توليد الملاحظات الرسمية لحركة الإعارة والاستعارة ليوم محدد لطباعتها في ورقة الاستهلاك اليومي:
        - ملاحظة : تم إستعارة كذا وكذا من الإقامة الفلانية
        - ملاحظة : تم إعارة كذا وكذا لفائدة الإقامة الفلانية
        """
        r_id = residence_id or self.residence_id
        notes = []
        with self.db.get_connection() as conn:
            # 1. الاستعارات المستلمة (واردة)
            in_loans = conn.execute("""
                SELECT rl.loan_number, r_from.name as from_res_name,
                       a.name as article_name, a.unit, rli.quantity
                FROM residence_loans rl
                JOIN residences r_from ON rl.from_residence_id = r_from.id
                JOIN residence_loan_items rli ON rl.id = rli.loan_id
                JOIN articles a ON rli.article_id = a.id
                WHERE rl.to_residence_id = ? AND rl.date = ? AND rl.status = 'RECEIVED'
                ORDER BY rl.id ASC, a.name ASC
            """, (r_id, date_str)).fetchall()

            for row in in_loans:
                notes.append(f"تم إستعارة {row['quantity']:g} {row['unit']} من مادة {row['article_name']} من {row['from_res_name']}.")

            # 2. الإعارات الممنوحة (صادرة)
            out_loans = conn.execute("""
                SELECT rl.loan_number, r_to.name as to_res_name,
                       a.name as article_name, a.unit, rli.quantity
                FROM residence_loans rl
                JOIN residences r_to ON rl.to_residence_id = r_to.id
                JOIN residence_loan_items rli ON rl.id = rli.loan_id
                JOIN articles a ON rli.article_id = a.id
                WHERE rl.from_residence_id = ? AND rl.date = ? AND rl.status = 'RECEIVED'
                ORDER BY rl.id ASC, a.name ASC
            """, (r_id, date_str)).fetchall()

            for row in out_loans:
                notes.append(f"تم إعارة {row['quantity']:g} {row['unit']} من مادة {row['article_name']} لفائدة {row['to_res_name']}.")

        return notes

    # -------------------------------------------------------------
    # 11. إدارة الإتلاف والمخزون التالف (Daily Waste & Spoilage)
    # -------------------------------------------------------------
    def get_daily_waste_data(self, date_str: str, residence_id: Optional[int] = None) -> Dict[str, Any]:
        """
        جلب بيانات واجهة الإتلاف ليوم محدد:
        قائمة المواد مع المخزون المتوفر في هذا اليوم قبل الإتلاف، والكميات المتلفة المسجلة
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            articles = conn.execute("""
                SELECT a.id, a.code, a.name, a.unit, COALESCE(ra.price_ttc, a.price_ttc) as price_ttc,
                       COALESCE(ra.current_stock, a.current_stock) as current_stock,
                       COALESCE(ra.initial_stock, a.initial_stock) as initial_stock
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                WHERE (a.is_active = 1
                   OR COALESCE(ra.current_stock, a.current_stock) != 0
                   OR a.id IN (SELECT article_id FROM daily_waste_records WHERE date = ? AND residence_id = ?)
                )
                ORDER BY a.id ASC
            """, (r_id, date_str, r_id)).fetchall()

            prior_moves = {
                r["article_id"]: (r["tot_in"] - r["tot_out"])
                for r in conn.execute("""
                    SELECT article_id,
                           COALESCE(SUM(qty_in), 0) as tot_in,
                           COALESCE(SUM(qty_out), 0) as tot_out
                    FROM stock_movements
                    WHERE date < ? AND residence_id = ? AND movement_type != 'INITIAL'
                    GROUP BY article_id
                """, (date_str, r_id)).fetchall()
            }

            sup_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.quantity) as total_sup
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type IN ('SUPPLIER', 'SUPPLY') AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id)).fetchall()
            supply_items = {r["article_id"]: r["total_sup"] for r in sup_cur}

            li_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.quantity) as total_li
                FROM entry_voucher_items evi
                JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'LOAN_IN' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id)).fetchall()
            loan_in_items = {r["article_id"]: r["total_li"] for r in li_cur}

            k_cur = conn.execute("""
                SELECT evi.article_id,
                       SUM(evi.qty_breakfast + evi.qty_lunch + evi.qty_dinner) as total_k,
                       SUM(evi.qty_other) as total_oth
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'KITCHEN' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id)).fetchall()
            kitchen_items = {r["article_id"]: (float(r["total_k"] or 0.0) + float(r["total_oth"] or 0.0)) for r in k_cur}

            lo_cur = conn.execute("""
                SELECT evi.article_id, SUM(evi.total_qty) as total_lo
                FROM exit_voucher_items evi
                JOIN exit_vouchers ev ON evi.voucher_id = ev.id
                WHERE ev.date = ? AND ev.voucher_type = 'LOAN_OUT' AND ev.residence_id = ?
                GROUP BY evi.article_id
            """, (date_str, r_id)).fetchall()
            loan_out_items = {r["article_id"]: float(r["total_lo"] or 0.0) for r in lo_cur}

            waste_cur = conn.execute("""
                SELECT article_id, quantity, unit_price_ttc, total_value, reason, notes
                FROM daily_waste_records
                WHERE date = ? AND residence_id = ?
            """, (date_str, r_id)).fetchall()
            waste_records = {r["article_id"]: dict(r) for r in waste_cur}

            rows = []
            tot_waste_qty = 0.0
            tot_waste_value = 0.0
            wasted_items_count = 0

            for a in articles:
                art_id = a["id"]
                p_ttc = round(float(a["price_ttc"] or 0.0), 2)
                init_base = a["initial_stock"] or 0.0
                initial_day_stock = init_base + prior_moves.get(art_id, 0.0)

                sup = supply_items.get(art_id, 0.0)
                li = loan_in_items.get(art_id, 0.0)
                k_out = kitchen_items.get(art_id, 0.0)
                lo = loan_out_items.get(art_id, 0.0)

                avail_before_waste = max(0.0, round(initial_day_stock + sup + li - (k_out + lo), 4))

                w_info = waste_records.get(art_id, {})
                w_qty = float(w_info.get("quantity") or 0.0)
                w_reason = w_info.get("reason") or "تالف"
                w_notes = w_info.get("notes") or ""
                w_val = round(w_qty * p_ttc, 2)

                stock_after_waste = max(0.0, round(avail_before_waste - w_qty, 4))

                if w_qty > 0:
                    tot_waste_qty += w_qty
                    tot_waste_value += w_val
                    wasted_items_count += 1

                rows.append({
                    "id": art_id,
                    "code": a["code"] or "",
                    "name": a["name"],
                    "unit": a["unit"],
                    "price_ttc": p_ttc,
                    "initial_day_stock": initial_day_stock,
                    "available_stock": avail_before_waste,
                    "waste_qty": w_qty,
                    "waste_reason": w_reason,
                    "waste_notes": w_notes,
                    "waste_value": w_val,
                    "stock_after_waste": stock_after_waste
                })

            return {
                "date": date_str,
                "residence_id": r_id,
                "articles": rows,
                "tot_waste_qty": round(tot_waste_qty, 2),
                "tot_waste_value": round(tot_waste_value, 2),
                "wasted_items_count": wasted_items_count
            }

    def save_daily_waste(self, date_str: str, waste_items: List[Dict[str, Any]], residence_id: Optional[int] = None, notes: Optional[str] = None) -> None:
        """
        حفظ سجل الإتلاف ليوم محدد وخصم الكميات أوتوماتيكياً من المخزون
        دون المساس بمصاريف وجبات الإطعام
        """
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            for it in waste_items:
                w_qty = float(it.get("waste_qty", 0.0) or 0.0)
                if w_qty > 0:
                    avail = float(it.get("available_stock", 0.0) or 0.0)
                    if w_qty > (avail + 1e-6):
                        art_name = it.get("name", f"المادة #{it.get('id')}")
                        raise InsufficientStockError(art_name, w_qty, avail)

            conn.execute("DELETE FROM daily_waste_records WHERE date = ? AND residence_id = ?", (date_str, r_id))

            old_vouchers = conn.execute("""
                SELECT id FROM exit_vouchers
                WHERE date = ? AND voucher_type = 'WASTE' AND residence_id = ?
            """, (date_str, r_id)).fetchall()
            for r in old_vouchers:
                conn.execute("DELETE FROM exit_voucher_items WHERE voucher_id = ?", (r["id"],))
                conn.execute("DELETE FROM exit_vouchers WHERE id = ?", (r["id"],))
                conn.execute("DELETE FROM stock_movements WHERE voucher_id = ? AND movement_type = 'WASTE_OUT' AND residence_id = ?", (r["id"], r_id))
            conn.execute("DELETE FROM stock_movements WHERE residence_id = ? AND date = ? AND movement_type = 'WASTE_OUT'", (r_id, date_str))

            active_waste = [it for it in waste_items if float(it.get("waste_qty", 0.0) or 0.0) > 0]
            if active_waste:
                tot_waste_val = sum(round(float(it.get("waste_qty", 0.0) or 0.0) * round(float(it.get("price_ttc", 0.0) or 0.0), 2), 2) for it in active_waste)
                cur = conn.execute("""
                    INSERT INTO exit_vouchers (voucher_number, date, voucher_type, residence_id, total_amount, notes)
                    VALUES (?, ?, 'WASTE', ?, ?, ?)
                """, (f"BS-{r_id}-{date_str}-WASTE", date_str, r_id, tot_waste_val, notes or "إتلاف مواد منتهية الصلاحية / تالفة"))
                voucher_id = cur.lastrowid

                for it in active_waste:
                    art_id = it["id"]
                    q = float(it["waste_qty"])
                    p = round(float(it.get("price_ttc", 0.0) or 0.0), 2)
                    t_val = round(q * p, 2)
                    reason = it.get("waste_reason", "تالف")
                    notes_it = it.get("waste_notes", "")

                    conn.execute("""
                        INSERT INTO daily_waste_records (residence_id, date, article_id, quantity, unit_price_ttc, total_value, reason, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (r_id, date_str, art_id, q, p, t_val, reason, notes_it))

                    conn.execute("""
                        INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost, notes)
                        VALUES (?, ?, 0, 0, 0, ?, ?, ?, ?, ?)
                    """, (voucher_id, art_id, q, q, p, t_val, notes_it))

                    conn.execute("""
                        INSERT INTO stock_movements (date, article_id, movement_type, voucher_id, residence_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, 'WASTE_OUT', ?, ?, 0, ?, ?, ?, 0)
                    """, (date_str, art_id, voucher_id, r_id, q, p, t_val))

            inits_map = {
                r["article_id"]: r["initial_stock"]
                for r in conn.execute("SELECT article_id, initial_stock FROM residence_articles WHERE residence_id = ?", (r_id,)).fetchall()
            }
            moves_map = {
                r["article_id"]: (r["tot_in"], r["tot_out"])
                for r in conn.execute("""
                    SELECT article_id, COALESCE(SUM(qty_in), 0) as tot_in, COALESCE(SUM(qty_out), 0) as tot_out
                    FROM stock_movements WHERE residence_id = ? AND movement_type != 'INITIAL' GROUP BY article_id
                """, (r_id,)).fetchall()
            }
            batch_updates = []
            for it in waste_items:
                art_id = it["id"]
                init_stk = inits_map.get(art_id, 0.0)
                tot_in, tot_out = moves_map.get(art_id, (0.0, 0.0))
                new_current = init_stk + tot_in - tot_out
                batch_updates.append((r_id, art_id, init_stk, new_current, 10.0, float(it.get("price_ttc", 0.0) or 0.0)))

            conn.executemany("""
                INSERT INTO residence_articles (residence_id, article_id, initial_stock, current_stock, safety_stock, current_pmp)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(residence_id, article_id) DO UPDATE SET current_stock = excluded.current_stock
            """, batch_updates)

            if r_id == 1:
                conn.executemany("UPDATE articles SET current_stock = ? WHERE id = ?", [(b[3], b[1]) for b in batch_updates])

            conn.commit()

    # -------------------------------------------------------------
    # وضعية المدخولات حسب الموردين والحصة (نموذج ملف Excel الرسمي)
    # -------------------------------------------------------------
    EXCEL_INCOME_LOTS = [
        {
            "key": "dairy",
            "lot_name": "حصة : الحليب ومشتقاته",
            "short_name": "الحليب ومشتقاته",
            "default_supplier": "GROUP LAIT GIPLAIL",
            "category_ids": [4],
            "items": [
                (1, "رايب 1 ل", "لتر", [76]),
                (2, "جبن دائب", "كلغ", [77]),
                (3, "لبن 1 ل", "لتر", [78]),
                (4, "ياغورت بالفواكه 100 غ", "علبة", [79]),
                (5, "ياغورت معطر 100 غ", "علبة", [80]),
                (6, "جبن صلب لتبشير", "كلغ", [81]),
                (7, "حلوى قشدية 100 غ", "علبة", [82]),
                (8, "جبن علبة 16 قطعة", "علبة", [83]),
                (9, "حليب مبستر 1ل", "لتر", [84, 120]),
            ],
        },
        {
            "key": "produce",
            "lot_name": "حصة : الخضر والفواكه",
            "short_name": "الخضر والفواكه",
            "default_supplier": "الشركة الجزائرية لضبط المنتوجات الفلاحية SARPA",
            "category_ids": [2],
            "items": [
                (1, "جزر", "كلغ", [5]),
                (2, "قنبيط", "كلغ", [128, 6]),
                (3, "جريوات", "كلغ", [7]),
                (4, "خوخ", "كلغ", [8]),
                (5, "فلفل حلو وفلفل حار", "كلغ", [9]),
                (6, "بطاطا", "كلغ", [10]),
                (7, "تفاح", "كلغ", [11]),
                (8, "ايجاص", "كلغ", [12]),
                (9, "برقوق (عين بقرة)", "كلغ", [13]),
                (10, "عنب", "كلغ", [14]),
                (11, "طماطم", "كلغ", [15]),
                (12, "مشماش", "كلغ", [16]),
                (13, "ليمون", "كلغ", [17]),
                (14, "بادنجان", "كلغ", [18]),
                (15, "تمر", "كلغ", [19]),
                (16, "موز (بنان)", "كلغ", [20]),
                (17, "شمندر بدون اوراق", "كلغ", [21]),
                (18, "كرنب", "كلغ", [22]),
                (19, "خيار", "كلغ", [23]),
                (20, "ثوم", "كلغ", [24]),
                (21, "بسباس", "كلغ", [25]),
                (22, "فصوليا خضراء", "كلغ", [26]),
                (23, "برتقال موسمي", "كلغ", [27]),
                (24, "كيمنتين", "كلغ", [129, 28]),
                (25, "خس", "كلغ", [29]),
                (26, "اعشاب عطرية - نعناع، كسبرة، معدنوس، رند", "حزمة", [30]),
                (27, "برقوق", "كلغ", [31]),
                (28, "فرولة", "كلغ", [32]),
                (29, "بصل", "كلغ", [33]),
            ],
        },
        {
            "key": "groceries",
            "lot_name": "حصة : المواد الغذائية",
            "short_name": "المواد الغذائية",
            "default_supplier": "المؤسسة العمومية الاقتصادية لتوزيع وتعبئة المواد الغذائية EPE/DECOPA/SPA",
            "category_ids": [3, 6],
            "items": [
                (1, "قهوة معلبة كلغ", "كلغ", [34]),
                (2, "حليب غبرة كلغ", "كلغ", [35, 114]),
                (3, "سكر مبلور كلغ", "كلغ", [36]),
                (4, "زيت المائدة 5 لتر", "لتر", [39]),
                (5, "سميد كلغ", "كلغ", [40]),
                (6, "فرينة", "كلغ", [41]),
                (7, "ارز مفور", "كلغ", [42, 121]),
                (8, "لوبياء بيضاء", "كلغ", [43, 122]),
                (9, "عدس", "كلغ", [44]),
                (10, "حمص رقم 12", "كلغ", [45, 123]),
                (11, "كسكسي", "كلغ", [46]),
                (12, "عجائن غذائية كلغ", "كلغ", [47]),
                (13, "شخشوخة", "كلغ", [48]),
                (14, "فريك", "كلغ", [49]),
                (15, "شيكولا بودر", "كلغ", [37]),
                (16, "طون 65غ علبة", "علبة", [50]),
                (17, "مشماش جاف", "كلغ", [51]),
                (18, "ماء 0,50 ل", "قارورة", [52]),
                (19, "توابل كلغ", "كلغ", [53]),
                (20, "بطاطا مجمدة كلغ", "كلغ", [54]),
                (21, "جلبانة مجمدة كلغ", "كلغ", [55]),
                (22, "مربى كلغ", "كلغ", [38]),
                (23, "ذرة معلبة كلغ", "كلغ", [56]),
                (24, "طماطم 4/4 تركيز 28 %", "كلغ", [57]),
                (25, "ملح المائدة باليود كلغ", "كلغ", [58]),
                (26, "سردين معلب 120غ", "كلغ", [59]),
                (27, "زيتون مائدة كلغ", "كلغ", [60]),
                (28, "جامبو وحدة", "وحدة", [61]),
                (29, "عين البقرة جافة كلغ", "كلغ", [62]),
                (30, "عنب مجفف (زبيب) كلغ", "كلغ", [63]),
                (31, "زيتون بدون علف كلغ", "كلغ", [64]),
                (32, "مسحوق بطاطا", "كلغ", [65]),
                (33, "ديول 10 ورق علبة", "علبة", [66]),
                (34, "عصير الفواكه 20 سل", "وحدة", [67]),
                (35, "مرغرين نباتية 500 غ", "علبة", [68]),
                (36, "خل 75 سل", "قارورة", [69]),
                (37, "مطارد خردل 1 ل", "قارورة", [70]),
                (38, "ماء الزهر 1 ل", "قارورة", [71]),
                (39, "سمن كلغ", "كلغ", [72]),
                (40, "فطر معلب", "علبة", [73]),
                (41, "ورق اليمنيوم 200 م", "علبة", [74]),
                (42, "ورق غذائي شفاف 200م", "علبة", [75]),
            ],
        },
        {
            "key": "red_meat",
            "lot_name": "حصة : اللحوم الحمراء الطازجة",
            "short_name": "اللحوم الحمراء الطازجة",
            "default_supplier": "الجزائرية للحوم الحمراء EPE/ALVIAR",
            "category_ids": [],
            "items": [
                (1, "لحم العجل الطازج", "كلغ", [1]),
                (2, "لحم الخروف الطازج", "كلغ", [2]),
            ],
        },
        {
            "key": "white_meat",
            "lot_name": "حصة : اللحوم البيضاء",
            "short_name": "اللحوم البيضاء",
            "default_supplier": "EPE ONAB SPA",
            "category_ids": [],
            "items": [
                (1, "دجاج منزوع الاحشاء", "كلغ", [3]),
                (2, "البيض الطازج", "كلغ", [4]),
            ],
        },
        {
            "key": "fish",
            "lot_name": "حصة : السمك",
            "short_name": "السمك",
            "default_supplier": "حكوم مبروكة",
            "category_ids": [1],
            "items": [
                (1, "سمك البوقا الطازج", "كلغ", [85]),
                (2, "سمك الساورال الطازج", "كلغ", [86]),
                (3, "سمك السردين الطازج", "كلغ", [87]),
            ],
        },
        {
            "key": "bakery",
            "lot_name": "الحصة رقم: 01 الحلويات والكعك والخبز العادي والخبز المحسن",
            "short_name": "الحلويات والكعك والخبز العادي والخبز المحسن",
            "default_supplier": "",
            "category_ids": [5],
            "items": [
                (1, "خبز برغر", "وحدة", [88]),
                (2, "ميل فاي", "وحدة", [89]),
                (3, "بقلاوة", "وحدة", [90]),
                (4, "حلويات جافة (كروكي)", "وحدة", [91]),
                (5, "خبز محسن 250غ", "وحدة", [92]),
                (6, "زلابية", "وحدة", [93]),
                (7, "قلب اللوز", "وحدة", [94]),
                (8, "حلويات جافة (بتي فور)", "وحدة", [95]),
                (9, "خبز بشكولاط", "وحدة", [96]),
                (10, "هلاليات", "وحدة", [97]),
                (11, "خبز عادي 250غ", "خبزة", [98, 119]),
            ],
        },
    ]

    @staticmethod
    def _resolve_bakery_lot_name(residence_name: str = "", residence_code: str = "") -> str:
        """تحديد تسمية حصة الحلويات والخبز حسب التقسيم الجغرافي لجدول الأسعار الرسمي"""
        txt = f"{residence_name} {residence_code}"
        if any(k in txt for k in ("حساني", "دحمان", "الشيخ التلي", "RES-01", "RES-02", "RES-04")):
            return "الحصة رقم: 02 الحلويات والكعك والخبز العادي والخبز المحسن (فرشة)"
        if any(k in txt for k in ("العبيدي", "قربشي", "قريشي", "بن مالك", "لخضاري", "RES-03", "RES-05", "RES-06", "RES-07")):
            return "الحصة رقم: 03 الحلويات والكعك والخبز العادي والخبز المحسن (نعام)"
        return "الحصة رقم: 01 الحلويات والكعك والخبز العادي والخبز المحسن"

    def _ensure_lot_suppliers_table(self, conn) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lot_suppliers_config (
                residence_id INTEGER NOT NULL,
                lot_key TEXT NOT NULL,
                supplier_name TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (residence_id, lot_key)
            )
        """)

    def get_lot_suppliers_config(self, residence_id: Optional[int] = None) -> Dict[str, str]:
        """استرجاع أسماء الموردين لكل حصة للإقامة النشطة (الافتراضي من ملف Excel + أي تخصيص محفوظ)"""
        r_id = residence_id or self.residence_id
        defaults = {lot["key"]: lot["default_supplier"] for lot in self.EXCEL_INCOME_LOTS}
        with self.db.get_connection() as conn:
            self._ensure_lot_suppliers_table(conn)
            rows = conn.execute(
                "SELECT lot_key, supplier_name FROM lot_suppliers_config WHERE residence_id = ?",
                (r_id,)
            ).fetchall()
            for r in rows:
                if r["lot_key"] in defaults:
                    defaults[r["lot_key"]] = r["supplier_name"] or ""
        return defaults

    def save_lot_suppliers_config(self, mapping: Dict[str, str], residence_id: Optional[int] = None) -> None:
        """حفظ أسماء الموردين المخصصة للحصص لإقامة محددة"""
        r_id = residence_id or self.residence_id
        with self.db.get_connection() as conn:
            self._ensure_lot_suppliers_table(conn)
            for lot_key, supp_name in mapping.items():
                conn.execute("""
                    INSERT INTO lot_suppliers_config (residence_id, lot_key, supplier_name, updated_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(residence_id, lot_key) DO UPDATE SET
                        supplier_name = excluded.supplier_name,
                        updated_at = CURRENT_TIMESTAMP
                """, (r_id, lot_key, (supp_name or "").strip()))
            conn.commit()

    def get_income_situation_by_lot_supplier(
        self,
        start_date: str,
        end_date: str,
        lot_key: str = "ALL",
        supplier_filter: str = "ALL",
        residence_id: Optional[int] = None,
        hide_zero: bool = False,
    ) -> Dict[str, Any]:
        """
        حساب وضعية المدخولات (التوريد) للفترة [start_date .. end_date]
        موزعة حسب الحصص والموردين المعتمدين في ملف Excel الرسمي.
        """
        r_id = residence_id or self.residence_id
        if start_date > end_date:
            start_date, end_date = end_date, start_date

        suppliers_map = self.get_lot_suppliers_config(r_id)

        with self.db.get_connection() as conn:
            res_row = conn.execute(
                "SELECT id, code, name FROM residences WHERE id = ?",
                (r_id,)
            ).fetchone()
            res_name = res_row["name"] if res_row else "الإقامة الجامعية"
            res_code = res_row["code"] if res_row else ""

            art_rows = conn.execute("""
                SELECT a.id, a.name, a.unit, a.category_id, a.is_active,
                       COALESCE(ra.price_ttc, a.price_ttc, 0.0) as price_ttc
                FROM articles a
                LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ?
                ORDER BY a.id ASC
            """, (r_id,)).fetchall()
            arts_by_id = {r["id"]: dict(r) for r in art_rows}

            sup_rows = conn.execute("""
                SELECT article_id, COALESCE(SUM(qty_in), 0.0) as total_qty
                FROM stock_movements
                WHERE residence_id = ?
                  AND movement_type = 'SUPPLY_IN'
                  AND date BETWEEN ? AND ?
                GROUP BY article_id
            """, (r_id, start_date, end_date)).fetchall()
            qty_by_art = {r["article_id"]: float(r["total_qty"] or 0.0) for r in sup_rows}

        mapped_art_ids = set()
        for lot_def in self.EXCEL_INCOME_LOTS:
            for _, _, _, art_ids in lot_def["items"]:
                mapped_art_ids.update(art_ids)

        unmapped_by_cat: Dict[int, List[Dict[str, Any]]] = {}
        for aid, qty_val in qty_by_art.items():
            if aid not in mapped_art_ids and qty_val > 0 and aid in arts_by_id:
                art_info = arts_by_id[aid]
                cat_id = art_info.get("category_id") or 3
                unmapped_by_cat.setdefault(cat_id, []).append(art_info)

        lots_meta = []
        distinct_suppliers = []
        selected_lots = []
        grand_total_qty = 0.0
        grand_total_amount = 0.0

        for lot_def in self.EXCEL_INCOME_LOTS:
            l_key = lot_def["key"]
            l_name = (
                self._resolve_bakery_lot_name(res_name, res_code)
                if l_key == "bakery"
                else lot_def["lot_name"]
            )
            supp_name = suppliers_map.get(l_key, lot_def["default_supplier"]).strip()
            lots_meta.append({
                "key": l_key,
                "lot_name": l_name,
                "short_name": lot_def["short_name"],
                "supplier_name": supp_name,
            })
            if supp_name and supp_name not in distinct_suppliers:
                distinct_suppliers.append(supp_name)

            if lot_key and lot_key != "ALL" and l_key != lot_key:
                continue
            if supplier_filter and supplier_filter != "ALL":
                if supp_name != supplier_filter:
                    continue

            lot_items = []
            lot_total_qty = 0.0
            lot_total_amount = 0.0

            for num, disp_name, default_unit, art_ids in lot_def["items"]:
                primary_art = next((arts_by_id[aid] for aid in art_ids if aid in arts_by_id), None)
                unit = (primary_art["unit"] if (primary_art and primary_art.get("unit")) else default_unit)
                price_ttc = round(float(primary_art["price_ttc"]) if primary_art else 0.0, 2)
                qty = sum(qty_by_art.get(aid, 0.0) for aid in art_ids)
                amount = round(qty * price_ttc, 2)

                if hide_zero and abs(qty) < 1e-6:
                    continue

                lot_total_qty += qty
                lot_total_amount = round(lot_total_amount + amount, 2)
                lot_items.append({
                    "num": num,
                    "name": disp_name,
                    "unit": unit,
                    "qty": qty,
                    "price_ttc": price_ttc,
                    "amount": amount,
                })

            # إدراج أي مواد إضافية مستوردة أو مضافة يدوياً بها مدخولات في هذه الفترة
            next_num = len(lot_def["items"]) + 1
            for cat_id in lot_def.get("category_ids", []):
                for extra_art in unmapped_by_cat.get(cat_id, []):
                    aid = extra_art["id"]
                    qty = qty_by_art.get(aid, 0.0)
                    if qty <= 0:
                        continue
                    price_ttc = round(float(extra_art.get("price_ttc") or 0.0), 2)
                    amount = round(qty * price_ttc, 2)
                    lot_total_qty += qty
                    lot_total_amount = round(lot_total_amount + amount, 2)
                    lot_items.append({
                        "num": next_num,
                        "name": extra_art["name"],
                        "unit": extra_art.get("unit") or "كلغ",
                        "qty": qty,
                        "price_ttc": price_ttc,
                        "amount": amount,
                    })
                    next_num += 1

            grand_total_qty += lot_total_qty
            grand_total_amount = round(grand_total_amount + lot_total_amount, 2)

            selected_lots.append({
                "key": l_key,
                "lot_name": l_name,
                "short_name": lot_def["short_name"],
                "supplier_name": supp_name,
                "items": lot_items,
                "total_qty": lot_total_qty,
                "total_amount": lot_total_amount,
            })

        return {
            "residence_id": r_id,
            "residence_name": res_name,
            "start_date": start_date,
            "end_date": end_date,
            "lots_meta": lots_meta,
            "distinct_suppliers": distinct_suppliers,
            "lots": selected_lots,
            "grand_total_qty": grand_total_qty,
            "grand_total_amount": grand_total_amount,
        }

    # -------------------------------------------------------------
    # محرك المصالحة والتكامل التام بين الوصولات وسجل حركات المخزون
    # -------------------------------------------------------------
    @staticmethod
    def _ensure_reconciled_voucher(conn, tbl: str, residence_id: int, date_str: str, vtype: str, default_num: str, notes: str) -> int:
        """إيجاد أو إنشاء وصل إدخال/إخراج يربط حركات المخزون المستعادة بسند صالح دون تكرار الرقم"""
        if tbl == "entry_vouchers":
            if vtype in ("SUPPLIER", "SUPPLY"):
                row = conn.execute(
                    "SELECT id FROM entry_vouchers WHERE residence_id = ? AND date = ? AND voucher_type IN ('SUPPLIER', 'SUPPLY') ORDER BY id DESC LIMIT 1",
                    (residence_id, date_str)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM entry_vouchers WHERE residence_id = ? AND date = ? AND voucher_type = ? ORDER BY id DESC LIMIT 1",
                    (residence_id, date_str, vtype)
                ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM exit_vouchers WHERE residence_id = ? AND date = ? AND voucher_type = ? ORDER BY id DESC LIMIT 1",
                (residence_id, date_str, vtype)
            ).fetchone()
        if row:
            return int(row[0])

        vnum = default_num
        if conn.execute(f"SELECT 1 FROM {tbl} WHERE voucher_number = ?", (vnum,)).fetchone():
            vnum = f"{default_num}-R{residence_id}"
        if conn.execute(f"SELECT 1 FROM {tbl} WHERE voucher_number = ?", (vnum,)).fetchone():
            vnum = f"{vnum}-{abs(hash((residence_id, date_str, vtype))) % 10000}"

        if tbl == "entry_vouchers":
            cur = conn.execute(
                "INSERT INTO entry_vouchers (residence_id, voucher_number, date, voucher_type, delivery_note_ref, total_amount, notes) VALUES (?, ?, ?, ?, 'AUTO-RECONCILED', 0.0, ?)",
                (residence_id, vnum, date_str, vtype, notes)
            )
        else:
            cur = conn.execute(
                "INSERT INTO exit_vouchers (residence_id, voucher_number, date, voucher_type, total_amount, notes) VALUES (?, ?, ?, ?, 0.0, ?)",
                (residence_id, vnum, date_str, vtype, notes)
            )
        return int(cur.lastrowid)

    @classmethod
    def reconcile_residence_stock_in_conn(cls, conn, residence_id: int) -> Dict[str, int]:
        """
        مصالحـة وتكامل ثنائي الاتجاه 100% بين:
        - الوصولات (entry_vouchers / exit_vouchers) وسجلات الإتلاف (daily_waste_records)
        - سجل الحركات التراكمية (stock_movements)
        لمنع أي فجوة بين باقي المخزون في يوم D ومخزون أول مدة في يوم D+1.
        """
        stats = {"dedup_sm": 0, "ev_restored": 0, "ex_restored": 0, "sm_restored": 0, "waste_synced": 0}
        r_id = int(residence_id)

        # 0. إزالة أي حركات INITIAL متسللة تسبب تضاعف الرصيد الافتتاحي
        conn.execute("DELETE FROM stock_movements WHERE residence_id = ? AND movement_type = 'INITIAL'", (r_id,))

        # 1. حذف حركات stock_movements المكررة اليتيمة التي فقدت وصلها عند استبداله بوصل أحدث لنفس (اليوم، المادة، الصنف)
        dedup_groups = [
            ("exit_vouchers", ("KITCHEN",), ("BREAKFAST_OUT", "LUNCH_OUT", "DINNER_OUT", "KITCHEN_OUT"), "qty_out"),
            ("exit_vouchers", ("LOAN_OUT",), ("LOAN_OUT",), "qty_out"),
            ("exit_vouchers", ("WASTE",), ("WASTE_OUT",), "qty_out"),
            ("entry_vouchers", ("SUPPLIER", "SUPPLY"), ("SUPPLY_IN",), "qty_in"),
            ("entry_vouchers", ("LOAN_IN",), ("LOAN_IN",), "qty_in"),
        ]
        for v_tbl, v_types, sm_types, q_col in dedup_groups:
            sm_ph = ",".join("?" for _ in sm_types)
            vt_ph = ",".join("?" for _ in v_types)
            pairs = conn.execute(f"""
                SELECT date, article_id
                FROM stock_movements
                WHERE residence_id = ? AND movement_type IN ({sm_ph}) AND {q_col} > 0
                GROUP BY date, article_id
                HAVING COUNT(DISTINCT COALESCE(voucher_id, -1)) > 1
            """, (r_id, *sm_types)).fetchall()
            for p in pairs:
                d_str, aid = p[0], p[1]
                live_vids = {
                    int(r[0]) for r in conn.execute(
                        f"SELECT id FROM {v_tbl} WHERE residence_id = ? AND date = ? AND voucher_type IN ({vt_ph})",
                        (r_id, d_str, *v_types)
                    ).fetchall()
                }
                if not live_vids:
                    continue
                sm_vids = [
                    r[0] for r in conn.execute(f"""
                        SELECT DISTINCT voucher_id FROM stock_movements
                        WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type IN ({sm_ph}) AND {q_col} > 0
                    """, (r_id, d_str, aid, *sm_types)).fetchall()
                ]
                has_live_in_sm = any((v in live_vids) for v in sm_vids if v is not None)
                if not has_live_in_sm:
                    continue
                for sv in sm_vids:
                    if sv is None or sv not in live_vids:
                        if sv is None:
                            cur = conn.execute(f"""
                                DELETE FROM stock_movements
                                WHERE residence_id = ? AND date = ? AND article_id = ? AND voucher_id IS NULL AND movement_type IN ({sm_ph}) AND {q_col} > 0
                            """, (r_id, d_str, aid, *sm_types))
                        else:
                            cur = conn.execute(f"""
                                DELETE FROM stock_movements
                                WHERE residence_id = ? AND date = ? AND article_id = ? AND voucher_id = ? AND movement_type IN ({sm_ph}) AND {q_col} > 0
                            """, (r_id, d_str, aid, sv, *sm_types))
                        stats["dedup_sm"] += cur.rowcount

        # 2. استعادة بنود وصولات الدخول المفقودة انطلاقاً من حركات stock_movements الباقية
        sm_ins = conn.execute("""
            SELECT date, article_id,
                   CASE WHEN movement_type = 'LOAN_IN' THEN 'LOAN_IN' ELSE 'SUPPLIER' END AS vtype,
                   SUM(qty_in) AS q, MAX(unit_price) AS p
            FROM stock_movements
            WHERE residence_id = ? AND movement_type IN ('SUPPLY_IN', 'LOAN_IN') AND qty_in > 0
            GROUP BY date, article_id, CASE WHEN movement_type = 'LOAN_IN' THEN 'LOAN_IN' ELSE 'SUPPLIER' END
        """, (r_id,)).fetchall()
        for m in sm_ins:
            d_str, aid, vtype, sm_q, p = m[0], int(m[1]), m[2], float(m[3] or 0.0), float(m[4] or 0.0)
            if vtype == "SUPPLIER":
                v_q = float(conn.execute("""
                    SELECT COALESCE(SUM(evi.quantity), 0)
                    FROM entry_voucher_items evi JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                    WHERE ev.residence_id = ? AND ev.date = ? AND evi.article_id = ? AND ev.voucher_type IN ('SUPPLIER', 'SUPPLY')
                """, (r_id, d_str, aid)).fetchone()[0] or 0.0)
            else:
                v_q = float(conn.execute("""
                    SELECT COALESCE(SUM(evi.quantity), 0)
                    FROM entry_voucher_items evi JOIN entry_vouchers ev ON evi.voucher_id = ev.id
                    WHERE ev.residence_id = ? AND ev.date = ? AND evi.article_id = ? AND ev.voucher_type = 'LOAN_IN'
                """, (r_id, d_str, aid)).fetchone()[0] or 0.0)
            diff = sm_q - v_q
            if diff > 1e-4:
                suffix = "SUP" if vtype == "SUPPLIER" else "LOAN-IN"
                ev_id = cls._ensure_reconciled_voucher(
                    conn, "entry_vouchers", r_id, d_str, vtype,
                    f"BE-{r_id}-{d_str}-{suffix}", "وصل دخول مستعاد تلقائياً من حركات المخزون"
                )
                conn.execute("""
                    INSERT INTO entry_voucher_items (voucher_id, article_id, quantity, unit_price_ht, tva_rate, unit_price_ttc, total_price)
                    VALUES (?, ?, ?, 0.0, 0.0, ?, ?)
                """, (ev_id, aid, diff, p, round(diff * p, 2)))
                stats["ev_restored"] += 1

        # 3. استعادة بنود وصولات الإخراج (مطبخ / إعارة / إتلاف) من حركات stock_movements
        sm_outs = conn.execute("""
            SELECT date, article_id,
                   COALESCE(SUM(CASE WHEN movement_type = 'BREAKFAST_OUT' THEN qty_out ELSE 0 END), 0) AS bf,
                   COALESCE(SUM(CASE WHEN movement_type IN ('LUNCH_OUT', 'KITCHEN_OUT') THEN qty_out ELSE 0 END), 0) AS lu,
                   COALESCE(SUM(CASE WHEN movement_type = 'DINNER_OUT' THEN qty_out ELSE 0 END), 0) AS di,
                   COALESCE(SUM(CASE WHEN movement_type = 'LOAN_OUT' THEN qty_out ELSE 0 END), 0) AS lo,
                   MAX(unit_price) AS p
            FROM stock_movements
            WHERE residence_id = ? AND movement_type IN ('BREAKFAST_OUT', 'LUNCH_OUT', 'DINNER_OUT', 'KITCHEN_OUT', 'LOAN_OUT') AND qty_out > 0
            GROUP BY date, article_id
        """, (r_id,)).fetchall()
        for m in sm_outs:
            d_str, aid = m[0], int(m[1])
            sm_bf, sm_lu, sm_di, sm_lo = float(m[2] or 0.0), float(m[3] or 0.0), float(m[4] or 0.0), float(m[5] or 0.0)
            p = float(m[6] or 0.0)

            sm_k_tot = sm_bf + sm_lu + sm_di
            if sm_k_tot > 1e-4:
                ex_k = conn.execute("""
                    SELECT COALESCE(SUM(exi.qty_breakfast), 0), COALESCE(SUM(exi.qty_lunch), 0),
                           COALESCE(SUM(exi.qty_dinner), 0), COALESCE(SUM(exi.total_qty), 0)
                    FROM exit_voucher_items exi JOIN exit_vouchers ex ON exi.voucher_id = ex.id
                    WHERE ex.residence_id = ? AND ex.date = ? AND exi.article_id = ? AND ex.voucher_type = 'KITCHEN'
                """, (r_id, d_str, aid)).fetchone()
                ex_bf, ex_lu, ex_di, ex_tot = float(ex_k[0] or 0.0), float(ex_k[1] or 0.0), float(ex_k[2] or 0.0), float(ex_k[3] or 0.0)
                rem = sm_k_tot - ex_tot
                if rem > 1e-4:
                    a_bf = min(rem, max(0.0, sm_bf - ex_bf)); rem -= a_bf
                    a_lu = min(rem, max(0.0, sm_lu - ex_lu)); rem -= a_lu
                    a_di = min(rem, max(0.0, sm_di - ex_di)); rem -= a_di
                    if rem > 1e-4:
                        a_lu += rem
                    add_tot = a_bf + a_lu + a_di
                    ex_id = cls._ensure_reconciled_voucher(
                        conn, "exit_vouchers", r_id, d_str, "KITCHEN",
                        f"BS-{r_id}-{d_str}-KITCHEN", "استهلاك ورقة اليوم (مستعاد من الحركات)"
                    )
                    conn.execute("""
                        INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost)
                        VALUES (?, ?, ?, ?, ?, 0.0, ?, ?, ?)
                    """, (ex_id, aid, a_bf, a_lu, a_di, add_tot, p, round(add_tot * p, 2)))
                    stats["ex_restored"] += 1

            if sm_lo > 1e-4:
                ex_lo = float(conn.execute("""
                    SELECT COALESCE(SUM(exi.total_qty), 0)
                    FROM exit_voucher_items exi JOIN exit_vouchers ex ON exi.voucher_id = ex.id
                    WHERE ex.residence_id = ? AND ex.date = ? AND exi.article_id = ? AND ex.voucher_type = 'LOAN_OUT'
                """, (r_id, d_str, aid)).fetchone()[0] or 0.0)
                if sm_lo - ex_lo > 1e-4:
                    diff = sm_lo - ex_lo
                    ex_id = cls._ensure_reconciled_voucher(
                        conn, "exit_vouchers", r_id, d_str, "LOAN_OUT",
                        f"BS-{r_id}-{d_str}-LOAN-OUT", "إعارة مستعادة من حركات المخزون"
                    )
                    conn.execute("""
                        INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost)
                        VALUES (?, ?, 0.0, 0.0, 0.0, ?, ?, ?, ?)
                    """, (ex_id, aid, diff, diff, p, round(diff * p, 2)))
                    stats["ex_restored"] += 1

        # 4. مصالحة حركات الإتلاف الثلاثية (daily_waste_records == exit_vouchers WASTE == stock_movements WASTE_OUT)
        waste_keys = set()
        for r in conn.execute("SELECT date, article_id FROM daily_waste_records WHERE residence_id = ?", (r_id,)).fetchall():
            waste_keys.add((r[0], int(r[1])))
        for r in conn.execute("SELECT ex.date, exi.article_id FROM exit_voucher_items exi JOIN exit_vouchers ex ON exi.voucher_id = ex.id WHERE ex.residence_id = ? AND ex.voucher_type = 'WASTE'", (r_id,)).fetchall():
            waste_keys.add((r[0], int(r[1])))
        for r in conn.execute("SELECT date, article_id FROM stock_movements WHERE residence_id = ? AND movement_type = 'WASTE_OUT' AND qty_out > 0", (r_id,)).fetchall():
            waste_keys.add((r[0], int(r[1])))
        for d_str, aid in sorted(waste_keys):
            dw_q = float(conn.execute("SELECT COALESCE(SUM(quantity), 0) FROM daily_waste_records WHERE residence_id = ? AND date = ? AND article_id = ?", (r_id, d_str, aid)).fetchone()[0] or 0.0)
            ev_q = float(conn.execute("SELECT COALESCE(SUM(exi.total_qty), 0) FROM exit_voucher_items exi JOIN exit_vouchers ex ON exi.voucher_id = ex.id WHERE ex.residence_id = ? AND ex.date = ? AND exi.article_id = ? AND ex.voucher_type = 'WASTE'", (r_id, d_str, aid)).fetchone()[0] or 0.0)
            sm_q = float(conn.execute("SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type = 'WASTE_OUT'", (r_id, d_str, aid)).fetchone()[0] or 0.0)
            target_w = max(dw_q, ev_q, sm_q)
            if target_w <= 1e-4:
                continue
            p_row = conn.execute("SELECT COALESCE(ra.price_ttc, a.price_ttc, 0.0) FROM articles a LEFT JOIN residence_articles ra ON a.id = ra.article_id AND ra.residence_id = ? WHERE a.id = ?", (r_id, aid)).fetchone()
            p = float(p_row[0] or 0.0) if p_row else 0.0
            if target_w - dw_q > 1e-4:
                existing_dw = conn.execute("SELECT id, quantity FROM daily_waste_records WHERE residence_id = ? AND date = ? AND article_id = ?", (r_id, d_str, aid)).fetchone()
                if existing_dw:
                    conn.execute("UPDATE daily_waste_records SET quantity = ?, total_value = ? WHERE id = ?", (target_w, round(target_w * p, 2), existing_dw[0]))
                else:
                    conn.execute("INSERT INTO daily_waste_records (residence_id, date, article_id, quantity, unit_price_ttc, total_value, reason, notes) VALUES (?, ?, ?, ?, ?, ?, 'تالف', 'مزامنة الإتلاف تلقائياً')",
                                 (r_id, d_str, aid, target_w, p, round(target_w * p, 2)))
                stats["waste_synced"] += 1
            w_ex_id = cls._ensure_reconciled_voucher(conn, "exit_vouchers", r_id, d_str, "WASTE", f"BS-{r_id}-{d_str}-WASTE", "إتلاف ورقة اليوم")
            if target_w - ev_q > 1e-4:
                diff = target_w - ev_q
                conn.execute("INSERT INTO exit_voucher_items (voucher_id, article_id, qty_breakfast, qty_lunch, qty_dinner, qty_other, total_qty, unit_price_ttc, total_cost) VALUES (?, ?, 0.0, 0.0, 0.0, ?, ?, ?, ?)",
                             (w_ex_id, aid, diff, diff, p, round(diff * p, 2)))
                stats["ex_restored"] += 1
            if target_w - sm_q > 1e-4:
                diff = target_w - sm_q
                conn.execute("INSERT INTO stock_movements (residence_id, date, article_id, movement_type, voucher_id, qty_in, qty_out, unit_price, total_value, balance_after) VALUES (?, ?, ?, 'WASTE_OUT', ?, 0.0, ?, ?, ?, 0.0)",
                             (r_id, d_str, aid, w_ex_id, diff, p, round(diff * p, 2)))
                stats["sm_restored"] += 1

        # 5. استكمال حركات stock_movements الناقصة من وصولات الدخول والخروج السليمة
        ev_items_agg = conn.execute("""
            SELECT ev.date, evi.article_id,
                   CASE WHEN ev.voucher_type = 'LOAN_IN' THEN 'LOAN_IN' ELSE 'SUPPLY_IN' END AS mtype,
                   SUM(evi.quantity) AS vq, MAX(evi.unit_price_ttc) AS p, MAX(ev.id) AS vid
            FROM entry_voucher_items evi JOIN entry_vouchers ev ON evi.voucher_id = ev.id
            WHERE ev.residence_id = ? AND evi.quantity > 0
            GROUP BY ev.date, evi.article_id, CASE WHEN ev.voucher_type = 'LOAN_IN' THEN 'LOAN_IN' ELSE 'SUPPLY_IN' END
        """, (r_id,)).fetchall()
        for it in ev_items_agg:
            d_str, aid, mtype, v_q, p, vid = it[0], int(it[1]), it[2], float(it[3] or 0.0), float(it[4] or 0.0), int(it[5])
            sm_q = float(conn.execute(
                "SELECT COALESCE(SUM(qty_in), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type = ?",
                (r_id, d_str, aid, mtype)
            ).fetchone()[0] or 0.0)
            if v_q - sm_q > 1e-4:
                diff = v_q - sm_q
                conn.execute("""
                    INSERT INTO stock_movements (residence_id, date, article_id, movement_type, voucher_id, qty_in, qty_out, unit_price, total_value, balance_after)
                    VALUES (?, ?, ?, ?, ?, ?, 0.0, ?, ?, 0.0)
                """, (r_id, d_str, aid, mtype, vid, diff, p, round(diff * p, 2)))
                stats["sm_restored"] += 1

        ex_items_agg = conn.execute("""
            SELECT ex.date, exi.article_id, ex.voucher_type,
                   SUM(exi.qty_breakfast) AS bf, SUM(exi.qty_lunch) AS lu, SUM(exi.qty_dinner) AS di,
                   SUM(exi.total_qty) AS tot, MAX(exi.unit_price_ttc) AS p, MAX(ex.id) AS vid
            FROM exit_voucher_items exi JOIN exit_vouchers ex ON exi.voucher_id = ex.id
            WHERE ex.residence_id = ? AND exi.total_qty > 0 AND ex.voucher_type IN ('KITCHEN', 'LOAN_OUT')
            GROUP BY ex.date, exi.article_id, ex.voucher_type
        """, (r_id,)).fetchall()
        for it in ex_items_agg:
            d_str, aid, vtype = it[0], int(it[1]), it[2]
            v_bf, v_lu, v_di, v_tot = float(it[3] or 0.0), float(it[4] or 0.0), float(it[5] or 0.0), float(it[6] or 0.0)
            p, vid = float(it[7] or 0.0), int(it[8])
            if vtype == "KITCHEN":
                sm_bf = float(conn.execute("SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type = 'BREAKFAST_OUT'", (r_id, d_str, aid)).fetchone()[0] or 0.0)
                sm_lu = float(conn.execute("SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type IN ('LUNCH_OUT', 'KITCHEN_OUT')", (r_id, d_str, aid)).fetchone()[0] or 0.0)
                sm_di = float(conn.execute("SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type = 'DINNER_OUT'", (r_id, d_str, aid)).fetchone()[0] or 0.0)
                rem = v_tot - (sm_bf + sm_lu + sm_di)
                if rem > 1e-4:
                    for mtype, gap in [
                        ("BREAKFAST_OUT", max(0.0, v_bf - sm_bf)),
                        ("LUNCH_OUT", max(0.0, v_lu - sm_lu)),
                        ("DINNER_OUT", max(0.0, v_di - sm_di)),
                    ]:
                        add_q = min(rem, gap)
                        if add_q > 1e-4:
                            conn.execute("""
                                INSERT INTO stock_movements (residence_id, date, article_id, movement_type, voucher_id, qty_in, qty_out, unit_price, total_value, balance_after)
                                VALUES (?, ?, ?, ?, ?, 0.0, ?, ?, ?, 0.0)
                            """, (r_id, d_str, aid, mtype, vid, add_q, p, round(add_q * p, 2)))
                            rem -= add_q
                            stats["sm_restored"] += 1
                    if rem > 1e-4:
                        conn.execute("""
                            INSERT INTO stock_movements (residence_id, date, article_id, movement_type, voucher_id, qty_in, qty_out, unit_price, total_value, balance_after)
                            VALUES (?, ?, ?, 'LUNCH_OUT', ?, 0.0, ?, ?, ?, 0.0)
                        """, (r_id, d_str, aid, vid, rem, p, round(rem * p, 2)))
                        stats["sm_restored"] += 1
            else:
                sm_lo = float(conn.execute("SELECT COALESCE(SUM(qty_out), 0) FROM stock_movements WHERE residence_id = ? AND date = ? AND article_id = ? AND movement_type = 'LOAN_OUT'", (r_id, d_str, aid)).fetchone()[0] or 0.0)
                if v_tot - sm_lo > 1e-4:
                    diff = v_tot - sm_lo
                    conn.execute("""
                        INSERT INTO stock_movements (residence_id, date, article_id, movement_type, voucher_id, qty_in, qty_out, unit_price, total_value, balance_after)
                        VALUES (?, ?, ?, 'LOAN_OUT', ?, 0.0, ?, ?, ?, 0.0)
                    """, (r_id, d_str, aid, vid, diff, p, round(diff * p, 2)))
                    stats["sm_restored"] += 1

        # 6. استكمال مجاميع السندات المنشأة حديثاً وإعادة ضبط current_stock لكافة مواد الإقامة
        conn.execute("""
            UPDATE entry_vouchers
            SET total_amount = COALESCE((SELECT ROUND(SUM(total_price), 2) FROM entry_voucher_items WHERE voucher_id = entry_vouchers.id), 0.0)
            WHERE residence_id = ? AND COALESCE(total_amount, 0.0) = 0.0
        """, (r_id,))
        conn.execute("""
            UPDATE exit_vouchers
            SET total_amount = COALESCE((SELECT ROUND(SUM(total_cost), 2) FROM exit_voucher_items WHERE voucher_id = exit_vouchers.id), 0.0)
            WHERE residence_id = ? AND COALESCE(total_amount, 0.0) = 0.0
        """, (r_id,))
        conn.execute("""
            UPDATE residence_articles
            SET current_stock = COALESCE(initial_stock, 0.0) + COALESCE((
                SELECT SUM(qty_in) - SUM(qty_out)
                FROM stock_movements
                WHERE residence_id = ? AND article_id = residence_articles.article_id AND movement_type != 'INITIAL'
            ), 0.0)
            WHERE residence_id = ?
        """, (r_id, r_id))
        if r_id == 1:
            conn.execute("""
                UPDATE articles
                SET current_stock = COALESCE(initial_stock, 0.0) + COALESCE((
                    SELECT SUM(qty_in) - SUM(qty_out)
                    FROM stock_movements
                    WHERE residence_id = 1 AND article_id = articles.id AND movement_type != 'INITIAL'
                ), 0.0)
            """)
        return stats

    @classmethod
    def reconcile_conn_all_residences(cls, conn) -> Dict[int, Dict[str, int]]:
        """مصالحة وإصلاح تكامل المخزون والوصولات لكافة الإقامات داخل اتصال قاعدة بيانات قائم"""
        out: Dict[int, Dict[str, int]] = {}
        res_rows = conn.execute("SELECT id FROM residences ORDER BY id ASC").fetchall()
        for r in res_rows:
            rid = int(r[0])
            out[rid] = cls.reconcile_residence_stock_in_conn(conn, rid)
        return out

    def reconcile_all_stock(self) -> Dict[int, Dict[str, int]]:
        """تشغيل مصالحة شاملة لكافة الإقامات مع إبطال الكاش"""
        with self.db.get_connection() as conn:
            res = self.reconcile_conn_all_residences(conn)
            conn.commit()
        try:
            from core.cache_service import CacheService
            CacheService.invalidate_all()
        except Exception:
            pass
        return res
