# StockDojo — Giả lập giao dịch chứng khoán Việt Nam bằng dữ liệu thật

| | |
|---|---|
| **Họ và tên** | Phạm Gia Hậu |
| **MSSV** | K244141668 |
| **Học phần** | Gói phần mềm ứng dụng cho tài chính 1 (261BFF401101, 261BFF401102) |
| **Đơn vị** | Khoa Tài chính – Ngân hàng, Trường Đại học Kinh tế – Luật, HK1 2026–2027 |
| **Đề tài** | *Thử thách đổi mới công nghệ tài chính với NEO API* — đồ án cá nhân cuối kỳ |

>
> **Công cụ phân tích học thuật, không phải khuyến nghị đầu tư.** Mọi lệnh trong sản phẩm là **giả lập**,
> không gửi tới sàn, không dùng tài khoản chứng khoán thật.

## Bắt đầu nhanh (Windows)

> **Phải cài đặt trước rồi mới chạy được ứng dụng.** Cài đặt chỉ cần làm **một lần**.

Làm theo thứ tự:

| Bước | Việc | Khi nào |
|---|---|---|
| 1 | Bấm đúp **`CAI_DAT.cmd`** | **Một lần duy nhất**, lần đầu. Đợi tới khi cửa sổ hiện **`CÀI ĐẶT HOÀN THÀNH`** (lần đầu mất vài phút, cần Internet). Nếu hiện `CÀI ĐẶT THẤT BẠI`, đọc lý do ngay bên dưới dòng đó (Mục 4). |
| 2 | Điền khóa SSI vào file **`.env`** | **Chỉ khi muốn xem bảng điện thời gian thực** (Mục 5). Ứng dụng đọc khóa từ file này; điền xong là dùng được. Không có khóa thì **bỏ qua bước này**. |
| 3 | Bấm đúp **`CHAY_APP.cmd`** | **Mỗi lần dùng.** Trình duyệt tự mở `http://localhost:8501`. Giữ cửa sổ đen trong lúc dùng; đóng cửa sổ đó là tắt ứng dụng. |

**Tùy chọn:** **`KIEM_TRA_SSI.cmd`** chỉ để **kiểm tra lại** khóa trong `.env` có dùng được không (ví dụ khi bảng điện
không lên giá). Không bắt buộc: điền khóa vào `.env` rồi chạy `CHAY_APP.cmd` là đủ.

**Bản nộp không kèm khóa SSI.** Không có khóa vẫn dùng được gần hết sản phẩm: phòng phát lại với các phiên thật đã
ghi, các tài khoản minh họa có sẵn, toàn bộ kiểm thử (Mục 5, mục "Dữ liệu và tài khoản có sẵn"). Riêng bảng điện
**thời gian thực** cần khóa SSI FastConnect Data của người dùng.

Cách làm bằng dòng lệnh (thay cho bấm file) ở Mục 4 và Mục 6.

## Mục lục

