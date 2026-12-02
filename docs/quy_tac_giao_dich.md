# Quy định giao dịch và cách StockDojo áp dụng

Tài liệu này ghi các quy định giao dịch cổ phiếu trên HOSE, HNX, UPCoM mà bộ máy giả lập của StockDojo làm theo:
lịch phiên, loại lệnh, nguyên tắc khớp lệnh của hệ thống KRX, bước giá, biên độ, thanh toán T+2, phí, thuế và
ký quỹ (margin). Mỗi phần có hai lớp: **quy định của thị trường** (kèm nguồn ở Mục 13) và **cách sản phẩm áp
dụng**. Những điểm chưa đối chiếu được với văn bản gốc của Sở được gom ở Mục 12 "Giả định của sản phẩm".

Mã nguồn tương ứng: `src/finance/rules.py` (quy định sàn), `calendar.py` (lịch và T+), `orders.py`, `matching.py`
(sổ lệnh, khớp lệnh), `account.py` (tài khoản, phí, thuế, T+2), `margin.py`, `margin_catalog.py` (ký quỹ),
`order_guide.py` (giải thích lệnh trong ứng dụng).

**Mức tin cậy của nguồn.** Quy định trong tài liệu chủ yếu lấy từ tài liệu tổng hợp của công ty chứng khoán (FPTS,
SSI) và văn bản công bố của HOSE, HNX, VSDC, VPBankS. Văn bản Quy chế giao dịch gốc của HOSE/HNX chưa đọc được trực
tiếp; chỗ nào nguồn chưa rõ, sản phẩm chọn cách thận trọng và ghi ở Mục 12.

---

## 1. Bối cảnh

- Hệ thống giao dịch KRX vận hành trên HOSE từ **05/05/2025**; quy tắc khớp lệnh thống nhất cho toàn thị trường.
- Cổ phiếu niêm yết trên HNX chuyển sang giao dịch trên HOSE từ **28/12/2026** (phiên cuối trên HNX 23/12/2026).
  Sản phẩm mô phỏng đủ 3 sàn theo quy định đang áp dụng tại thời điểm thực hiện.
- Các phương án đang được nghiên cứu (giao dịch xuyên trưa, nới biên độ, rút ngắn chu kỳ thanh toán, bỏ phiên
  định kỳ) chưa áp dụng nên sản phẩm không mô phỏng.
- Giao dịch trong ngày (T+0) và bán khống chưa được áp dụng trên thị trường: sản phẩm không cho bán cổ phiếu chưa về.

## 2. Lịch phiên và loại lệnh theo sàn (lô chẵn, cổ phiếu)

| Giờ | HOSE | HNX | UPCoM |
|---|---|---|---|
| 09:00–09:15 | Định kỳ mở cửa (ATO): **LO, ATO** | Liên tục: **LO, MTL, MOK, MAK** | Liên tục: **LO** |
| 09:15–11:30 | Liên tục: **LO, MTL** | Liên tục: LO, MTL, MOK, MAK | Liên tục: LO |
| 11:30–13:00 | Nghỉ trưa | Nghỉ trưa | Nghỉ trưa |
| 13:00–14:30 | Liên tục: LO, MTL | Liên tục: LO, MTL, MOK, MAK | Liên tục: LO |
| 14:30–14:45 | Định kỳ đóng cửa (ATC): **LO, ATC** | Định kỳ đóng cửa: **LO, ATC** | Liên tục: LO |
| 14:45–15:00 | Hết giờ khớp lệnh (chỉ thỏa thuận) | Sau giờ: **PLO** | Liên tục: LO |

- HNX không có phiên ATO; giá mở cửa hình thành từ khớp liên tục.
- UPCoM chỉ có lệnh LO và chỉ khớp liên tục.
- Trên KRX, lệnh MP của HOSE được thay bằng **MTL** (nguyên tắc khớp như MP cũ).
- Không giao dịch thứ Bảy, Chủ nhật và ngày nghỉ lễ (Mục 8).

## 3. Các loại lệnh

