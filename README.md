# ExamForge Platform

ExamForge là ứng dụng web quản lý ngân hàng câu hỏi và tổ chức thi trực tuyến,
được phát triển tiếp từ đồ án [question-dataset](https://github.com/PhungMinhPhuc/question-dataset).
Bản nền của Nhóm 03 dùng commit `5715d94b33bcc9e819010b3d1a1cd8770df9d6dd`
trên nhánh `rag/merge`. Root của dự án là `examforge-platform/`.

Phân công 5 thành viên, lịch push 14 ngày và bộ tài liệu học phần nằm tại
[tài liệu Nhóm 03](report/group-03/README.md).

## Chức năng và kiến trúc

- Giáo viên quản lý câu hỏi, lớp học, đề thi và kết quả. Sinh viên tham gia lớp,
  làm bài, nộp bài và xem kết quả theo quyền truy cập.
- Luồng nhập tài liệu hỗ trợ DOCX, LaTeX, TXT và ZIP chứa LaTeX. Luồng xuất hỗ trợ
  DOCX, LaTeX và PDF với các công cụ hệ thống tương ứng.
- Nội dung câu hỏi có thể chứa chữ định dạng, công thức, ảnh và bảng. Chất lượng
  chuyển đổi cần được kiểm tra trên bộ tài liệu dùng trong buổi demo.
- Bài tập lập trình và AI/RAG là các phần mở rộng, có cấu hình và dependency riêng.

Frontend dùng Next.js 16, React 19 và TypeScript. API dùng FastAPI, JWT và bcrypt,
kết nối PostgreSQL qua psycopg2. Engine xử lý tài liệu được API gọi qua các
mô-đun TreeDoc và exporter.

```text
examforge-platform/
├── api/                         # FastAPI, xác thực, router và cấu hình mẫu
│   ├── main.py
│   ├── .env.example
│   ├── routers/                 # auth, questions, upload, classes, contests, export
│   └── modules/coding/          # Phần mở rộng bài tập lập trình
├── backend/src/engine/
│   ├── doctree/                 # Mô hình nội dung, đọc/ghi và kiểm thử tài liệu
│   ├── exporters/               # DOCX, LaTeX, HTML/PDF
│   └── rag/                     # Gợi ý phân loại, bật theo cấu hình
├── frontend/                    # Next.js, package.json và package-lock.json
├── pseudo_data/
│   └── db_with_coding_contest.sql # Schema để khởi tạo PostgreSQL
├── requirements/                # Dependency Python chia theo nhóm
├── assets/fonts/                # Font và tài nguyên render
├── services/                    # Worker MathType và công cụ QA Word
├── report/                      # Tài liệu đồ án và tài liệu Nhóm 03
└── compose.yaml                 # Tùy chọn chạy PostgreSQL bằng Docker
```

## Cài đặt trên Windows

Các lệnh PowerShell dưới đây bắt đầu từ thư mục `examforge-platform/`.
Chuẩn bị Python 3.12, Node.js từ 20.9 trở lên kèm npm và PostgreSQL 18 kèm `psql`.
Thêm các executable vào `PATH` trước khi mở terminal.

### 1. Môi trường Python và cấu hình

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements/production.txt
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item api/.env.example api/.env
```

Sửa `api/.env` theo PostgreSQL trên máy. Bộ giá trị mẫu dùng database `examforge`,
user `postgres`, host `127.0.0.1`, port `5432`, thuật toán `HS256` và frontend
`http://localhost:3000`. Đặt `DB_PASSWORD` đúng mật khẩu PostgreSQL, tạo giá trị
ngẫu nhiên riêng cho `SECRET_KEY` và giữ `RAG_ENABLED=false` cho luồng cơ bản.

`requirements/production.txt` cài API, xử lý tài liệu và các module AI được API
nạp. Khi phát triển và chạy pytest, cài thêm `requirements/dev.txt`. Model,
corpus và khóa dịch vụ AI được chuẩn bị riêng khi dùng các chức năng mở rộng.

### 2. Khởi tạo database rỗng

Dùng PostgreSQL và `psql` 18 vì file schema được xuất bằng `pg_dump` 18.3 và có
các lệnh dành cho phiên bản này. Kiểm tra bằng `psql --version` trước khi import.

```powershell
psql -h 127.0.0.1 -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE examforge;"
psql -h 127.0.0.1 -U postgres -d examforge -v ON_ERROR_STOP=1 -f pseudo_data/db_with_coding_contest.sql
```

Chạy hai lệnh trên một lần trên database mới. File `db_with_coding_contest.sql`
chứa schema, khóa, sequence và index, chưa có tài khoản hay dữ liệu demo. Sau khi
mở ứng dụng, dùng mục **Đăng ký** để tạo một tài khoản giáo viên và một tài khoản
sinh viên bằng email và mật khẩu do nhóm tự chọn. Tạo lớp, câu hỏi và đề mẫu từ
các tài khoản đó.

Nếu PostgreSQL 18 đã chạy, dùng chính dịch vụ đó và cấu hình `api/.env` trỏ tới
nó. `compose.yaml` hiện dùng image PostgreSQL 16. File dump hiện tại có
`SET transaction_timeout`, gây lỗi khi restore nguyên bản vào PostgreSQL 16.
Hướng dẫn khởi tạo ở trên sử dụng PostgreSQL 18 cài riêng.

### 3. Chạy API

```powershell
.\.venv\Scripts\python.exe -m uvicorn --app-dir api main:app --reload --host 127.0.0.1 --port 8000
```

Mở [tài liệu API](http://localhost:8000/docs) và [kiểm tra kết nối database](http://localhost:8000/health).
Kết nối thành công trả `status` là `ok` và `database` là `connected`.

### 4. Chạy frontend

Mở terminal thứ hai từ root dự án.

```powershell
cd frontend
npm ci
npm run dev
```

Mở [ExamForge](http://localhost:3000). Cấu hình Next.js chuyển tiếp `/api/` tới
API ở `http://localhost:8000`. API mặc định lưu ảnh vào `storage/` trong root
repo. Khi cần đổi vị trí, đặt `IMG_STORAGE_PATH` thành đường dẫn tuyệt đối trong
`api/.env`.

### Công cụ cho nhập và xuất tài liệu

| Luồng | Công cụ cần chuẩn bị |
| --- | --- |
| Preview và PDF HTML | Chromium do Playwright cài ở bước Python |
| Công thức Word OMML | Pandoc trên `PATH` |
| Ảnh SVG/TikZ xuất sang Word | ImageMagick và Wand, cùng môi trường LaTeX khi dựng TikZ |
| Dựng TikZ hoặc PDF LaTeX | MiKTeX hoặc TeX Live có XeLaTeX/LuaLaTeX, các package TeX của tài liệu mẫu, Perl khi công cụ build yêu cầu |
| Word MathType | Windows worker, MathType 7, JDK 25, Maven, Node.js/npm theo hướng dẫn worker |

Kiểm tra công cụ trong chính terminal chạy API bằng `pandoc --version`,
`magick -version` và `xelatex --version` khi dùng các luồng tương ứng. Nếu
MathType cài ngoài vị trí mặc định, cấu hình `MATHTYPE_EXE` và `MATHTYPE_MT6_DLL`
trong `api/.env`. Cách build và chạy worker nằm trong
[hướng dẫn MathType](services/mathtype-export-worker/README.md).

### Nhúng font khi xuất Word

File Word tự động nhúng đầy đủ các font và kiểu chữ thực sự dùng trong nội
dung Word, đầu trang, chân trang và bảng, nếu font có trên máy và cờ bản quyền
cho phép. Không cần bật biến PowerShell. Cài dependency bằng nhóm
`requirements/document.txt` (có `fonttools`). Máy chủ dùng thư mục font riêng
có thể cấu hình `EXAMFORGE_FONT_DIRS`, ngăn cách bằng dấu phân cách đường dẫn
của hệ điều hành (`;` trên Windows, `:` trên Linux).

Font thiếu, kiểu đậm/nghiêng không khớp hoặc không được phép nhúng sẽ được ghi
cảnh báo; file vẫn xuất bình thường. Cơ chế này không nhúng font nằm trong
công thức OMML, đối tượng MathType hay ảnh WMF/EMF và không sửa các phần đó.
Font của nhãn đánh số tự sinh và định dạng bảng có điều kiện chưa được suy
diễn; chỉ các run chữ thực tế và style bảng cơ sở được xét.

### Minipage trong Word

Word mô phỏng minipage bằng bảng không viền, chiều cao tự giãn theo nội dung.
Chiều cao khai báo trong LaTeX được giữ trong dữ liệu nguồn nhưng không ép thành
chiều cao cố định trên Word. Căn trong `t/c/b` được mô phỏng khi ghi ô, không sửa
metadata gốc. Hàng bố cục minipage mặc định cho phép tiếp tục qua trang, không
dùng ước lượng chiều cao để cấm chia hàng. Chỉ giữ cặp ảnh–chú thích khi cùng
một paragraph nguồn gồm ảnh đơn, một ngắt dòng và text không rỗng; không suy
caption từ hai block độc lập hoặc giữ cứng toàn minipage. Ảnh trong minipage
được thu nhỏ đồng tỷ lệ theo vùng ô và
chiều cao trang bảo thủ; không tự co chữ/công thức. Ảnh ngoài minipage giữ hành
vi cũ. Với cặp text-caption Times New Roman thuộc phạm vi hỗ trợ, bộ ghi dành
thêm ngân sách theo font, cỡ chữ, ngắt dòng và khoảng cách caption rồi mới giới
hạn ảnh; không dùng tỷ lệ ảnh cố định. Caption dài được phép chảy qua trang.
Đây là ước lượng cần QA native, không phải bảo đảm fit mọi template; font hoặc
hình học chưa hỗ trợ được báo rõ.

Với bảng–chú thích, khai báo rõ `\captionof*{table}{Bảng. Nội dung chú thích}`
ngay sau bảng trong minipage chỉ chứa đúng bảng và chú thích chữ. Quan hệ này
được giữ khi sửa chữ/kéo rộng cột và lưu; không thêm giao diện cấu hình. Word đặt
bảng và caption vào hai hàng của bảng bố cục không viền: caption dùng chiều rộng
minipage, bảng dữ liệu giữ độ rộng riêng, nội dung dài được chia trang. Chưa hỗ
trợ caption đánh số tự động; đoạn văn đứng sau bảng trong dữ liệu cũ không được
tự suy thành caption. Nếu xóa/đổi cấu trúc cặp đã đánh dấu, cần sửa quan hệ nguồn
trước khi lưu/xuất; hệ thống báo lỗi thay vì bỏ metadata. LaTeX xuất có quan hệ
này tự thêm package `caption`.
Khi có căn riêng cho đoạn caption, TeX giữ nó bằng khai báo đầu nội dung caption
(`\raggedright`, `\centering` hoặc `\raggedleft`), độc lập với căn của minipage.

Xuất DOCX thường không chạy Word native preflight. Biến thử nghiệm cũ
`WORD_MINIPAGE_PREFLIGHT_ENABLED` không còn bật bước đo trong API/exporter;
không cần cấu hình biến này để xuất. Chọn MathType vẫn cần converter MathType
và các dependency tương ứng. Editor chỉ bảo toàn metadata mới; không đổi giao
diện kéo thả hoặc cách dàn trang PDF.

Bộ dựng khung cố định và adapter Word native được giữ riêng để QA trên bản sao;
phép đo khung cố định không chứng nhận bố cục linh hoạt. Chi tiết adapter tại
[services/word-preflight-worker/README.md](services/word-preflight-worker/README.md).

## RAG tùy chọn

Luồng nhập có gợi ý chương/bài và chức năng phân loại lại. RAG dùng chung
curriculum và database ExamForge, bật sau khi chuẩn bị model, corpus và index.
Dependency ở [requirements/rag.txt](requirements/rag.txt), cấu hình mẫu ở
[api/.env.example](api/.env.example), quy trình chuẩn bị ở
[README RAG](backend/src/engine/rag/README.md).

