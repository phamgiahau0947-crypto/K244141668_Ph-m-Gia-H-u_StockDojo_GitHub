# data_sample — Mẫu dữ liệu thị trường thật (phiên HOSE 18/11/2026)

> **Mục đích sử dụng:** chỉ phục vụ **học tập, nghiên cứu và chấm đồ án** môn *Gói phần mềm ứng dụng cho tài chính 1*.
> Không dùng cho mục đích thương mại, không phân phối lại, **không phải khuyến nghị đầu tư**.
> Nguồn dữ liệu: **SSI FastConnect Data API** (Công ty Cổ phần Chứng khoán SSI). Dữ liệu giá thuộc SSI và
> Sở Giao dịch Chứng khoán; đồ án chỉ trích một phần nhỏ để minh chứng.

## 1. Đây là gì
Đây là **một phần nhỏ của dữ liệu thật** mà bộ ghi tự động của đồ án (`scripts/auto_recorder.py`) thu qua
**WebSocket** của SSI FastConnect trong phiên **Thứ Tư 18/11/2026**, sàn **HOSE**. Mẫu **không phải dữ liệu tự
dựng**: mỗi dòng tin được giữ **nguyên văn** như lúc nhận (không sửa giá, không làm tròn), chỉ lọc bớt theo mã.

- **30 mã cổ phiếu HOSE** có tổng giá trị khớp lớn nhất trong ngày (tính từ chính tin khớp lệnh đã thu):
  FPT, HPG, VIC, VCB, VIX, SHB, VPB, KDH, VHM, TCB, POW, SSI, MBB, GEX, HDB, MSN, CTG, BSR, MSB, VND, BID, ACB,
  VCI, VNM, PVT, NKG, MWG, GMD, NVL, TPB. Danh sách kèm giá trị khớp nằm trong `raw/2026-11-18/summary.json`.
- **Chỉ số** VNINDEX, VN30 và **cờ trạng thái phiên** của các sàn (HOSE, HNX, UPCoM, phái sinh).
- Khung giờ: sổ lệnh 09:00:01 → 14:45:23; khớp lệnh 09:15:01 (kết quả ATO) → 14:45:23 (kết quả ATC);
  chỉ số 08:59:59 → 15:03:34. Gồm cả đợt mở cửa (ATO), khớp liên tục, nghỉ trưa, đợt đóng cửa (ATC).
- Dung lượng khoảng 6,8 MB (nén XZ).

## 2. Dùng để làm gì
1. **Chạy kiểm thử trên dữ liệu thật**: `tests/test_data_sample.py` (đọc mẫu bằng đúng code của sản phẩm).
2. **Minh chứng kiểm chứng (tiêu chí 2 và 6 của đề)**: đối chiếu chéo dữ liệu WebSocket với giá đóng cửa lấy qua
   **REST** (kênh độc lập) và với ảnh chụp cuối phiên — xem mục 5.
3. **Chạy thử không cần khóa SSI**: người chấm không có khóa API vẫn xem được dữ liệu có thật; tab **⏪ Phát lại**
   dùng mẫu này (khi `data/raw/` không có phiên 18/11) để đặt lệnh giả lập trên sổ lệnh thật của phiên 18/11.
4. **Ví dụ cho báo cáo** (từ điển dữ liệu, ví dụ tính tay).

## 3. Cấu trúc thư mục
| File | Nội dung |
|---|---|
| `raw/2026-11-18/quote.jsonl.xz` | Sổ lệnh (10 mức mua, 10 mức bán) — 385.661 tin |
| `raw/2026-11-18/trade.jsonl.xz` | Từng lần khớp lệnh — 187.868 tin |
| `raw/2026-11-18/index.jsonl.xz` | Chỉ số VNINDEX, VN30 — 6.764 tin |
| `raw/2026-11-18/market.jsonl.xz` | Cờ trạng thái phiên (ATO, LO, BREAK, ATC, C) — 35 tin |
| `raw/2026-11-18/masterdata.json` | Giá tham chiếu/trần/sàn đầu ngày của 30 mã (SSI REST `masterdata`) |
| `raw/2026-11-18/summary.json` | Thông tin mẫu: nguồn, cách chọn mã, số dòng, dung lượng |
| `thi_truong/cuoi_phien/2026-11-18.json` | Ảnh chụp cuối phiên của 30 mã + 2 chỉ số (bộ ghi lưu) |
| `thi_truong/gia_ngay.csv` | Giá mở/cao/thấp/đóng cửa, KL, GT theo ngày (SSI REST `securitiesSummary`) của các mã trong mẫu + VNINDEX |

Cùng định dạng với thư mục `data/` của sản phẩm, nên đọc được bằng chính các hàm của sản phẩm.

