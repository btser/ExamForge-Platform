# Kế hoạch kiểm thử Nhóm 03

Chạy trên CSDL dùng riêng cho demo. Tạo tài khoản giáo viên và hai tài khoản sinh viên thử nghiệm. Giáo viên chuẩn bị một đề ngắn có câu trắc nghiệm với đáp án và trọng số biết trước để cả nhóm đối chiếu cùng một kết quả.

| Ca | Yêu cầu | Cách kiểm tra | Kết quả mong đợi |
| --- | --- | --- | --- |
| TC-00 | Cài lại | Clone hoặc giải nén sạch, dùng hướng dẫn README để restore schema, chạy API và web | API health báo kết nối CSDL. Giao diện đăng nhập mở được. |
| TC-01 | UC-01 | Đăng nhập hai vai trò. Gửi yêu cầu tạo câu hỏi với tài khoản sinh viên. | Tài khoản nhận đúng vai trò. Yêu cầu tạo câu hỏi bị từ chối với sinh viên. |
| TC-02 | UC-02 | Nhập mẫu DOCX và TeX, kiểm tra preview, xác nhận lưu và mở lại câu hỏi. Thử tệp ngoài định dạng hỗ trợ. | Câu hỏi mẫu còn nội dung, công thức, ảnh và bảng trong phạm vi fixture. Tệp ngoài phạm vi được báo lỗi. |
| TC-03 | UC-03 | Tạo một câu, sửa nội dung, tìm theo bộ lọc, tải lại trang và mở câu | Tìm thấy đúng câu và đọc được nội dung đã sửa. |
| TC-04 | UC-04 | Tạo lớp, thêm sinh viên, tạo đề từ câu mẫu, mở đề và giao vào lớp | Sinh viên đã tham gia lớp thấy đề được giao. |
| TC-05 | UC-05 | Bắt đầu thi, lưu một đáp án, tải lại trong phiên và nộp bài | Đáp án đã lưu đọc lại được và UI nhận kết quả nộp. |
| TC-06 | UC-06 | Làm một bài có một câu đúng và một câu sai với trọng số biết trước. Mở kết quả với chủ bài, giáo viên và tài khoản sinh viên khác. | Điểm bằng trọng số câu đúng. Chủ bài và giáo viên xem đúng dữ liệu theo quyền. Sinh viên khác bị từ chối. |
| TC-07 | UC-07 | Xuất đề cùng dữ liệu thành từng định dạng được chọn, mở mỗi tệp và kiểm tra phần công thức, ảnh, bảng | Tệp mở được. Nội dung đạt theo mẫu đã thỏa thuận. Mọi sai khác được ghi nhận riêng theo định dạng. |

## Kịch bản trình bày

Phúc đăng nhập giáo viên. Văn nhập một tệp mẫu và xác nhận lưu. Nhân tìm và cập nhật câu hỏi. Nghĩa tạo hoặc mở lớp demo, tạo đề và giao đề. Thịnh chuyển sang tài khoản sinh viên, làm bài, nộp bài và đối chiếu điểm. Kết thúc bằng giáo viên xem kết quả và Văn xuất đề từ cùng dữ liệu.

Khi chạy, ghi vào `TEST_RESULTS.md` theo cột **mã ca · commit · môi trường · người chạy · kết quả thực tế · bằng chứng · issue/MR**. Dùng trạng thái Pass, Fail hoặc Chưa chạy. Đính kèm kết quả có thể kiểm tra lại và loại dữ liệu cá nhân khỏi ảnh chụp hoặc log chia sẻ.