| Lệnh | Sàn | Phiên | Cách hoạt động | Phần chưa khớp |
|---|---|---|---|---|
| **LO** (giới hạn) | Cả 3 | Mọi phiên khớp lệnh | Mua tại giá đặt **hoặc thấp hơn**, bán tại giá đặt **hoặc cao hơn** | Nằm trên sổ tới khi hủy hoặc hết ngày; LO đặt trong ATO còn hiệu lực sang phiên liên tục |
| **ATO** | HOSE | 09:00–09:15 | Không ghi giá, khớp tại giá mở cửa | Tự hủy sau khi xác định giá mở cửa |
| **ATC** | HOSE, HNX | 14:30–14:45 | Không ghi giá, khớp tại giá đóng cửa | Hết hiệu lực sau khi xác định giá đóng cửa |
| **MTL** (thị trường giới hạn) | HOSE, HNX | Khớp liên tục | Mua ở giá bán thấp nhất / bán ở giá mua cao nhất đang có, lần lượt qua các mức giá | Chuyển thành **LO**: mua = giá khớp cuối + 1 bước giá, bán = giá khớp cuối − 1 bước giá; nếu giá khớp cuối là trần (mua) hoặc sàn (bán) thì đặt tại trần/sàn |
| **MOK** (khớp toàn bộ hoặc hủy) | HNX | Khớp liên tục | Phải khớp toàn bộ ngay khi nhập | Không khớp đủ thì hủy cả lệnh |
| **MAK** (khớp và hủy) | HNX | Khớp liên tục | Khớp được bao nhiêu thì khớp | Phần còn lại hủy ngay |
| **PLO** (sau giờ) | HNX | 14:45–15:00 | Mua/bán tại **giá đóng cửa**, chỉ nhập trong phiên sau giờ | Hết phiên tự hủy; không sửa/hủy |

- Lệnh thị trường (MTL, MOK, MAK) bị hủy ngay nếu lúc nhập không có lệnh đối ứng.
- PLO chỉ nhập được khi trong ngày đã có giá đóng cửa.
- Trong ứng dụng, mỗi loại lệnh có giải thích ngắn theo hai cột "Cách hoạt động" và "Phần chưa khớp" ở bảng trên;
  danh sách loại lệnh trên phiếu lệnh tự đổi theo sàn và phiên.

## 4. Nguyên tắc khớp lệnh của sàn (KRX)

**Ưu tiên:** (1) giá — lệnh mua giá cao hơn, lệnh bán giá thấp hơn được khớp trước; (2) thời gian — cùng giá thì
lệnh nhập trước khớp trước.

**Khớp liên tục:** lệnh mới được so ngay với sổ lệnh; **giá khớp là giá của lệnh đối ứng đang nằm trên sổ**. Lệnh
lớn ăn lần lượt qua các mức giá đối ứng.

**Khớp định kỳ (ATO, ATC):** giá khớp là mức giá có khối lượng khớp lớn nhất; nếu nhiều mức bằng nhau thì xét
thêm các tiêu chí phụ (mức giá trùng hoặc gần nhất với giá khớp gần nhất...). Từ khi có KRX, lệnh ATO/ATC không còn
được ưu tiên tuyệt đối: chúng ngang hàng lệnh LO mua giá trần / LO bán giá sàn và khi đó xét thời gian nhập. Bảng giá
trong đợt định kỳ chỉ hiện giá và khối lượng **dự kiến** khớp.

## 5. Sửa, hủy lệnh

| Phiên | Sửa | Hủy |
|---|---|---|
| Khớp liên tục (cả 3 sàn) | Được, với lệnh LO chưa khớp hết; mỗi lần chỉ sửa giá **hoặc** khối lượng | Được |
| Định kỳ mở cửa / đóng cửa | Không (kể cả lệnh từ phiên trước chuyển sang) | Không |
| Sau giờ (PLO, HNX) | Không | Không |

Sửa **giảm** khối lượng giữ nguyên thứ tự ưu tiên; sửa **tăng** khối lượng hoặc **sửa giá** thì xếp lại từ lúc sửa.

## 6. Bước giá, lô, khối lượng

| Sàn | Giá | Bước giá |
|---|---|---|
| HOSE | < 10.000 đ | 10 đ |
| HOSE | 10.000 – 49.950 đ | 50 đ |
| HOSE | ≥ 50.000 đ | 100 đ |
| HOSE | ETF, chứng quyền | 10 đ |
| HNX, UPCoM | mọi mức giá | 100 đ |

| | HOSE | HNX | UPCoM |
|---|---|---|---|
| Lô chẵn | bội số 100 | bội số 100 | bội số 100 |
| Khối lượng tối đa mỗi lệnh | 500.000 | 500.000 (giả định, Mục 12) | 500.000 (giả định, Mục 12) |
| Lô lẻ (1–99, chỉ LO) | có | có | có |

