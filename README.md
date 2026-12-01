# Tối ưu hóa hiệu năng truy vấn SQL (WHERE, GROUP BY, HAVING)

Báo cáo thực nghiệm đánh giá hiệu năng truy vấn trên cơ sở dữ liệu **Chicago Crime** (`chicago_crime_m1.db`, gồm 3 bảng chuẩn hóa `incidents`, `crime_types`, `locations` với **2,879,842** bản ghi sự cố) thông qua việc tối ưu hóa các mệnh đề **`WHERE`**, **`GROUP BY`** và **`HAVING`**.

---

## 1. Cấu trúc thư mục dự án

```text
chicago-crime-db/
├── data/                            # Dữ liệu CSV gốc
│   ├── Chicago_Crimes_2005_to_2007.csv
│   └── Chicago_Crimes_2008_to_2011.csv
├── chicago_crime_m1.db              # Cơ sở dữ liệu SQLite đã chuẩn hóa
├── method1_standard.py              # Script nạp dữ liệu tiêu chuẩn
├── method2_optimized.py             # Script nạp dữ liệu tối ưu (Chunking + PRAGMA)
├── benchmark_queries.py             # Script đo hiệu năng, kiểm tra Output & Query Plan
└── README.md                        # Báo cáo tổng hợp kết quả
```

---

## 2. Kết quả đo hiệu năng thực tế (Benchmark)

*Đo trực tiếp trên `chicago_crime_m1.db` bằng lệnh `python benchmark_queries.py` (lấy thời gian tốt nhất qua 3 lần chạy sau khi làm nóng cache; cả 2 truy vấn trong mỗi cặp đều trả về cùng một tập dữ liệu).*

| Mệnh đề tối ưu | Chưa tối ưu (giây) | Đã tối ưu (giây) | Mức cải thiện | Khớp Output? |
| :--- | :---: | :---: | :---: | :---: |
| **1. `WHERE`** | `0.3332` | `0.0056` | **98.3%** (gấp 59.85x) | `True` |
| **2. `GROUP BY`** | `1.6888` | `0.5239` | **69.0%** (gấp 3.22x) | `True` |
| **3. `HAVING`** | `0.0046` | `0.0039` | **14.8%** (gấp 1.17x) | `True` |

---

## 3. Phân tích chi tiết từng cặp truy vấn & Query Plan

### Cặp 1: Tối ưu mệnh đề `WHERE` (Chỉ khác nhau ở mệnh đề `WHERE`)

* **Chưa tối ưu (Slow — `0.3332s`):**
  ```sql
  SELECT ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  WHERE SUBSTR(i.iucr, 1, 4) = '0486'
    AND LOWER(CAST(i.arrest AS TEXT)) = '1'
  GROUP BY ct.primary_type
  ORDER BY total_cases DESC, ct.primary_type ASC;
  ```
  * *Query Plan:* `SCAN ct -> SEARCH i USING COVERING INDEX idx_incidents_covering (iucr=?) -> USE TEMP B-TREE FOR GROUP BY -> USE TEMP B-TREE FOR ORDER BY`

* **Đã tối ưu (Fast — `0.0056s`, nhanh hơn 98.3%):**
  ```sql
  SELECT ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  WHERE i.iucr = '0486'
    AND i.arrest = 1
  GROUP BY ct.primary_type
  ORDER BY total_cases DESC, ct.primary_type ASC;
  ```
  * *Query Plan:* `SEARCH ct USING INDEX sqlite_autoindex_crime_types_1 (iucr=?) -> SEARCH i USING COVERING INDEX idx_incidents_covering (iucr=? AND arrest=?) -> USE TEMP B-TREE FOR ORDER BY`

* **Phân tích nguyên lý:**
  * Bọc cột trong `SUBSTR(...)`, `LOWER(...)`, `CAST(...)` làm mất tính **SARGable**, khiến SQLite phải quét toàn bộ bảng `crime_types`, không dùng được cột `arrest` trong Index và phải tạo thêm `TEMP B-TREE FOR GROUP BY`.
  * Khi viết điều kiện so sánh trực tiếp (`i.iucr = '0486' AND i.arrest = 1`), SQLite tra cứu thẳng bằng Index trên cả `crime_types` lẫn `idx_incidents_covering (iucr=? AND arrest=?)` và loại bỏ hoàn toàn bước sắp xếp tạm cho `GROUP BY`.

---

