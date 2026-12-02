# Kiến trúc bản nền

| Thành phần | Trách nhiệm | Mã liên quan |
| --- | --- | --- |
| Web Next.js | Giao diện giáo viên và sinh viên, gọi API qua client dùng chung | `frontend/src/app/`, `frontend/src/lib/api.ts`, `frontend/next.config.ts` |
| API FastAPI | Xác thực, câu hỏi, lớp, kỳ thi, phiên làm bài, nhập và xuất | `api/main.py`, `api/routers/`, `api/db.py` |
| Xử lý tài liệu | Đọc DOCX/TeX thành cấu trúc câu hỏi và tạo tài liệu đầu ra | `backend/src/engine/doctree/`, `backend/src/engine/exporters/` |
| CSDL và tài nguyên | PostgreSQL lưu tài khoản, câu hỏi, lớp, đề và bài làm. Tệp hình ảnh được API phục vụ từ thư mục lưu trữ. | `pseudo_data/db_with_coding_contest.sql`, `api/db.py`, `api/main.py` |

## Đường đi dữ liệu

**Nhập và tái sử dụng.** Giáo viên gửi tài liệu đến API upload. Engine đọc nội dung và trả bản xem trước. Khi giáo viên xác nhận, API lưu câu hỏi và tài nguyên cần thiết. Ngân hàng câu hỏi đọc lại dữ liệu để sửa, tìm và chọn câu cho đề.

**Giao đề và làm bài.** Giáo viên tạo đề có các câu được chọn rồi gán đề vào lớp. Sinh viên mở đề, khởi tạo phiên làm bài và gửi đáp án. API lưu bài nộp và điểm trên PostgreSQL, sau đó cung cấp kết quả theo quyền truy cập.

**Xuất đề.** Giao diện gửi định dạng và tuỳ chọn xuất tới API. API nạp dữ liệu đề và gọi exporter phù hợp. Môi trường có thể cần công cụ hệ thống riêng theo định dạng, xem hướng dẫn tại [README gốc](../../README.md).

## Giao diện giữa các phần

| Bàn giao | Mẫu dùng để thống nhất |
| --- | --- |
| Văn → Nhân | Một câu hỏi sau xác nhận nhập có nội dung, lựa chọn/đáp án và tài nguyên cần thiết để mở lại. |
| Nhân → Nghĩa | Một tập câu hỏi đã lưu, có thể chọn vào đề bằng định danh thực trong CSDL demo. |
| Nghĩa → Thịnh | Một đề đã mở, đã giao cho lớp và có tài khoản sinh viên tham gia lớp. |
| Thịnh → Phúc | Kết quả nộp, điểm mong đợi và bằng chứng kiểm tra quyền dùng cùng dữ liệu demo. |

## Thiết kế chi tiết theo luồng

| Luồng | API chính | Dữ liệu và kết quả |
| --- | --- | --- |
| Đăng nhập | `POST /auth/login` | Kiểm tra tài khoản và trả token kèm vai trò. API đọc token để áp dụng quyền. |
| Nhập và xuất tài liệu | `POST /upload/tex`, `POST /upload/confirm`, `POST /export/exam/{contest_id}` | Nhập tạo job xem trước, xác nhận mới lưu câu hỏi. Xuất đọc đề theo ID và tạo tệp tải về. |
| Ngân hàng câu hỏi | `GET /questions`, `POST /questions`, `PATCH /questions/{question_id}` | Danh sách dùng bộ lọc. Tạo và sửa lưu nội dung, đáp án và tài nguyên theo ID câu hỏi. |
| Tạo và giao đề | `POST /contests`, `POST /classes/{class_id}/assignments` | Tạo đề từ các ID câu hỏi. Giao đề liên kết lớp với đề để sinh viên truy cập. |
| Làm bài và xem điểm | `POST /contests/{contest_id}/start`, `PUT /contests/{contest_id}/answers/autosave`, `POST /contests/{contest_id}/submit`, `GET /contests/results/{result_id}` | Bắt đầu tạo phiên làm bài. API lưu đáp án, tính điểm khi nộp và trả kết quả theo quyền. |