Lệnh có giá sai bước giá, ngoài trần/sàn, sai lô hoặc vượt khối lượng tối đa bị từ chối kèm lý do.

## 7. Giá tham chiếu, trần, sàn

| Biên độ | HOSE | HNX | UPCoM |
|---|---|---|---|
| Ngày thường | ±7% | ±10% | ±15% |
| Ngày đầu niêm yết, mở lại sau ngừng từ 25 phiên, ngày không hưởng quyền cổ tức bằng cổ phiếu/thưởng | ±20% | ±30% | ±40% |

- Giá tham chiếu HOSE, HNX: giá đóng cửa phiên trước. UPCoM: bình quân gia quyền giá khớp liên tục lô chẵn phiên
  trước. Ngày không hưởng quyền: giá tham chiếu được điều chỉnh.
- Trần = tham chiếu × (1 + biên độ); sàn = tham chiếu × (1 − biên độ), làm tròn theo bước giá.
- **Sản phẩm dùng thẳng giá tham chiếu, trần, sàn do sàn công bố** (lấy qua SSI), không tự tính, nên không phụ
  thuộc cách làm tròn.

## 8. Ngày giao dịch và thanh toán T+2

- Cổ phiếu thanh toán tiền và chứng khoán **trước 13:00 ngày T+2** (T là ngày khớp, đếm theo ngày làm việc
  thanh toán, không tính ngày T).
- Lịch nghỉ giao dịch 2026 theo thông báo của HOSE, HNX: 01–02/01; 16–20/02; 27/04; 30/04–01/05; 31/08–02/09.
  Thứ Bảy làm bù vẫn không giao dịch. VSDC bổ sung **nghỉ thanh toán ngày 24/11/2026**: ngày này không tính khi đếm
  T+2 (ví dụ T = 20/11 → T+2 = 25/11; T = 23/11 → T+2 = 26/11).
- **Sản phẩm áp dụng:** cổ phiếu mua ngày T về tài khoản và bán được từ **13:00 ngày T+2**; tiền bán ngày T về
  tài khoản lúc 13:00 ngày T+2. Không có ứng trước tiền bán. Lịch chỉ có năm 2026; ngày T+2 rơi sang năm chưa có
  lịch thì sản phẩm báo thiếu lịch thay vì tự đoán.

## 9. Phí và thuế

| Khoản | Quy định / căn cứ | Sản phẩm áp dụng |
|---|---|---|
| Phí giao dịch | VPBankS công bố mức mặc định 0,15% giá trị mỗi lần mua/bán (có ưu đãi theo điều kiện) | **0,15%** mỗi lần mua/bán, chỉnh được trong ứng dụng |
| Thuế bán | **0,1% giá trị bán** từng lần (Điều 54 Nghị định 253/2026/NĐ-CP), tính trên giá trị bán, không tính trên lãi | 0,1% giá khớp × khối lượng bán |
| Phí lưu ký, phí chuyển khoản | Có trong biểu phí dịch vụ | Chưa tính |

- Phí, thuế tính trên giá trị khớp lũy kế của từng lệnh và làm tròn tới đồng (làm tròn nửa lên); mỗi lần khớp ghi
  phần tăng thêm. Lệnh chưa khớp không sinh phí, thuế.
- Lệnh mua LO giữ tiền theo giá đặt; lệnh thị trường giữ theo giá trần; đều giữ thêm phần phí dự kiến.
- Giá vốn bình quân tính trên toàn bộ cổ phiếu đang sở hữu (gồm cổ phiếu chờ về) và đã gồm phí mua; bán phân bổ
  theo bình quân. Lãi/lỗ tạm tính đã trừ phí và thuế bán dự kiến.

## 10. Ký quỹ (margin) — mô hình học tập theo chính sách VPBankS

Mô hình dựa trên chính sách eMargin, hướng dẫn giao dịch ký quỹ, biểu lãi suất và danh mục chứng khoán ký quỹ áp
dụng từ 21/10/2026 do VPBankS công bố. **Đây là mô hình học tập, không phải sản phẩm chính thức của VPBankS.**

- **Gói vay:** một gói Tiêu chuẩn, lãi **13,5%/năm**, kỳ vay 90 ngày kể từ ngày giải ngân (đến hạn vào ngày nghỉ
  thì sang ngày làm việc kế tiếp), cơ sở 365 ngày/năm. Quá hạn: lãi bằng 150% lãi trong hạn.