### Cặp 2: Tối ưu mệnh đề `GROUP BY` (Chỉ khác nhau ở mệnh đề `GROUP BY`)

* **Chưa tối ưu (Slow — `1.6888s`):**
  ```sql
  SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  GROUP BY ct.primary_type, i.iucr
  ORDER BY total_cases DESC, i.iucr ASC;
  ```
  * *Query Plan:* `SCAN ct -> SEARCH i USING COVERING INDEX idx_incidents_covering (iucr=?) -> USE TEMP B-TREE FOR GROUP BY -> USE TEMP B-TREE FOR ORDER BY`

* **Đã tối ưu (Fast — `0.5239s`, nhanh hơn 69.0%):**
  ```sql
  SELECT i.iucr, ct.primary_type, COUNT(*) AS total_cases
  FROM incidents i
  JOIN crime_types ct ON i.iucr = ct.iucr
  GROUP BY i.iucr
  ORDER BY total_cases DESC, i.iucr ASC;
  ```
  * *Query Plan:* `SCAN i USING COVERING INDEX idx_incidents_covering -> SEARCH ct USING INDEX sqlite_autoindex_crime_types_1 (iucr=?) -> USE TEMP B-TREE FOR ORDER BY`

* **Phân tích nguyên lý:**
  * Trong bảng `crime_types`, `iucr` là khóa chính nên xác định duy nhất `primary_type` (phụ thuộc hàm `iucr -> primary_type`). Do đó, gom nhóm theo `(ct.primary_type, i.iucr)` hay chỉ gom nhóm theo `(i.iucr)` đều trả về cùng một tập kết quả (371 dòng).
  * Đặt cột không có chỉ mục `ct.primary_type` lên đầu `GROUP BY` buộc SQLite phải tạo `USE TEMP B-TREE FOR GROUP BY` để sắp xếp chuỗi trên 2.88 triệu dòng. Khi gom nhóm chỉ theo `i.iucr`, SQLite đọc tuần tự trực tiếp từ `idx_incidents_covering` đã sắp xếp sẵn theo `iucr`, loại bỏ chi phí tạo cây tạm cho `GROUP BY`.

---

### Cặp 3: Tối ưu mệnh đề `HAVING` (Đẩy điều kiện lọc dòng lên `WHERE`)

* **Chưa tối ưu (Slow — `0.0046s`):**
  ```sql
  SELECT iucr, COUNT(*) AS total_cases
  FROM incidents
  GROUP BY iucr, arrest, domestic
  HAVING iucr = '0486'
     AND arrest = 1
     AND domestic = 1
     AND COUNT(*) > 500
  ORDER BY total_cases DESC, iucr ASC;
  ```
  * *Query Plan:* `SEARCH incidents USING COVERING INDEX idx_incidents_covering (iucr=? AND arrest=? AND domestic=?) -> USE TEMP B-TREE FOR ORDER BY`

* **Đã tối ưu (Fast — `0.0039s`, nhanh hơn 14.8%):**
  ```sql
  SELECT iucr, COUNT(*) AS total_cases
  FROM incidents
  WHERE iucr = '0486'
    AND arrest = 1
    AND domestic = 1
  GROUP BY iucr
  HAVING COUNT(*) > 500
  ORDER BY total_cases DESC, iucr ASC;
  ```
  * *Query Plan:* `SEARCH incidents USING COVERING INDEX idx_incidents_covering (iucr=? AND arrest=? AND domestic=?) -> USE TEMP B-TREE FOR ORDER BY`

* **Phân tích nguyên lý:**
  * Về mặt logic SQL, `HAVING` thực thi **sau** `GROUP BY`. Khi đưa điều kiện lọc bản ghi đơn lẻ (`iucr = '0486' AND arrest = 1 AND domestic = 1`) vào `HAVING`, truy vấn phải gom nhóm trên cả 3 cột `(iucr, arrest, domestic)` rồi mới lọc bỏ các nhóm thừa.
  * Đẩy các điều kiện lọc dòng lên `WHERE` (Predicate Pushdown) giúp lọc dữ liệu trước khi gom nhóm, chỉ giữ điều kiện tổng hợp (`COUNT(*) > 500`) ở `HAVING`, giúp giảm thêm **14.8%** chi phí xử lý và đảm bảo hiệu năng ổn định trên mọi hệ quản trị CSDL.

---

## 4. Hướng dẫn chạy kiểm thử

```bash
python benchmark_queries.py
```