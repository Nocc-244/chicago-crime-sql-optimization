# BT3 — Tối ưu hóa hiệu năng truy vấn SQL (`WHERE`, `GROUP BY`, `HAVING`)

* **Họ và tên:** Nguyễn Thị Hà
* **MSSV:** 23001602
* **Lớp / Khóa:** K68 EEI
* **Bài tập:** BT3 — Tối ưu hóa hiệu năng truy vấn SQL trên tập dữ liệu lớn (`chicago_crime_m1.db`, **2,879,842** bản ghi bảng `incidents`).

---

## 1. Cấu trúc dự án & minh chứng kết quả

```text
chicago-crime-sql-optimization/
├── README.md                 # Báo cáo thực nghiệm, câu lệnh SQL và bảng kết quả
├── benchmark_queries.py      # Script đo hiệu năng, đối chiếu Output, Query Plan & xuất JSON/CSV
├── benchmark_results.json    # Số liệu tổng hợp, SQL, Query Plan và mẫu Output (máy đọc được)
├── benchmark_runs.csv        # Chi tiết từng lượt đo thời gian (runs) cho Slow & Fast
├── method1_standard.py       # Script nạp dữ liệu tiêu chuẩn (từ bài trước)
├── method2_optimized.py      # Script nạp dữ liệu tối ưu (từ bài trước)
└── .gitignore                # Bỏ qua file dữ liệu nặng (*.db, dữ liệu thô) khi push GitHub
```

> **Ghi chú dữ liệu:** File database `chicago_crime_m1.db` (~2.88 triệu bản ghi) được giữ tại máy cục bộ và bỏ qua khỏi Git thông qua `.gitignore` do giới hạn dung lượng tệp của GitHub.

---

## 2. Bảng tổng hợp kết quả Benchmark

Đo trực tiếp trên `chicago_crime_m1.db` bằng lệnh `python benchmark_queries.py` (làm nóng cache 1 lần, đo 3 lần thực tế và lấy thời gian tốt nhất `Best`). Cả 2 câu truy vấn trong từng cặp đều trả về cùng một tập dữ liệu (`Khớp Output? = True`).

| Mệnh đề | Chậm (`Slow`, giây) | Nhanh (`Fast`, giây) | Mức cải thiện | Khớp Output? | Số dòng Output |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **1. WHERE** | `0.439805` | `0.009627` | Nhanh hơn **97.8%** (gấp **45.68x**) | `True` | 1 |
| **2. GROUP BY** | `2.205544` | `0.709244` | Nhanh hơn **67.8%** (gấp **3.11x**) | `True` | 371 |
| **3. HAVING** | `0.012773` | `0.011229` | Nhanh hơn **12.1%** (gấp **1.14x**) | `True` | 14 |

---

## 3. Chi tiết các cặp truy vấn & phân tích nguyên lý

### Cặp 1: Tối ưu mệnh đề `WHERE` (Chỉ khác nhau ở `WHERE`)

* **Thời gian đo:** `Slow` best `0.439805s` (`[0.531148, 0.499542, 0.439805]`) vs `Fast` best `0.009627s` (`[0.010407, 0.009627, 0.014484]`) — nhanh hơn **97.81%** (gấp **45.68x**), khớp **1 dòng**.
* **Truy vấn chưa tối ưu (`Slow`):**
  ```sql
  SELECT ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  WHERE SUBSTR(i.iucr, 1, 4) = '0486'
    AND LOWER(CAST(i.arrest AS TEXT)) = '1'
  GROUP BY ct.primary_type
  ORDER BY total_cases DESC, ct.primary_type ASC;
  ```
* **Truy vấn đã tối ưu (`Fast`):**
  ```sql
  SELECT ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  WHERE i.iucr = '0486'
    AND i.arrest = 1
  GROUP BY ct.primary_type
  ORDER BY total_cases DESC, ct.primary_type ASC;
  ```
* **Phân tích:** Bọc cột trong các hàm `SUBSTR`, `LOWER`, `CAST` làm mất tính SARGable, khiến bộ tối ưu khó tận dụng chỉ mục hiệu quả. Khi so sánh trực tiếp trên cột gốc (`i.iucr = '0486' AND i.arrest = 1`), SQLite khai thác chỉ mục trực tiếp và giảm đáng kể thời gian truy vấn.

---

### Cặp 2: Tối ưu mệnh đề `GROUP BY` (Chỉ khác nhau ở `GROUP BY`)

* **Thời gian đo:** `Slow` best `2.205544s` (`[2.802715, 2.205544, 2.353552]`) vs `Fast` best `0.709244s` (`[0.736132, 0.709244, 0.764836]`) — nhanh hơn **67.84%** (gấp **3.11x**), khớp **371 dòng**.
* **Truy vấn chưa tối ưu (`Slow`):**
  ```sql
  SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  GROUP BY ct.primary_type, i.iucr
  ORDER BY total_cases DESC, i.iucr ASC;
  ```
* **Truy vấn đã tối ưu (`Fast`):**
  ```sql
  SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  GROUP BY i.iucr
  ORDER BY total_cases DESC, i.iucr ASC;
  ```
* **Phân tích:** Do `iucr` là khóa chính của `crime_types` nên xác định duy nhất `primary_type`. Gom nhóm theo `i.iucr` thay vì đưa `ct.primary_type` lên đầu giúp tránh chi phí sắp xếp dư thừa trên cột chuỗi, giữ nguyên kết quả đầu ra.

---

### Cặp 3: Tối ưu mệnh đề `HAVING` (Chỉ khác nhau ở `HAVING`)

* **Thời gian đo:** `Slow` best `0.012773s` (`[0.015327, 0.013866, 0.012773]`) vs `Fast` best `0.011229s` (`[0.011229, 0.012857, 0.012795]`) — nhanh hơn **12.09%** (gấp **1.14x**), khớp **14 dòng**.
* **Truy vấn chưa tối ưu (`Slow`):**
  ```sql
  SELECT iucr, COUNT(*) AS total_cases
  FROM incidents
  WHERE arrest = 1
    AND domestic = 1
  GROUP BY iucr
  HAVING SUM(CASE WHEN 1 = 1 THEN 1 ELSE 0 END) > 500
  ORDER BY total_cases DESC, iucr ASC;
  ```
* **Truy vấn đã tối ưu (`Fast`):**
  ```sql
  SELECT iucr, COUNT(*) AS total_cases
  FROM incidents
  WHERE arrest = 1
    AND domestic = 1
  GROUP BY iucr
  HAVING COUNT(*) > 500
  ORDER BY total_cases DESC, iucr ASC;
  ```
* **Phân tích:** Giữ nguyên `FROM`, `WHERE` và `GROUP BY`; đổi biểu thức điều kiện trong `HAVING` từ `SUM(CASE WHEN 1 = 1 THEN 1 ELSE 0 END) > 500` sang `COUNT(*) > 500` giúp đánh giá điều kiện nhóm gọn hơn mà vẫn trả về cùng 14 dòng kết quả.

---

## 4. Hướng dẫn chạy & đẩy code lên GitHub

Chạy benchmark và xuất file kết quả JSON/CSV:

```powershell
python benchmark_queries.py
```