- **Danh mục được vay:** theo bảng của VPBankS (519 mã, cột tỷ lệ tiêu chuẩn); mã không có trong danh mục hoặc tỷ
  lệ 0% thì không được vay; danh mục không có mã UPCoM. Bảng lưu tại
  `src/finance/data/danh_muc_ky_quy_vpbanks_2026-10-21.csv`.
- **Tỷ lệ ký quỹ:** `Rtt = tài sản bảo đảm quy đổi / dư nợ quy đổi × 100%`.
  - Tài sản bảo đảm quy đổi = Σ (số lượng × giá tính tài sản × tỷ lệ tính tài sản bảo đảm).
  - Giá tính tài sản: trong phiên (09:00–15:00) là giá tham chiếu; ngoài phiên là giá đóng cửa gần nhất.
  - Dư nợ quy đổi = gốc + lãi − tiền − tiền bán chờ về. Dư nợ quy đổi ≤ 0 thì không có rủi ro, không tính tỷ lệ.
- **Ngưỡng:** ban đầu 100%; cảnh báo 85%; duy trì (call) 80%; xử lý tài sản 75%; mức phải khôi phục 85%.
- **Xử lý khi vi phạm:** dưới 80% thì có tối đa 3 ngày làm việc để bổ sung; hết hạn mà Rtt vẫn dưới 85% thì bán
  giải chấp từ ngày làm việc kế tiếp. Rtt ≤ 75% thì xử lý từ ngày làm việc liền sau, không chờ hết hạn. Bán giải
  chấp đủ lượng (làm tròn lô 100) để dự kiến đưa Rtt về 85% sau phí, thuế.
- **Thu nợ tự động:** khi tài khoản có tiền thì trả lãi trước, rồi gốc của khoản vay cũ trước.
- **Cách vay trong sản phẩm:** người dùng tích **"Dùng tiền vay"** khi đặt lệnh mua (tài khoản chưa bật ký quỹ thì
  ứng dụng tự bật). Tiền mặt được dùng trước; phần thiếu mới vay, tối đa theo tỷ lệ cho vay của mã, và phí phải trả
  bằng tiền của người dùng. Chỉ phát sinh nợ khi lệnh thật sự khớp.
- **Lãi vay:** tính theo số ngày lịch (cả cuối tuần), mỗi ngày làm tròn tới 0,01 đồng rồi cộng dồn.

## 11. Cách bộ máy giả lập khớp lệnh

**Nguyên tắc chung**
- Lệnh giả lập **không gửi tới sàn và không làm thay đổi thị trường**; nó chỉ được so với dữ liệu thị trường thật
  do SSI công bố (3 mức giá mua/bán tốt nhất, các lần khớp, giá mở/đóng cửa).
- Trước khi nhận lệnh, sản phẩm kiểm tra: đúng phiên, đúng loại lệnh của sàn, đúng bước giá, trong trần/sàn, đúng
  lô, đủ tiền hoặc đủ cổ phiếu khả dụng (đã về theo T+2). Lệnh bị từ chối luôn kèm lý do và gợi ý.
- Chỉ nhận lệnh **lô chẵn**, vì luồng dữ liệu chỉ có sổ lệnh lô chẵn.
- Không dùng sổ lệnh cũ hơn 5 giây để khớp lệnh (khi mất kết nối, lệnh chờ tới khi có dữ liệu mới).

**Khớp liên tục**
- Lệnh khớp lần lượt qua các mức giá đối ứng đang công bố, khối lượng khớp không vượt khối lượng đang chào;
  sản phẩm tính giá khớp trung bình.
- Phần vượt quá các mức công bố xử lý theo loại lệnh: LO nằm chờ trên sổ; MTL chuyển thành LO như Mục 3; MOK hủy cả
  lệnh; MAK hủy phần dư.
- Lệnh LO nằm chờ được khớp, tại giá đặt, khi sổ lệnh đối ứng xuất hiện mức giá bằng hoặc tốt hơn giá đặt.
  Vì không thấy hàng chờ thật, sản phẩm làm thận trọng: tại một mức giá vẫn còn trên sổ, chỉ dùng phần khối lượng
  chào **tăng thêm**; bản tin lặp lại không cho khớp lại phần đã dùng; mức giá biến mất rồi xuất hiện lại được coi
  là chào mới.

