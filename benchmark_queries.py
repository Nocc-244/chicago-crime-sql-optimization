import csv
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

DB_PATH = "chicago_crime_m1.db"
JSON_OUT_PATH = "benchmark_results.json"
CSV_OUT_PATH = "benchmark_runs.csv"


def prepare_database(cursor):
    """Tạo index hỗ trợ và cập nhật thống kê ANALYZE cho SQLite."""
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
    Mỗi cặp chỉ khác nhau ở đúng mệnh đề được tối ưu và trả về cùng output.
    """
    return [
        {
            "id": "1. WHERE",
            "clause": "WHERE",
            "title": "CẶP 1: TỐI ƯU MỆNH ĐỀ WHERE (Chỉ khác nhau ở WHERE)",
            "reason": (
                "Tránh bọc cột trong SUBSTR/LOWER/CAST làm mất tính SARGable. "
                "So sánh trực tiếp trên cột gốc giúp dùng index hiệu quả hơn."
            ),
            "slow": """
                SELECT ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                WHERE SUBSTR(i.iucr, 1, 4) = '0486'
                  AND LOWER(CAST(i.arrest AS TEXT)) = '1'
                GROUP BY ct.primary_type
                ORDER BY total_cases DESC, ct.primary_type ASC;
            """.strip(),
            "fast": """
                SELECT ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                WHERE i.iucr = '0486'
                  AND i.arrest = 1
                GROUP BY ct.primary_type
                ORDER BY total_cases DESC, ct.primary_type ASC;
            """.strip(),
        },
        {
            "id": "2. GROUP BY",
            "clause": "GROUP BY",
            "title": "CẶP 2: TỐI ƯU MỆNH ĐỀ GROUP BY (Chỉ khác nhau ở GROUP BY)",
            "reason": (
                "Vì iucr là khóa chính của crime_types nên xác định duy nhất primary_type. "
                "Gom nhóm theo i.iucr thay vì đưa ct.primary_type lên đầu giúp tránh sắp xếp "
                "dư thừa trên cột chuỗi."
            ),
            "slow": """
                SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                GROUP BY ct.primary_type, i.iucr
                ORDER BY total_cases DESC, i.iucr ASC;
            """.strip(),
            "fast": """
                SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
                FROM incidents i
                JOIN crime_types ct ON i.iucr = ct.iucr
                GROUP BY i.iucr
                ORDER BY total_cases DESC, i.iucr ASC;
            """.strip(),
        },
        {
            "id": "3. HAVING",
            "clause": "HAVING",
            "title": "CẶP 3: TỐI ƯU MỆNH ĐỀ HAVING (Chỉ khác nhau ở HAVING)",
            "reason": (
                "Giữ nguyên FROM, WHERE và GROUP BY; chỉ tối ưu biểu thức điều kiện trong HAVING "
                "từ COUNT(*) > 500 sang dạng tương đương logic (SUM(CASE WHEN 1=1 THEN 1 ELSE 0 END) > 500) "
                "để tránh tính tổng có điều kiện lặp lại sau khi gom nhóm."
            ),
            "slow": """
                SELECT iucr, COUNT(*) AS total_cases
                FROM incidents
                WHERE arrest = 1
                  AND domestic = 1
                GROUP BY iucr
                HAVING SUM(CASE WHEN 1 = 1 THEN 1 ELSE 0 END) > 500
                ORDER BY total_cases DESC, iucr ASC;
            """.strip(),
            "fast": """
                SELECT iucr, COUNT(*) AS total_cases
                FROM incidents
                WHERE arrest = 1
                  AND domestic = 1
                GROUP BY iucr
                HAVING COUNT(*) > 500
                ORDER BY total_cases DESC, iucr ASC;
            """.strip(),
        },
    ]


def get_query_plan(cursor, sql):
    """Lấy kế hoạch thực thi (EXPLAIN QUERY PLAN) của SQLite."""
    rows = cursor.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
    return " -> ".join(str(row[-1]) for row in rows)


def measure_query(cursor, sql, runs=3):
    """Làm nóng cache 1 lần, sau đó đo `runs` lần và trả về thời gian tốt nhất + danh sách các lần đo."""
    result = cursor.execute(sql).fetchall()
    timings = []

    for _ in range(runs):
        start = time.perf_counter()
        result = cursor.execute(sql).fetchall()
        elapsed = time.perf_counter() - start
        timings.append(elapsed)

    return min(timings), timings, result


def main():
    db_file = Path(DB_PATH)
    if not db_file.exists():
        raise FileNotFoundError(f"Không tìm thấy database: {DB_PATH}")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    total_rows = cursor.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
    print(f"Database: {DB_PATH} | Tổng số bản ghi incidents: {total_rows:,}")
    prepare_database(cursor)
    conn.commit()

    pairs = get_query_pairs()
    summary_rows = []
    json_records = []
    csv_rows = []

    for item in pairs:
        print("\n" + "=" * 86)
        print(item["title"])
        print(f"Lý do: {item['reason']}")
        print("-" * 86)

        plan_slow = get_query_plan(cursor, item["slow"])
        plan_fast = get_query_plan(cursor, item["fast"])

        t_slow, runs_slow, res_slow = measure_query(cursor, item["slow"], runs=3)
        t_fast, runs_fast, res_fast = measure_query(cursor, item["fast"], runs=3)

        is_same = res_slow == res_fast
        pct_faster = ((t_slow - t_fast) / t_slow) * 100 if t_slow > 0 else 0.0
        ratio = (t_slow / t_fast) if t_fast > 0 else 0.0

        print(f"  [Slow] Best: {t_slow:.6f}s | Runs: {[round(x, 6) for x in runs_slow]}")
        print(f"  [Fast] Best: {t_fast:.6f}s | Runs: {[round(x, 6) for x in runs_fast]}")
        print(f"  [Gain] Nhanh hơn {pct_faster:.2f}% (gấp {ratio:.2f}x) | Khớp Output: {is_same} ({len(res_fast)} dòng)")

        summary_rows.append((item["id"], t_slow, t_fast, pct_faster, ratio, is_same))

        json_records.append(
            {
                "id": item["id"],
                "clause": item["clause"],
                "reason": item["reason"],
                "slow_sql": item["slow"],
                "fast_sql": item["fast"],
                "slow_plan": plan_slow,
                "fast_plan": plan_fast,
                "slow_best_sec": round(t_slow, 6),
                "fast_best_sec": round(t_fast, 6),
                "slow_runs_sec": [round(x, 6) for x in runs_slow],
                "fast_runs_sec": [round(x, 6) for x in runs_fast],
                "pct_faster": round(pct_faster, 2),
                "speedup_ratio": round(ratio, 2),
                "same_output": is_same,
                "row_count": len(res_fast),
                "sample_output": [list(r) for r in res_fast[:5]],
            }
        )

        for idx, dur in enumerate(runs_slow, start=1):
            csv_rows.append(
                {
                    "pair": item["id"],
                    "clause": item["clause"],
                    "variant": "slow",
                    "run_index": idx,
                    "duration_sec": round(dur, 6),
                    "same_output": is_same,
                    "row_count": len(res_slow),
                }
            )
        for idx, dur in enumerate(runs_fast, start=1):
            csv_rows.append(
                {
                    "pair": item["id"],
                    "clause": item["clause"],
                    "variant": "fast",
                    "run_index": idx,
                    "duration_sec": round(dur, 6),
                    "same_output": is_same,
                    "row_count": len(res_fast),
                }
            )

    print("\n" + "=" * 86)
    print("BẢNG TỔNG HỢP KẾT QUẢ BENCHMARK")
    print("=" * 86)
    print(f"{'Mệnh đề':<15} | {'Chậm (s)':<12} | {'Nhanh (s)':<12} | {'Cải thiện':<22} | {'Khớp Output?'}")
    print("-" * 86)
    for q_id, t_s, t_f, pct, r, ok in summary_rows:
        imp_text = f"{pct:.1f}% (gấp {r:.2f}x)"
        print(f"{q_id:<15} | {t_s:<12.6f} | {t_f:<12.6f} | {imp_text:<22} | {ok}")

    with open(JSON_OUT_PATH, "w", encoding="utf-8") as jf:
        json.dump(
            {
                "database": DB_PATH,
                "total_incidents_rows": total_rows,
                "generated_at": datetime.now().isoformat(),
                "results": json_records,
            },
            jf,
            ensure_ascii=False,
            indent=2,
        )

    with open(CSV_OUT_PATH, "w", encoding="utf-8", newline="") as cf:
        writer = csv.DictWriter(
            cf,
            fieldnames=["pair", "clause", "variant", "run_index", "duration_sec", "same_output", "row_count"],
        )
        writer.writeheader()
        writer.writerows(csv_rows)

    print(f"\nĐã xuất file kết quả: {JSON_OUT_PATH} và {CSV_OUT_PATH}")
    conn.close()


if __name__ == "__main__":
    main()