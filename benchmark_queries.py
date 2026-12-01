import sqlite3
import time

DB_PATH = 'chicago_crime_m1.db'


def prepare_database(cursor):
    """Tạo Covering Index và cập nhật thống kê (ANALYZE) cho bộ tối ưu truy vấn SQLite."""
    cursor.execute("DROP INDEX IF EXISTS idx_incidents_iucr;")
    cursor.execute("DROP INDEX IF EXISTS idx_incidents_arrest;")
    cursor.execute("DROP INDEX IF EXISTS idx_incidents_iucr_arrest;")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_incidents_covering "
        "ON incidents(iucr, arrest, domestic);"
    )
    cursor.execute("ANALYZE;")


def get_query_pairs():
    """
    3 cặp truy vấn (Chưa tối ưu vs Đã tối ưu) cho WHERE, GROUP BY, HAVING.
    Mỗi cặp trả về cùng một tập kết quả (Output).
    """
    return [
        {
            "id": "1. WHERE",
            "title": "CẶP 1: TỐI ƯU MỆNH ĐỀ WHERE (Chỉ khác nhau ở mệnh đề WHERE)",
            "reason": (
                "Loại bỏ các hàm bọc cột (SUBSTR, LOWER, CAST) làm mất tính SARGable. "
                "So sánh trực tiếp trên cột gốc giúp SQLite dùng Covering Index thay vì quét toàn bảng."
            ),
            "slow": """
                SELECT ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                WHERE SUBSTR(i.iucr, 1, 4) = '0486'
                  AND LOWER(CAST(i.arrest AS TEXT)) = '1'
                GROUP BY ct.primary_type
                ORDER BY total_cases DESC, ct.primary_type ASC;
            """,
            "fast": """
                SELECT ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                WHERE i.iucr = '0486'
                  AND i.arrest = 1
                GROUP BY ct.primary_type
                ORDER BY total_cases DESC, ct.primary_type ASC;
            """
        },
        {
            "id": "2. GROUP BY",
            "title": "CẶP 2: TỐI ƯU MỆNH ĐỀ GROUP BY (Chỉ khác nhau ở mệnh đề GROUP BY)",
            "reason": (
                "Vì iucr là khóa chính của crime_types (xác định duy nhất primary_type), "
                "việc đưa ct.primary_type lên đầu GROUP BY là dư thừa và buộc SQLite tạo Temp B-Tree "
                "để sắp xếp chuỗi trên 2.88 triệu dòng. Gom nhóm chỉ theo khóa chỉ mục i.iucr "
                "giúp đọc trực tiếp dữ liệu đã sắp xếp sẵn từ Index."
            ),
            "slow": """
                SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                GROUP BY ct.primary_type, i.iucr
                ORDER BY total_cases DESC, i.iucr ASC;
            """,
            "fast": """
                SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                GROUP BY i.iucr
                ORDER BY total_cases DESC, i.iucr ASC;
            """
        },
        {
            "id": "3. HAVING",
            "title": "CẶP 3: TỐI ƯU MỆNH ĐỀ HAVING (Đẩy điều kiện lọc dòng lên WHERE)",
            "reason": (
                "HAVING chạy sau GROUP BY nên nếu đặt điều kiện lọc cấp độ dòng (iucr, arrest, domestic) "
                "ở HAVING, hệ thống phải gom nhóm toàn bộ 2.88 triệu bản ghi trước rồi mới loại bỏ. "
                "Đẩy các điều kiện này lên WHERE giúp lọc sớm bằng Index, chỉ giữ COUNT(*) > 500 ở HAVING."
            ),
            "slow": """
                SELECT iucr, COUNT(*) AS total_cases
                FROM incidents
                GROUP BY iucr, arrest, domestic
                HAVING iucr = '0486'
                   AND arrest = 1
                   AND domestic = 1
                   AND COUNT(*) > 500
                ORDER BY total_cases DESC, iucr ASC;
            """,
            "fast": """
                SELECT iucr, COUNT(*) AS total_cases
                FROM incidents
                WHERE iucr = '0486'
                  AND arrest = 1
                  AND domestic = 1
                GROUP BY iucr
                HAVING COUNT(*) > 500
                ORDER BY total_cases DESC, iucr ASC;
            """
        }
    ]


def get_query_plan(cursor, sql):
    """Lấy kế hoạch thực thi (EXPLAIN QUERY PLAN) của SQLite."""
    rows = cursor.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    return " -> ".join(row[3] for row in rows)


def measure_query(cursor, sql, runs=3):
    """Chạy nháp 1 lần làm nóng cache, sau đó đo 3 lần và lấy thời gian tốt nhất (giây)."""
    result = cursor.execute(sql).fetchall()
    best_time = float('inf')

    for _ in range(runs):
        start = time.perf_counter()
        result = cursor.execute(sql).fetchall()
        elapsed = time.perf_counter() - start
        if elapsed < best_time:
            best_time = elapsed

    return best_time, result


def main():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    total_rows = cursor.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    print(f"Database: {DB_PATH} | Tổng số bản ghi bảng incidents: {total_rows:,} dòng")
    print("Đang khởi tạo Covering Index và cập nhật thống kê ANALYZE...")
    prepare_database(cursor)
    conn.commit()

    pairs = get_query_pairs()
    summary = []

    for item in pairs:
        print("\n" + "=" * 86)
        print(item["title"])
        print(f"Cơ sở lý thuyết: {item['reason']}")
        print("-" * 86)

        plan_slow = get_query_plan(cursor, item["slow"])
        plan_fast = get_query_plan(cursor, item["fast"])

        t_slow, res_slow = measure_query(cursor, item["slow"])
        t_fast, res_fast = measure_query(cursor, item["fast"])

        is_same = (res_slow == res_fast)
        pct_faster = ((t_slow - t_fast) / t_slow) * 100 if t_slow > 0 else 0.0
        ratio = (t_slow / t_fast) if t_fast > 0 else 0.0

        print(f"  [1] Thời gian câu CHƯA tối ưu : {t_slow:.4f} giây")
        print(f"      Query Plan (Slow)         : {plan_slow}")
        print(f"  [2] Thời gian câu ĐÃ tối ưu   : {t_fast:.4f} giây")
        print(f"      Query Plan (Fast)         : {plan_fast}")
        print(f"  [3] Mức cải thiện hiệu năng   : Nhanh hơn {pct_faster:.2f}% (gấp {ratio:.2f}x)")
        print(f"  [4] Kiểm tra Output khớp nhau : {is_same} (Tổng số dòng kết quả: {len(res_fast)})")
        print("  [5] Đối chiếu 3 dòng Output đầu tiên:")
        for idx in range(min(3, len(res_fast))):
            print(f"      Dòng {idx + 1}: Slow={res_slow[idx]}  ==  Fast={res_fast[idx]}")

        summary.append((item["id"], t_slow, t_fast, pct_faster, ratio, is_same))

    print("\n" + "=" * 86)
    print("BẢNG TỔNG HỢP KẾT QUẢ BENCHMARK")
    print("=" * 86)
    print(f"{'Mệnh đề':<15} | {'Chậm (s)':<10} | {'Nhanh (s)':<10} | {'Cải thiện':<20} | {'Khớp Output?'}")
    print("-" * 86)
    for q_id, t_s, t_f, pct, r, ok in summary:
        imp_text = f"{pct:.1f}% (gấp {r:.2f}x)"
        print(f"{q_id:<15} | {t_s:<10.4f} | {t_f:<10.4f} | {imp_text:<20} | {ok}")

    conn.close()


if __name__ == "__main__":
    main()