**Khớp định kỳ (ATO, ATC, PLO)**
- Sản phẩm **dùng giá khớp thật của sàn**, không tự chạy thuật toán chọn giá trên 3 mức công khai (vì không thấy
  toàn bộ sổ lệnh trong đợt).
- Khi sàn công bố kết quả đợt (giá P, khối lượng V): ATO/ATC khớp tại P; LO mua ≥ P hoặc LO bán ≤ P khớp tại P; PLO
  khớp tại giá đóng cửa. Khối lượng khớp giả lập mỗi bên không vượt V (làm tròn xuống lô 100). Ưu tiên giá rồi thời
  gian; ATO/ATC được coi ngang LO mua trần / bán sàn.
- SSI không gửi bản tin "kết quả đợt" riêng. Sản phẩm nhận ra kết quả đợt khi có từ 3 mã trở lên cùng khớp tại một
  giờ sàn chung trong 2 giây đầu sau mốc kết thúc đợt (đã đối chiếu với đợt ATO thật trên HOSE).
- Sau đợt: phần dư ATO/ATC hết hiệu lực; LO đi tiếp sang phiên liên tục. Quá 60 giây sau mốc mà chưa có kết quả
  thì coi như mã đó không khớp ở đợt. Tin kết quả có thể tới chậm vài giây nên lệnh chưa bị dọn ngay ở mốc kết thúc
  mà sau 2 phút.

**Nghỉ trưa (11:30–13:00)** — quy ước của sản phẩm, không phải quy định sàn: nhận lệnh LO (giữ tiền/cổ phiếu ngay,
không khớp trong giờ nghỉ), không nhận lệnh thị trường; sửa, hủy LO được. Từ 13:00 lệnh vào khớp liên tục.

**Nhiều tài khoản ảo:** mỗi tài khoản khớp độc lập với dữ liệu thật như một tài khoản đơn; các tài khoản không tranh
khối lượng của nhau và không khớp lệnh với nhau. Mọi tài khoản luôn chạy (lệnh chờ, T+2, lãi vay) dù không được chọn
trên giao diện.

**Bằng chứng khớp:** mỗi lần lệnh giả lập khớp, sản phẩm lưu sổ lệnh thật lúc đó (giờ gốc của sàn, các mức giá và
khối lượng) hoặc kết quả thật của đợt định kỳ, để kiểm lại được từng lần khớp (`scripts/doi_chieu_khop.py`).

## 12. Giả định của sản phẩm

Các điểm dưới đây chưa đối chiếu được với văn bản Quy chế gốc của Sở hoặc tài liệu không công bố; sản phẩm chọn
cách làm nêu ở cột phải.

| Điểm | Sản phẩm giả định / làm |
|---|---|
| UPCoM có đợt khớp định kỳ cuối phiên hay không | Không có; UPCoM chỉ khớp liên tục (theo FPTS và SSI) |
| HOSE có phiên sau giờ (PLO) hay không | Không có; chỉ HNX có PLO (theo SSI) |
| Tiêu chí phụ khi chọn giá khớp định kỳ | Không cần: sản phẩm lấy giá khớp thật của sàn (Mục 11) |
| Khối lượng tối đa mỗi lệnh ở HNX, UPCoM | Dùng 500.000 cổ phiếu như HOSE (nguồn không ghi) |
| Cách làm tròn trần/sàn theo bước giá | Không cần: dùng trần/sàn do sàn công bố |
| Mốc bán được cổ phiếu mua ngày T | Từ 13:00 ngày T+2, suy từ mốc thanh toán trước 13:00 |
| Phiên PLO của HNX | SSI không gửi cờ phiên PLO mà chuyển thẳng sang trạng thái đóng cửa lúc 14:45; sản phẩm hiểu 14:45–15:00 của HNX là phiên PLO |
| Kết quả đợt ATC, PLO | Nhận ra theo cùng quy luật đã kiểm chứng với ATO |
| Tỷ lệ tính tài sản bảo đảm và giá chặn của từng mã (VPBankS không công bố) | Tỷ lệ tính tài sản bảo đảm bằng tỷ lệ cho vay; không áp giá chặn |
| Cách bán giải chấp | Lệnh LO giá sàn trong phiên liên tục, khớp theo sổ lệnh công khai |
| Tiểu khoản thường / ký quỹ | Không tách: một tài khoản; mọi khoản tiền vào đều tự trả nợ ký quỹ trước |

## 13. Nguồn

Truy cập tháng 11/2026.