## 4. Định dạng
Mỗi dòng của file `.jsonl.xz` là một JSON: `{"recv": giờ máy nhận (UTC+7), "source": "ssi", "frame": khung tin gốc}`.
Ví dụ một lần khớp (kết quả đợt ATO của BID):
```json
{"recv":"2026-11-18T09:15:01.394654+07:00","source":"ssi","frame":{"channel":"DATA","topic":"trade.BID",
 "data":{"s":"BID","t":"2026/11/18 09:15:00.030","p":"30750","q":"200","a":"30750","si":"S","o":"30750",
 "h":"30750","l":"30750","v":"200"}}}
```
- `t`: giờ của sàn; `recv`: giờ máy đồ án nhận được (chậm hơn vài giây).
- Giá tính bằng **đồng** (chuỗi số), khối lượng tính bằng **cổ phiếu**; trong sổ lệnh, ô trống là `["0","0"]`.
- Nghĩa từng khóa và cách chuẩn hóa: `docs/tu_dien_du_lieu.md`.

Đọc bằng Python (trong thư mục dự án):
```python
from pathlib import Path
from datetime import date, datetime
import json
from src.data.raw_store import iter_lines
from src.ssi_api.normalize import SsiNormalizer

day = Path("data_sample/raw/2026-11-18")
norm = SsiNormalizer(date(2026, 11, 18))
norm.load_masterdata(json.loads((day / "masterdata.json").read_text(encoding="utf-8"))["rows"])
for line in iter_lines(day, "trade"):
    row = json.loads(line)
    norm.feed(row["frame"], datetime.fromisoformat(row["recv"]))
print(norm.snapshot("HPG"))   # giá khớp cuối, KL, tham chiếu/trần/sàn...
```

## 5. Kết quả kiểm chứng trên mẫu (`tests/test_data_sample.py`, 18/11/2026)
- **Khớp với REST (kênh độc lập):** HPG, VIC, SSI, SHB — giá đóng cửa và **tổng khối lượng khớp** tính từ luồng
  WebSocket trùng **tuyệt đối** với SSI REST `securitiesSummary` (ví dụ HPG đóng cửa 20.450 đ, 21.967.200 CP).
  VNINDEX đóng cửa 1.703,01 trùng REST. (26 mã còn lại không có dòng REST ngày 18/11 trong file giá ngày.)
- **Khớp với ảnh chụp cuối phiên:** cả 30/30 mã trùng giá cuối và tổng khối lượng.
- **Nhận ra kết quả đợt định kỳ từ dữ liệu thật:** ATO ở giờ sàn 09:15:00.030 và ATC ở 14:45:00.009 cho cả 30 mã;
  giá đợt ATC bằng giá đóng cửa.
- **Chất lượng dữ liệu** (chuẩn hóa toàn bộ mẫu): 98.908 bản sổ lệnh gửi lại y hệt bản trước bị bỏ (`trung`),
  9 tin cờ phiên của sàn phái sinh (DER, ngoài phạm vi); không có tin sai kiểu, sai đơn vị giá hay giá ngoài trần/sàn; 202 tin có giờ sàn
  lệch giờ máy hơn 10 phút (vẫn dùng, có đếm).

## 6. Giới hạn
- Chỉ **sàn HOSE** và **30 mã** (không có HNX/UPCoM nên không có lệnh PLO, MOK, MAK; không đại diện toàn thị trường).
- Bộ ghi phải đổi token SSI khoảng 14 phút/lần; mỗi lần có thể **hở vài giây tới ~11 giây** tin sổ lệnh/khớp lệnh
  (đã sửa từ 19/11/2026: phiên 19/11 không còn khoảng hở nào quá 3 giây). Khối lượng lũy kế `v` do sàn tính nên
  vẫn đúng dù hở tin.
- Ảnh chụp cuối phiên 18/11: giá tham chiếu/trần/sàn được bổ sung từ `masterdata.json` cùng ngày (lúc chụp bộ ghi
  chưa nạp được danh mục đúng ngày). Giá theo ngày của các ngày cũ trong `gia_ngay.csv` do SSI REST trả về nguyên văn,
  có thể là giá đã điều chỉnh theo quyền (có số lẻ).
- Dữ liệu thô gốc trong `data/raw/` không nộp kèm bài (và có thể bị xóa khi bật chế độ chỉ giữ N phiên gần nhất);
  mẫu này là bản lưu lại.

## 7. Cách tạo lại
```
.venv\Scripts\python.exe scripts\tao_data_sample.py --day 2026-11-18 --top 30
```
Script chỉ đọc `data/`, chỉ ghi vào `data_sample/`, và tự dừng nếu thấy chuỗi giống thông tin xác thực
(token, khóa, mật khẩu). Mẫu không chứa thông tin tài khoản, khóa API hay IP.