1. [Sản phẩm làm gì](#1-sản-phẩm-làm-gì) · 2. [Kiến trúc](#2-kiến-trúc) · 3. [Yêu cầu hệ thống](#3-yêu-cầu-hệ-thống) ·
4. [Cài đặt](#4-cài-đặt) · 5. [Cấu hình](#5-cấu-hình) · 6. [Chạy chương trình](#6-chạy-chương-trình) ·
7. [Kiểm thử](#7-kiểm-thử) · 8. [Cấu trúc thư mục](#8-cấu-trúc-thư-mục) · 9. [Cấu trúc dữ liệu](#9-cấu-trúc-dữ-liệu) ·
10. [Giới hạn đã biết](#10-giới-hạn-đã-biết) · 11. [An toàn](#11-an-toàn-và-sử-dụng-có-trách-nhiệm) ·
12. [Tài liệu kỹ thuật](#12-tài-liệu-kỹ-thuật) · 13. [Nguồn tham khảo](#13-nguồn-tham-khảo-chính)

## 1. Sản phẩm làm gì

| | |
|---|---|
| **Vấn đề** | Người mới ngại bỏ tiền thật, không hiểu đặt lệnh, khớp lệnh, T+2, phí – thuế và đặc biệt là **margin** (vay ký quỹ, call margin, bán giải chấp) cho tới khi gặp rủi ro thật. |
| **Người dùng** | Người mới, chưa có kinh nghiệm chứng khoán; người muốn có nơi học và thử nghiệm thị trường chứng khoán Việt Nam mà không mất tiền. |
| **Giải pháp** | Một "võ đường" để luyện giao dịch (*dojo* trong tiếng Nhật là nơi luyện tập): bảng điện **giá thật theo thời gian thực** của HOSE, HNX, UPCoM; người dùng đặt lệnh bằng **tiền ảo**; bộ giả lập so lệnh với **sổ lệnh thật** để quyết định khớp theo quy tắc KRX, rồi tính phí, thuế, T+2, lãi/lỗ, margin như ngoài đời, kèm giải thích cho từng loại lệnh và từng lý do bị từ chối. |
| **Nguồn dữ liệu** | **SSI FastConnect Data API** (WebSocket + REST). Đề cho phép dùng bổ sung SSI; sản phẩm dùng SSI làm nguồn chính theo sự cho phép của giảng viên. |

**Các trang (tab) của ứng dụng**

| Tab | Chức năng |
|---|---|
| 📘 Giới thiệu | Tên sản phẩm, mục tiêu, người dùng, hướng dẫn 5 bước, câu hỏi hay gặp, **phương pháp và giới hạn** |
| ⚡ Bảng điện | Giá 3 sàn theo thời gian thực (nháy giá), lọc sàn/mã, bấm giá để đặt lệnh giả lập; sổ lệnh, danh mục, nhiều tài khoản ảo |
| ⏪ Phát lại | Phát lại các phiên HOSE đã ghi (tốc độ 1x–20x), đặt lệnh như đang trực tiếp; T+2 và lãi vay chạy qua nhiều phiên. **Sang phiên sau** khi còn lệnh chờ: app hỏi lại, rồi chạy nhanh phần còn lại của phiên để lệnh khớp (hoặc không) như khi xem hết phiên, báo kết quả từng lệnh. **Mốc trong phiên** (Đầu phiên, ATO, Khớp lệnh liên tục, Phiên chiều, ATC): bấm để chạy nhanh tới, hoặc lùi về mốc đã qua (lệnh đặt sau mốc bị hoàn tác) |
| 🧮 Mô phỏng | Máy tính "nếu như": giá tăng/giảm bao nhiêu % thì lãi/lỗ bao nhiêu, có vay thì tốn bao nhiêu; biểu đồ và bản đồ nhiệt |
| 💼 Tài sản | Tổng quan tài sản (vòng tròn tiền/cổ phiếu và theo từng mã; tổng tài sản, nợ, tài sản ròng; nút ẩn số tiền), lãi/lỗ (đã gồm phí, thuế), khoản chờ về T+2 đếm ngược, sổ lệnh và lịch sử khớp (có nút **Tải CSV**) |
| 📊 Hiệu quả đầu tư | Tài khoản trực tiếp hoặc phát lại: lợi nhuận theo kỳ (1 tuần … 3 năm) và theo tháng, điểm rủi ro danh mục theo tháng, so với VN-Index (biểu đồ, bảng so sánh, Beta), danh mục theo mã/ngành, thống kê giao dịch và thói quen, lãi/lỗ tổng hợp theo mã và chi phí |
| 🏦 Margin | Bật vay ký quỹ (hoặc tích "Dùng tiền vay" khi đặt mua, app tự bật), tỷ lệ ký quỹ Rtt, cảnh báo/call/bán giải chấp, danh mục mã được vay (theo VPBankS) |
| 👤 Tài khoản | Quản lý tài khoản ảo: chọn tài khoản, nhập vốn lần đầu, bổ sung vốn, tạo thêm, đổi tên, xóa (thùng rác); trực tiếp và phát lại tách riêng |
| 🗄️ Lưu trữ | Bật/tắt **thu dữ liệu phiên trực tiếp** (tự động theo lịch hoặc thu tay), xem trạng thái bộ ghi; chọn giữ lại bao nhiêu phiên dữ liệu thô (1–15) |

Mỗi trang có dòng trạng thái kết nối SSI, thời điểm cập nhật gần nhất và nút **❓ Cách dùng**.

## 2. Kiến trúc

```
SSI FastConnect ──► Thu thập ──────────► Chuẩn hóa / Lưu trữ ──► Logic tài chính ──► Phân tích ──► Giao diện ──► Người dùng
 (WebSocket, REST)   src/ssi_api/         src/data/                src/finance/         src/analytics/  src/app/
                     - bộ ghi dữ liệu     - định dạng chuẩn hóa    - quy định 3 sàn     - hiệu quả      - Streamlit
                     - dịch vụ bảng điện  - dữ liệu thô nén XZ     - sổ lệnh, khớp lệnh - rủi ro        - bảng điện HTML/JS
                     - dịch vụ phát lại   - kho SQLite theo ngày   - tài khoản, T+2     - chi phí ẩn      (WebSocket nội bộ)
                     - giá đóng cửa REST  - nguồn phát lại         - phí, thuế, lãi/lỗ  - hành vi
                                                                   - margin
```

- Chiều phụ thuộc một chiều: `ssi_api → data → finance → analytics → app`. Lớp `finance/` không biết dữ liệu đến
  từ đâu (chỉ đọc định dạng chuẩn hóa), nên giả lập trực tiếp và phát lại **dùng chung một bộ máy khớp lệnh**.
- Giao diện **không gọi thẳng API**. Bảng điện là một tiến trình riêng (`scripts/xem_truc_tiep.py`) giữ kết nối
  WebSocket với SSI và đẩy dữ liệu sang trình duyệt qua cổng nội bộ `127.0.0.1:8765`; phòng phát lại dùng cổng `8766`.
  Bộ ghi dữ liệu (`scripts/auto_recorder.py`) cũng là tiến trình riêng, bật/tắt ở tab Lưu trữ.

## 3. Yêu cầu hệ thống

- **Windows 10/11** (đã chạy trên Windows 11). Các file `.cmd` chỉ dùng trên Windows.
- **Python 3.13** (đã cài và kiểm thử trên 3.13.14). Tải tại https://www.python.org/downloads/ — khi cài, tích
  **"Add python.exe to PATH"**. `CAI_DAT.cmd` nhận Python 3.11 trở lên nhưng chỉ bản 3.13 đã được kiểm thử.
- Internet khi cài đặt và khi nối SSI (không cần mạng khi chỉ dùng tab Phát lại với dữ liệu đã ghi).
- Khoảng 1 GB trống nếu bật bộ ghi (dữ liệu thô nén ~20 MB/phiên, cộng phần đang ghi dở ~100 MB).

## 4. Cài đặt

**Phải cài đặt xong mới chạy được ứng dụng.** Cài một lần; các lần sau chỉ cần chạy (Mục 6).
Cài đặt tạo môi trường Python riêng trong thư mục `.venv` của dự án, không ảnh hưởng Python của máy.

**Cách 1 — bấm file:** bấm đúp **`CAI_DAT.cmd`**. File này lần lượt:

1. tìm Python 3.11 trở lên trên máy;
2. tạo môi trường `.venv` và cài thư viện theo `requirements.txt`;
3. kiểm tra lại các thư viện chính đã nhập được;
4. tạo file `.env` từ `.env.example` nếu chưa có.

Xong, cửa sổ hiện **`CÀI ĐẶT HOÀN THÀNH`** kèm bước tiếp theo. Nếu hiện **`CÀI ĐẶT THẤT BẠI`**:

| Thông báo | Cách xử lý |
|---|---|
| không tìm thấy Python 3.11 trở lên | Cài Python (Mục 3), nhớ tích "Add python.exe to PATH", rồi bấm lại `CAI_DAT.cmd` |
| lỗi khi tải thư viện | Kiểm tra Internet rồi bấm lại; vẫn lỗi thì xóa thư mục `.venv` và bấm lại |

**Cách 2 — dòng lệnh:** mở PowerShell tại thư mục dự án:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

## 5. Cấu hình

**Bản nộp không kèm khóa SSI** (khóa là thông tin cá nhân, không được đưa vào bài). Muốn xem **bảng điện thời gian
thực**, người dùng gắn khóa **SSI FastConnect Data** của chính mình theo các bước dưới đây. Không gắn khóa thì bỏ qua
mục này: ứng dụng vẫn chạy với dữ liệu và tài khoản có sẵn (mục "Dữ liệu và tài khoản có sẵn" ngay sau đây).

**Gắn khóa SSI (làm một lần):**

1. Lấy khóa tại https://developers.ssi.com.vn → đăng nhập → **Bảng điều khiển → Quản lý API Key**. Chọn đúng loại
   **FastConnect Data**; mỗi khóa gồm hai phần: *Consumer ID* và *Consumer Secret*.
2. Mở file **`.env`** ở thư mục gốc của dự án (cùng chỗ với `CHAY_APP.cmd`) bằng Notepad. File này do `CAI_DAT.cmd`
   tạo sẵn; nếu chưa có thì chép file `.env.example` rồi đổi tên bản chép thành `.env`.
   (Windows có thể ẩn phần đuôi tên file: file hiện tên `.env` hoặc có biểu tượng tệp trống là đúng.)
3. Điền ngay sau dấu `=` ở **hai dòng** sau, không thêm dấu cách hay dấu nháy, rồi lưu file:

   ```
   SSI_API_KEY=<dán Consumer ID>
   SSI_API_SECRET=<dán Consumer Secret>
   ```

4. Bấm đúp **`CHAY_APP.cmd`** → tab **⚡ Bảng điện** → bấm **▶ Bật kết nối SSI** (giá chạy trong giờ giao dịch
   9:00–15:00 thứ Hai–Sáu). Vậy là xong: ứng dụng chỉ cần khóa nằm trong `.env`.

**Kiểm tra lại khóa (tùy chọn):** bấm đúp **`KIEM_TRA_SSI.cmd`**, ví dụ khi bảng điện báo SSI từ chối khóa. Khóa
đúng thì cửa sổ hiện **`[200] Có token: có`**, lấy thử được dữ liệu thị trường, dòng cuối ghi
**`KẾT QUẢ: khóa trong file .env DÙNG ĐƯỢC`**. Báo lỗi xác thực thì xem lại đã dán đúng khóa **Data** và đủ cả hai
dòng chưa. Nếu `.env` còn trống, cửa sổ cho dán khóa để **thử** khóa đó; khóa dán vào chỉ dùng cho lần kiểm tra ấy,
**không được lưu**, ứng dụng vẫn chưa có khóa cho tới khi điền vào `.env`.

   > **Lưu ý: dùng đúng loại khóa.** SSI cấp hai loại khóa riêng:
   > - **FastConnect Data** — dữ liệu thị trường (giá, sổ lệnh, khớp lệnh, chỉ số). **Sản phẩm chỉ cần loại này.**
   > - **FastConnect Trading** — đặt/sửa/hủy lệnh **thật**, xem số dư tài khoản thật. Sản phẩm **không dùng**;
   >   dán khóa Trading vào `.env` thì app **không lấy được giá**.

   Khóa không gắn với máy hay tài khoản cụ thể: người khác dùng khóa Data của chính mình là chạy được, không phải
   sửa code. Mỗi khóa SSI chỉ giữ **một kết nối cùng lúc**: dùng chung một khóa trên hai máy trong giờ giao dịch
   thì máy kết nối sau sẽ đá máy trước ra. `.env` không nằm trong bản nộp (đã có trong `.gitignore`).
   `KIEM_TRA_SSI.cmd` (tương đương `.venv\Scripts\python.exe scripts\probe_api.py ssi`) chỉ đọc dữ liệu, không in
   khóa hay token ra màn hình.

Ngoài giờ giao dịch, bảng điện hiện số liệu cuối phiên gần nhất đã lưu. Cấu hình giao diện (màu sáng/tối, cỡ chữ)
nằm ở `.streamlit/config.toml`.

### Dữ liệu và tài khoản có sẵn

Để người xem **không cần khóa SSI, không cần đợi giờ giao dịch** vẫn thấy sản phẩm hoạt động đầy đủ, bản nộp
**cố ý để lại** dữ liệu thật đã ghi và một số tài khoản ảo đã giao dịch. Tất cả là tiền ảo, lệnh giả lập.

| Có sẵn | Ở đâu | Dùng để |
|---|---|---|
| Dữ liệu thật đã ghi các phiên HOSE 09/11 (một phần), 18, 19, 20, 23, 25, 26, 27 (tới 13:30), 30/11 và 01/12/2026 | `data/raw/` | Tab **⏪ Phát lại**: phát lại các phiên, đặt lệnh như đang trực tiếp, nối nhiều phiên (T+2, lãi vay) |
| Giá đóng cửa và bảng giá cuối phiên của các phiên trên | `data/thi_truong/` | Định giá tài khoản, tab Hiệu quả đầu tư, bảng điện ngoài giờ |
| Dữ liệu thật mẫu (phiên 18/11/2026, 30 mã) | `data_sample/` | Kiểm thử trên dữ liệu thật; phát lại khi thư mục `data/raw/` không có |
| 3 tài khoản **trực tiếp**: "Báo cáo", "Thử nghiệm", "Tài khoản 2" | `data/accounts/live/` | Xem kết quả giao dịch trên bảng điện thật. **"Báo cáo"** là tài khoản dùng cho phần kiểm định trong báo cáo (lệnh ATO, MTL, LO, vay ký quỹ các phiên 30/11 và 01/12/2026): mở tab **💼 Tài sản**, **🏦 Margin**, **📊 Hiệu quả đầu tư** để đối chiếu từng con số |
| 2 tài khoản **phát lại**: "Demo", "Tài khoản phát lại" | `data/accounts/replay/` | Xem kết quả giao dịch trong phòng phát lại; có sẵn mốc đầu phiên để thử **Về đầu phiên** |

Chọn tài khoản ở ô đầu các tab Tài khoản, Tài sản, Margin, Hiệu quả đầu tư. Muốn bắt đầu từ đầu thì tạo tài khoản
mới ở tab **👤 Tài khoản**; tài khoản có sẵn không bị ảnh hưởng.

## 6. Chạy chương trình

### 6.1 Ứng dụng

**Cách 1 — bấm file:** bấm đúp **`CHAY_APP.cmd`**. Chưa cài đặt thì file này báo cần chạy `CAI_DAT.cmd` trước.

**Cách 2 — dòng lệnh** (tại thư mục dự án):

```powershell
.venv\Scripts\python.exe -m streamlit run src\app\main.py
```

Trình duyệt mở `http://localhost:8501` (không tự mở thì dán địa chỉ này vào trình duyệt). Giữ cửa sổ lệnh trong
lúc dùng; đóng cửa sổ (hoặc bấm `Ctrl+C`) là tắt ứng dụng.

**Quy trình dùng**

1. Tab **⚡ Bảng điện** → bấm **▶ Bật kết nối SSI** (trong giờ giao dịch 9:00–15:00 thứ Hai–Sáu giá mới chạy;
   ngoài giờ bảng hiện số liệu cuối phiên gần nhất kèm nhãn). Chưa có khóa trong `.env` thì ứng dụng báo thiếu khóa
   và chỉ cách gắn; SSI từ chối khóa hoặc mất mạng thì bảng điện hiện dải đỏ "Chưa có dữ liệu trực tiếp" kèm lý do.
2. Lần đầu nhập **số vốn ảo** (ví dụ 100 triệu).
3. **Bấm vào một giá** trên bảng để điền phiếu lệnh (giá bên bán → MUA, giá bên mua → BÁN), chọn loại lệnh
   (danh sách tự đổi theo sàn và phiên, mỗi loại có giải thích), bấm **ĐẶT MUA / ĐẶT BÁN**.
4. Theo dõi ở dải dưới bảng điện, tab **💼 Tài sản**, **📊 Hiệu quả đầu tư**. Muốn vay khi mua: tích **Dùng tiền vay**
   trên phiếu lệnh (chưa bật margin thì app tự bật). Nạp thêm tiền, tạo thêm tài khoản: tab **👤 Tài khoản**.

**Ngoài giờ hoặc không có khóa SSI:** tab **⏪ Phát lại** → **▶ Mở phòng phát lại** → nhập vốn → **▶ Phát**.

Dịch vụ bảng điện tự ngắt sau 15:05 hoặc khi 10 phút không ai xem; dịch vụ phát lại tự dừng khi 10 phút
không ai xem. Có thể chạy tay: `scripts\xem_truc_tiep.py` / `scripts\phat_lai.py` (thêm `--stop` để dừng).

### 6.2 Bộ ghi dữ liệu (tùy chọn, cần khóa SSI)

Ghi luồng WebSocket của SSI để có dữ liệu phát lại, kiểm chứng và giá cuối phiên. Bật/tắt ở tab
**🗄️ Lưu trữ**; mặc định **tắt**, không có gì chạy ngầm.

- **Tự động thu theo lịch** (ô tick): app bật một tiến trình ghi chạy nền, tách khỏi app. Ngày nào (thứ Hai–Sáu)
  cũng tự thu, kể cả khi đóng tab hay tắt app; bỏ tick thì dừng. Tắt hoặc khởi động lại máy thì tiến trình tắt
  theo; mở app một lần, app thấy ô vẫn tick sẽ tự bật lại.
- **Thu hôm nay / Dừng thu** (khi không tick): thu các khung giờ còn lại của hôm nay; bấm Dừng lúc nào thì dữ liệu
  giữ tới lúc đó.
- Trang hiện trạng thái thật của bộ ghi (đang thu, đang chờ khung kế tiếp, đã dừng và lý do), giờ bắt đầu/kết thúc
  lần thu gần nhất, lúc bật/tắt tự động thu.
- Ghi 08:50–11:35 và 12:55–15:05; nghỉ trưa ngắt kết nối. Ngày lễ: không có tin trong 30 phút thì tự dừng.
  Mỗi lúc chỉ có một bộ ghi chạy.
- Nhận tin cả 3 sàn nhưng **chỉ lưu tin gốc của HOSE**; cuối phiên chụp lại bảng giá cả 3 sàn.
- Cứ 30 phút nén phần đã ghi (XZ). Bộ ghi giữ tối đa **N phiên** gần nhất (N từ 1 tới 15, mặc định 15),
  chọn ở tab Lưu trữ. Số tính theo phiên có giao dịch, không tính ngày nghỉ hay ngày ghi thử. Phiên cũ hơn bị xóa
  sau khi nén xong phiên mới; chỉ xóa dữ liệu thô, ảnh chụp cuối phiên, giá đóng cửa và tài khoản ảo vẫn giữ.
- Xem bây giờ bộ ghi sẽ làm gì: `.venv\Scripts\python.exe scripts\auto_recorder.py --plan`.

### 6.3 Các script khác

| Lệnh (`.venv\Scripts\python.exe scripts\...`) | Việc |
|---|---|
| `normalize_day.py 2026-11-19` | Chuẩn hóa toàn bộ một phiên đã ghi vào kho SQLite `data/normalized/<ngày>.sqlite`, kèm báo cáo chất lượng dữ liệu `<ngày>_chat_luong.json`. Chạy lại không tạo dòng trùng |
| `doi_chieu_khop.py [mã tài khoản]` | Kiểm lại mọi lần khớp của một tài khoản ảo với sổ lệnh thật đã lưu lúc khớp |
| `lay_danh_muc.py` | Lấy danh mục mã + giá tham chiếu/trần/sàn hôm nay qua REST |
| `tao_data_sample.py --day 2026-11-18 --top 30` | Tạo lại `data_sample/` từ dữ liệu đã ghi |

## 7. Kiểm thử

```powershell
.venv\Scripts\python.exe -m pytest tests -q
```

- **663 kiểm thử tự động** trong `tests/` (đạt hết ngày 02/12/2026), không gọi mạng: quy định sàn, lịch giao dịch và
  T+2, sổ lệnh, khớp liên tục và định kỳ, tài khoản, phí – thuế, lãi/lỗ, margin, lưu/nạp tài khoản, chuẩn hóa dữ
  liệu, bộ ghi, phát lại, phân tích, giao diện (Streamlit AppTest), kiểm thử tích hợp dữ liệu → lệnh → khớp → T+2
  → lãi/lỗ, và kiểm thử trên **dữ liệu thật** `data_sample/`. Nhiều kiểm thử có **ví dụ tính tay** trong mã.
- Kiểm định trên dữ liệu thật: `data_sample/README.md` (đối chiếu WebSocket với REST); đối chiếu lại mọi lần khớp
  của một tài khoản với sổ lệnh thật đã lưu: `scripts\doi_chieu_khop.py <mã tài khoản>`.

## 8. Cấu trúc thư mục

```
README.md  requirements.txt  .env.example  .gitignore
CAI_DAT.cmd  CHAY_APP.cmd  KIEM_TRA_SSI.cmd   cài đặt, chạy app, kiểm tra khóa SSI
.streamlit/config.toml       giao diện (màu, chủ đề sáng/tối)
src/
  ssi_api/     kết nối SSI: bộ ghi (recorder, auto), chuẩn hóa tin SSI (normalize), dịch vụ bảng điện
               (live_hub), phòng phát lại (replay_hub), danh mục REST (refdata), giá ngày (daily), cuối phiên (eod)
  data/        định dạng chuẩn hóa (schema), dữ liệu thô (raw_store), kho SQLite (store), nguồn dữ liệu chung
               (source), đọc phiên đã ghi và đồng hồ phát lại (replay), giá ngày/cuối phiên (market_store)
  finance/     quy định 3 sàn (rules), lịch và T+ (calendar), sổ lệnh (orders), khớp lệnh (matching), tài khoản
               (account), lãi/lỗ (pnl), margin (margin, margin_catalog), lưu/nạp (persistence), hướng dẫn lệnh
               (order_guide), mô phỏng "nếu như" (what_if); data/ = danh mục ký quỹ VPBankS 21/10/2026
  analytics/   hiệu quả (performance, investment), rủi ro (risk), chi phí ẩn (costs), hành vi (behavior)
  app/         giao diện Streamlit: main.py, views/ (các tab), components/ (bảng điện HTML/JS, bố cục),
               trading_desk (nối tài khoản với dữ liệu), evidence (bằng chứng khớp), guide (nội dung hướng dẫn),
               recorder_control (bật/tắt bộ ghi), storage (số phiên giữ lại)
scripts/       các lệnh chạy ở Mục 6
tests/         kiểm thử tự động (pytest)
docs/          tài liệu kỹ thuật (Mục 12)
data_sample/   dữ liệu thật mẫu (phiên HOSE 18/11/2026, 30 mã) — xem data_sample/README.md
data/          raw/ (dữ liệu thật đã ghi), thi_truong/ (giá ngày, cuối phiên), accounts/ (tài khoản ảo minh
               họa) — xem Mục 5; khi chạy app tạo thêm log, kho chuẩn hóa, file cài đặt
```

## 9. Cấu trúc dữ liệu

Từ điển đầy đủ (từng trường, kiểu, đơn vị, khóa gốc của SSI): **[`docs/tu_dien_du_lieu.md`](docs/tu_dien_du_lieu.md)**.

**Quy ước chung:** giá là số nguyên **đồng**; khối lượng là **cổ phiếu**; mọi thời gian lưu và hiển thị theo
**Asia/Ho_Chi_Minh (UTC+7)**; dữ liệu thiếu là rỗng (`None`), không thay bằng 0.

**Đối tượng chuẩn hóa** (`src/data/schema.py`): `Quote` (sổ lệnh 3 mức tốt nhất mỗi bên được dùng để khớp),
`Trade` (một lần khớp thật), `DailyInfo` (tham chiếu/trần/sàn), `IndexSnapshot` (chỉ số, độ rộng thị trường),
`SessionStatus` (trạng thái phiên), `ForeignFlow` (khối ngoại), `SymbolSnapshot` (ảnh chụp mới nhất của một mã).

| Đường dẫn | Nội dung |
|---|---|
| `data/raw/<ngày>/<loại>.jsonl.xz` | Tin gốc của SSI, mỗi dòng `{"recv": giờ máy nhận, "source": "ssi", "frame": khung tin nguyên văn}`. Loại: `quote` (sổ lệnh), `trade` (khớp lệnh), `index` (chỉ số), `market` (trạng thái phiên) |
| `data/raw/<ngày>/masterdata.json` | Danh mục mã, giá tham chiếu/trần/sàn đầu ngày (REST) |
| `data/raw/<ngày>/summary.json`, `data/raw/status.json` | Số dòng, dung lượng trước/sau nén; trạng thái kết nối của bộ ghi |
| `data/normalized/<ngày>.sqlite` | Kho đã chuẩn hóa: bảng `quotes`, `trades`, `daily_info`, `indices`, `sessions`, `foreign_flow` |
| `data/thi_truong/gia_ngay.csv` | Giá mở/cao/thấp/đóng cửa, KL, GT theo ngày (REST) của mã đang giữ và VN-Index |
| `data/thi_truong/cuoi_phien/<ngày>.json` | Ảnh chụp bảng giá cuối phiên 3 sàn. Phiên ghi thiếu thì có thêm khóa `bu_rest` (mã đã lấy lại giá cuối ngày qua REST) |
| `data/thi_truong/nganh.json` | Ngành (phân ngành ICB) của các mã đã giao dịch, lấy qua SSI REST, chỉ hỏi mã chưa có |
| `data/accounts/live/`, `data/accounts/replay/` | Tài khoản ảo (JSON có mã kiểm tra), tách riêng trực tiếp và phát lại |
| `data/accounts/.../<mã TK>_khop.jsonl` | **Bằng chứng khớp**: mỗi lần lệnh giả lập khớp, lưu sổ lệnh thật lúc đó (giờ gốc của sàn, các mức giá/KL) hoặc giá/KL thật của đợt ATO/ATC |
| `data/cai_dat_luu_tru.json`, `data/cai_dat_bo_ghi.json`, `data/bo_ghi_trang_thai.json` | Cài đặt ở tab Lưu trữ (số phiên giữ lại, bật tự động thu) và trạng thái bộ ghi |
| `data/logs/` | Log bộ ghi, dịch vụ bảng điện, phát lại |

**Trường dữ liệu dùng chính:** giá tham chiếu/trần/sàn; 3 mức giá mua/bán và khối lượng; giá, khối lượng
từng lần khớp và khối lượng lũy kế; giá mở/cao/thấp/đóng cửa; tổng khối lượng và giá trị; trạng thái phiên
(ATO, LO, nghỉ trưa, ATC, đóng cửa); giá trị chỉ số VN-Index, VN30.

**Xử lý chất lượng dữ liệu** (`src/ssi_api/normalize.py`, đếm theo lý do trong báo cáo chất lượng):
thiếu mã, sai kiểu, số không hợp lệ → bỏ và đếm; sổ lệnh gửi lại y hệt → bỏ (trùng); khối lượng lũy kế giảm →
đến muộn; giá ngoài trần/sàn → bỏ; giờ sàn lệch giờ máy nhiều → vẫn dùng nhưng ghi chú. Mất kết nối: dịch vụ
tự nối lại; dữ liệu cũ quá 5 giây thì không khớp lệnh bằng giá cũ; giao diện báo rõ trạng thái kết nối.
Dữ liệu thật phiên 19/11/2026: nhận 1.117.137 tin sổ lệnh, bỏ 262.126 bản trùng; kho chuẩn hóa khớp tuyệt đối
giá đóng cửa và tổng khối lượng của SSI REST ở các mã đối chiếu.

## 10. Giới hạn đã biết

**Nguồn dữ liệu**
- Sản phẩm lấy dữ liệu từ **SSI FastConnect Data**.
- SSI không gửi dữ liệu **khối ngoại** qua luồng trực tiếp, nên bảng điện hầu như không có cột này.
- Bộ ghi chỉ lưu tin gốc của **HOSE** (để tiết kiệm dung lượng); HNX, UPCoM chỉ có ảnh chụp cuối phiên. Vì vậy
  **phát lại chỉ có HOSE**, không thử được lệnh PLO, MOK, MAK khi phát lại.
- Bộ ghi chỉ chạy khi máy bật, có mạng và đã bật thu ở tab Lưu trữ; khởi động lại máy thì phải mở app một lần để
  bộ ghi tự chạy lại. Máy tắt hay mất mạng thì phiên đó thiếu dữ liệu. Riêng bảng điện ngoài giờ: nếu phiên ghi
  thiếu, dịch vụ bảng điện tự lấy lại giá và khối lượng cuối ngày qua SSI REST (chạy ngầm khoảng 15 phút cho
  ~1.500 mã, không lấy chứng quyền), nhưng **không lấy lại được dư mua/bán** lúc đóng cửa nên các ô đó để trống.
  Phát lại vẫn chỉ có phần đã ghi. Phiên 17/11/2026 không phát lại được vì lưu nhầm danh mục giá của ngày trước
  (đã sửa); phiên 09/11 chỉ có 08:58–09:36.
- Trước 19/11/2026, mỗi lần SSI đổi mã truy cập (~14 phút/lần) bị hở khoảng 10–13 giây tin; đã sửa, từ 19/11
  khoảng hở dưới 2 giây.

**Cách khớp lệnh giả lập** (chi tiết: [`docs/quy_tac_giao_dich.md`](docs/quy_tac_giao_dich.md))
- App chỉ thấy **3 mức giá tốt nhất** mỗi bên mà sàn công bố, không thấy toàn bộ hàng chờ. Lệnh treo đúng giá
  tốt nhất có thể khớp chậm hơn ngoài đời; lệnh rất lớn vượt quá 3 mức thì phần dư xử lý theo loại lệnh.
- Lệnh giả lập **không làm thay đổi giá thật**. Nhiều tài khoản ảo cùng mua một mức giá đều có thể được khớp,
  dù ngoài đời chỉ đủ cho một người; các tài khoản ảo không khớp lệnh với nhau.
- Đợt mở cửa/đóng cửa (ATO, ATC, PLO) khớp theo **giá thật của sàn**; lệnh đặt sát giá có thể được khớp dù
  ngoài đời chưa chắc. Không tính trượt giá cho các đợt này.
- Chỉ nhận **lô chẵn** (bội số 100); không có lô lẻ, giao dịch thỏa thuận, phái sinh.
- Cho đặt lệnh LO lúc **nghỉ trưa** (vào khớp từ 13:00): đây là quy ước của app, ngoài đời tùy công ty chứng khoán.
- SSI không báo phiên PLO của HNX; app tự hiểu 14:45–15:00 là PLO.
- Một số quy định sàn tra từ tài liệu của công ty chứng khoán, chưa đối chiếu văn bản gốc của Sở; ở những chỗ đó
  app chọn cách thận trọng (danh sách ở Mục 12 của `docs/quy_tac_giao_dich.md`). Lịch nghỉ lễ chỉ có năm 2026.
- Từ 28/12/2026 cổ phiếu niêm yết HNX chuyển sang giao dịch trên HOSE; sản phẩm theo quy định áp dụng trước mốc đó.

**Tài khoản, phí, thuế**
- **Chưa có quyền của cổ đông** như app chứng khoán thật: không tự nhận **cổ tức tiền mặt**, **cổ tức bằng cổ
  phiếu, cổ phiếu thưởng**, **quyền mua cổ phiếu phát hành thêm**, tách/gộp cổ phiếu. Ngày chốt quyền, giá thị
  trường bị điều chỉnh giảm nhưng app không cộng tiền hay cổ phiếu bù lại, nên **lãi/lỗ trên app có thể trông
  xấu hơn thực tế** nếu đang giữ mã có sự kiện quyền.
- Phí giao dịch cố định 0,15% mỗi lần mua/bán (chỉnh được), không mô phỏng từng gói phí hay ưu đãi; chưa tính phí
  lưu ký, phí chuyển khoản. Thuế bán 0,1% giá trị bán.
- Không có ứng trước tiền bán, mua bán trong ngày (T+0), bán khống. Tiền ảo chỉ nạp thêm, không có rút tiền.

**Margin**
- Chỉ mô phỏng **một gói** (Tiêu chuẩn, lãi 13,5%/năm) theo chính sách công bố của VPBankS; chưa có các gói ưu
  đãi. Đây là mô hình học tập, **không phải sản phẩm chính thức** của VPBankS.
- Danh mục mã được vay cố định theo bản 21/10/2026, không tự cập nhật. Tỷ lệ tính tài sản bảo đảm lấy bằng tỷ lệ
  cho vay và không áp giá chặn (VPBankS không công bố hai số này).
- Trong phiên, tỷ lệ ký quỹ tính theo **giá tham chiếu** (đúng cách VPBankS mô tả), nên giá giảm mạnh trong phiên
  chưa làm bị call ngay; bị call thường hiện sau khi hết phiên.
- Bán giải chấp được mô phỏng bằng lệnh bán giá sàn khớp theo sổ lệnh công khai; chưa có gia hạn khoản vay,
  thông báo qua tin nhắn/email.
- **Không tách tiểu khoản.** Ở VPBankS, một tài khoản có tiểu khoản Thường và tiểu khoản Ký quỹ; dư nợ ghi trên
  tiểu khoản ký quỹ, và chỉ tiền vào tiểu khoản đó mới tự động thu nợ. App gộp tất cả vào một tài khoản (lệnh
  mua nào tích "Dùng tiền vay" thì mới vay), nên **mọi khoản tiền vào** (tiền bán mã bất kỳ, tiền nạp thêm) đều tự
  trả nợ margin trước, phần còn lại mới thành tiền khả dụng. Cổ phiếu mua bằng tiền của mình (mã có trong danh mục
  ký quỹ) cũng được tính là tài sản bảo đảm và có thể bị bán giải chấp. App báo mỗi lần tiền bán về đã tự trả nợ
  (tab Tài sản và tab Margin → Thông báo) và hiện ô "Nợ margin" trên hàng thẻ tab Tài sản.

**Hiệu quả đầu tư và phát lại**
- Thời gian tập ngắn (vài tuần) nên các kỳ 1 tháng trở lên, Beta, so sánh theo tháng/năm ghi "chưa đủ dữ liệu"
  hoặc chỉ có một tháng chưa trọn. Một số ngưỡng (UCITS, Barber & Odean, Odean) là chuẩn nước ngoài, dùng làm mốc
  tham khảo cho người mới.
- Điểm rủi ro 1–10 dùng các mốc có nguồn (UCITS, VPBankS) nhưng trọng số và thang điểm do app tự đặt, không phải
  chuẩn chính thức. Điểm của các tháng trước dựng lại từ sổ khớp lệnh và giá đóng cửa, không có tỷ lệ ký quỹ lúc đó.
- Với tài khoản phát lại, Hiệu quả đầu tư tính tới giờ đang phát lại; ngày đang phát chưa tới 15:00 thì định giá bằng
  giá đóng cửa phiên trước (không dùng giá cuối ngày khi chưa phát tới).
- Phát lại chạy theo giờ máy nhận tin lúc ghi (chậm hơn giờ sàn khoảng 0,6 giây). "Sang phiên sau" khi còn lệnh
  chờ phải chạy nhanh phần còn lại của phiên, mất vài chục giây tới vài phút tùy máy, số mã có lệnh chờ và giờ còn
  lại; trong lúc đó không đặt lệnh được. Chỉ lùi được về mốc trong phiên mà phòng đã phát đi qua (app chụp tài
  khoản lúc đi qua mốc); lùi về thì mọi thứ làm sau mốc bị hoàn tác. Tab Mô phỏng chỉ dùng tài khoản
  trực tiếp. "Về đầu phiên" trả tài khoản phát lại về đúng lúc mở phiên, nên mọi thay đổi sau mốc
  đó (kể cả nạp thêm vốn) cũng mất.

**Kỹ thuật**
- Chạy trên một máy, một người dùng, không có đăng nhập; chưa đưa lên máy chủ công khai.
- Thư viện SSI được khóa ở phiên bản 3.3.2 vì bộ ghi dùng phần bên trong của thư viện; nâng cấp phải kiểm tra lại.
- Kho dữ liệu chuẩn hóa (SQLite) khá lớn (~276 MB/phiên) và chuẩn hóa một phiên mất khoảng 8 phút; kho chỉ dùng để
  nghiên cứu, phát lại đọc thẳng dữ liệu thô đã nén.

## 11. An toàn và sử dụng có trách nhiệm

- **Không có đường gửi lệnh thật**: mã nguồn không gọi bất kỳ API đặt/sửa/hủy lệnh nào; chỉ đọc dữ liệu thị trường.
- Không chứa thông tin xác thực: khóa SSI chỉ nằm trong `.env` (không nộp); script kiểm tra không in token.
- Tôn trọng giới hạn tần suất: dữ liệu thời gian thực đi qua WebSocket; REST chỉ gọi khi cần (danh mục đầu ngày,
  giá đóng cửa theo ngày, chỉ hỏi phần còn thiếu), lỗi xác thực thì thử lại thưa dần.
- Dữ liệu SSI và `data_sample/` **chỉ dùng cho học tập, nghiên cứu, chấm đồ án**; không thương mại, không phân phối lại.
- Sản phẩm là **công cụ học tập**, không phải khuyến nghị đầu tư.

## 12. Tài liệu kỹ thuật

| File | Nội dung |
|---|---|
| [`docs/tu_dien_du_lieu.md`](docs/tu_dien_du_lieu.md) | Từ điển dữ liệu: từng trường, kiểu, đơn vị, khóa gốc SSI; định dạng file; kết quả đối chiếu với dữ liệu thật |
| [`docs/quy_tac_giao_dich.md`](docs/quy_tac_giao_dich.md) | Quy định 3 sàn (phiên, loại lệnh, bước giá, biên độ, T+2, phí, thuế, margin), cách bộ máy giả lập khớp lệnh, giả định của sản phẩm, nguồn |
| [`docs/phan_tich.md`](docs/phan_tich.md) | Công thức phân tích: hiệu quả (TWR), rủi ro, chi phí ẩn, hành vi, điểm rủi ro; ngưỡng và nguồn |
| [`data_sample/README.md`](data_sample/README.md) | Mô tả dữ liệu thật mẫu và kết quả đối chiếu WebSocket với REST |

## 13. Nguồn tham khảo chính

- SSI FastConnect API: https://developers.ssi.com.vn/ (thư viện `ssi-sdk` 3.3.2).
- Quy định giao dịch và hệ thống KRX: FPTS, *Cẩm nang hệ thống KRX* (2025); trang quy định giao dịch HOSE/HNX/UPCoM
  của FPTS và SSI; lịch nghỉ giao dịch 2026 của HOSE, HNX; thông báo thanh toán của VSDC.
- Thuế chuyển nhượng chứng khoán 0,1%: Nghị định 253/2026/NĐ-CP (Cổng thông tin Chính phủ).
- Margin: chính sách eMargin, hướng dẫn giao dịch ký quỹ, biểu lãi suất và danh mục ký quỹ 21/10/2026 của VPBankS.
- Hiệu quả đầu tư: GIPS (CFA Institute); Chỉ thị UCITS 2009/65/EC Điều 52; Sharpe (1964), *Journal of Finance*
  19(3) (CAPM, Beta); Barber & Odean (2000), *Journal of Finance* 55(2); Odean (1998), *Journal of Finance* 53(5);
  phân ngành ICB do SSI cung cấp.
- Thư viện: Streamlit, pandas, Altair, websockets.

Đường dẫn đầy đủ và ngày tra từng nguồn: `docs/quy_tac_giao_dich.md` (Mục 13) và `docs/phan_tich.md`.
