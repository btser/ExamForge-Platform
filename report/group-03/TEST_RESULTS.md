# Kết quả kiểm tra bản nền

Mã nguồn kiểm tra là commit `5715d94b33bcc9e819010b3d1a1cd8770df9d6dd` trên checkout Windows có sẵn dependency. Các kết quả dưới đây là kiểm tra trước khi bàn giao gói mã nguồn.

| Phép kiểm tra | Trạng thái | Kết quả |
| --- | --- | --- |
| Import FastAPI và tạo OpenAPI | Pass | App import thành công và tạo được schema OpenAPI. |
| Doctree Python | Pass | 27 ca thuộc các module `test_import_docx_options`, `test_minipage_metadata` và `test_table_caption_relation`. |
| Frontend TypeScript | Pass | `tsc --noEmit` kết thúc thành công. |
| Frontend Doctree | Pass | `npm run test:doctree` tương ứng 39 ca Vitest đã chạy. |
| Frontend upload/RAG | Pass | `npm run test:upload-rag` tương ứng 16 ca Vitest đã chạy. |
| Build frontend | Bị chặn trên máy kiểm tra | Next.js SWC báo Access denied khi truy cập đường dẫn checkout. Chạy lại `npm run build` sau khi clone sạch. |
| Restore PostgreSQL 18 và chạy luồng liên thông | Chưa xác minh | Máy kiểm tra thiếu `psql` và phiên hiện tại không truy cập được Docker Engine. Chạy TC-00 trước, sau đó TC-01 đến TC-07 trên CSDL demo. |

Khi nhóm chạy lại, ghi thêm mã ca, commit, môi trường, người chạy, kết quả quan sát và liên kết bằng chứng theo [kế hoạch kiểm thử](TEST_PLAN.md).