**Quy định giao dịch, KRX**
- FPTS, *Cẩm nang hệ thống KRX* (2025): https://file.fpts.com.vn/FileStore2/File/2025/04/29/Cam_nang_he_thong_KRX_e5e2ce05.pdf
- FPTS, Quy định giao dịch của HOSE: https://fpts.com.vn/ho-tro-khach-hang/giao-dich-chung-khoan/huong-dan-giao-dich-co-phieu/quy-dinh-giao-dich/quy-dinh-giao-dich-cua-hose/
- FPTS, Quy định giao dịch của HNX và UPCoM: https://fpts.com.vn/ho-tro-khach-hang/giao-dich-chung-khoan/huong-dan-giao-dich-co-phieu/quy-dinh-giao-dich/quy-dinh-giao-dich-cua-hnx/giao-dich-chung-khoan-co-so/
- FPTS, Thanh toán giao dịch chứng khoán: https://fpts.com.vn/ho-tro-khach-hang/giao-dich-chung-khoan/thanh-toan-giao-dich-chung-khoan/
- SSI, Quy định giao dịch tại HSX / HNX / UPCoM: https://www.ssi.com.vn/khach-hang-ca-nhan/quy-dinh-giao-dich-tai-hsx ,
  https://www.ssi.com.vn/khach-hang-ca-nhan/quy-dinh-giao-dich-tai-hnx , https://www.ssi.com.vn/khach-hang-ca-nhan/quy-dinh-giao-dich-tai-upcom
- VTV, Cổ phiếu niêm yết HNX chuyển sang HOSE từ cuối tháng 12: https://vtv.vn/co-phieu-niem-yet-hnx-se-chuyen-sang-hose-tu-cuoi-thang-12-10026100106155621.htm

**Lịch giao dịch và thanh toán**
- HNX, Lịch nghỉ giao dịch năm 2026: https://www.gov.hnx.vn/vi-vn/chi-tiet-lich-nghi-gd-60021971.html?_page=1
- HOSE, Thông báo lịch nghỉ giao dịch năm 2026: https://www.hsx.vn/vi/tin-tuc/hose-thong-bao-lich-nghi-giao-dich-nam-2026/2437411
- HNX, Điều chỉnh lịch nghỉ Tết Dương lịch: https://www.hnx.vn/vi-vn/chi-tiet-lich-nghi-gd-60022084.html?_page=1
- VSDC, Điều chỉnh lịch nghỉ 01–02/01: https://vsdc.vn/vi/ad1/190545
- VSDC, Bổ sung ngày nghỉ thanh toán 24/11/2026: https://vsdc.vn/vi/ad/198399
- VSDC, Lịch nghỉ Quốc khánh và ví dụ T+2: https://vsdc.vn/vi/ad/198931

**Phí, thuế**
- VPBankS, Chính sách phí linh hoạt: https://www.vpbanks.com.vn/post/the-le-chinh-sach-phi-linh-hoat
- VPBankS, Biểu phí dịch vụ chứng khoán cơ sở: https://www.vpbanks.com.vn/ho-tro/bieu-phi-dich-vu-chung-khoan-co-so
- Cổng thông tin Chính phủ, Thuế thu nhập cá nhân đối với chuyển nhượng chứng khoán (Nghị định 253/2026/NĐ-CP):
  https://xaydungchinhsach.chinhphu.vn/thue-thu-nhap-ca-nhan-doi-voi-thu-nhap-tu-chuyen-nhuong-chung-khoan-119260703164200344.htm

**Ký quỹ (VPBankS)**
- Trang eMargin: https://www.vpbanks.com.vn/san-pham/emargin
- Chính sách giao dịch ký quỹ (hiệu lực 13/02/2025): https://s3.vpbanks.com.vn/vpbanks/san-pham/emargin/attachment/chinh_sach.pdf
- Hướng dẫn giao dịch ký quỹ: https://s3.vpbanks.com.vn/vpbanks/san-pham/emargin/attachment/huong_dan_giao_dich.pdf
- Biểu lãi suất cho vay ký quỹ: https://www.vpbanks.com.vn/ho-tro/bieu-lai-suat-cho-vay-ky-quy
- Danh mục chứng khoán giao dịch ký quỹ áp dụng từ 21/10/2026: https://www.vpbanks.com.vn/post/danh-muc-ky-quy
- Hướng dẫn chuyển tiền giữa các tiểu khoản: https://hdsd.vpbanks.com.vn/giao-dich-tien/chuyen-tien-giua-cac-tieu-khoan
