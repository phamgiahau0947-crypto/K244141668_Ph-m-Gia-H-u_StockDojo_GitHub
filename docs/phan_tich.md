# Phương pháp phân tích

> Mã nguồn: `src/analytics/` (`performance.py`, `risk.py`, `costs.py`, `behavior.py`). Kiểm thử có ví dụ tính tay: `tests/test_analytics.py`.
> Lớp này chỉ tính trên dữ liệu đưa vào (sổ khớp lệnh, vốn nạp, giá đóng cửa, VN-Index), không gọi mạng.
> Mọi kết quả là **công cụ phân tích học thuật, không phải khuyến nghị đầu tư**, và tính trên tài khoản **giả lập**.

## 1. Hiệu quả

| Chỉ số | Công thức | Vì sao dùng |
|---|---|---|
| Tài sản ròng ngày d | tiền_d + Σ số CP_d × giá đóng cửa_d. tiền_d = vốn đã nạp − Σ mua (giá×KL + phí) + Σ bán (giá×KL − phí − thuế) | Dựng lại từ sổ khớp lệnh nên không phụ thuộc dịch vụ có chạy liên tục. Ghi nhận theo ngày khớp (tiền bán chờ T+2 vẫn là tài sản). Vay margin không đổi NAV (tiền vay = nợ). Thiếu giá đóng cửa thì lấy giá gần nhất trước đó (đánh dấu "ước tính"). Lãi vay chỉ có tổng nên trừ ở ngày cuối |
| Lợi nhuận đơn giản | (NAV − tổng vốn đã nạp) / tổng vốn đã nạp | Dễ hiểu; tiền bổ sung không bị tính là lãi |
| Lợi nhuận theo thời gian (TWR) | r_d = NAV_d / (NAV_{d−1} + vốn nạp_d) − 1; TWR = Π(1 + r_d) − 1 | Chuẩn GIPS của CFA Institute: loại ảnh hưởng của thời điểm nạp tiền, nên so được với chỉ số. Coi tiền nạp vào đầu ngày |
| VN-Index cùng kỳ | Đóng cửa ngày cuối / đóng cửa phiên liền trước ngày bắt đầu − 1 | Mốc chỉ số lúc bắt đầu tập |
| Chênh lệch | TWR − lợi nhuận VN-Index | Đề tài gợi ý so với VN-Index |
| Mức sụt giảm lớn nhất | max (đỉnh trước đó − giá trị) / đỉnh trước đó, trên chuỗi TWR lũy kế | Đo rủi ro thực tế đã trải qua; dùng TWR để tiền nạp không che mất lần sụt |
| Tỷ lệ lệnh lãi | Số lệnh bán có lãi ròng / số lệnh bán | Gộp các lần khớp của cùng lệnh. Lãi ròng theo giá vốn bình quân gồm phí mua, trừ phí và thuế bán |

## 2. Rủi ro

| Chỉ số | Công thức | Ngưỡng và nguồn |
|---|---|---|
| Tỷ trọng mã | giá trị mã / tổng tài sản (cổ phiếu + tiền, không trừ nợ) | **> 10% một mã**, và **tổng các mã > 5% vượt 40%**: luật 5/10/40 của Chỉ thị UCITS 2009/65/EC, Điều 52 khoản 1–2 ([văn bản](https://legislation.gov.uk/eudr/2009/65/article/52/adopted)). Đây là giới hạn đa dạng hóa cho quỹ đại chúng ở EU, dùng làm **mốc tham khảo**, không phải quy định với cá nhân |
| HHI, số mã hiệu dụng | HHI = Σ w² trên phần cổ phiếu; số mã hiệu dụng = 1/HHI | Chỉ báo cáo. Danh mục chia đều n mã thì bằng n |
| Tỷ trọng tiền | tiền / tổng tài sản | Chỉ báo cáo, không đặt ngưỡng |
| Đòn bẩy, tỷ lệ nợ | giá trị CP / tài sản ròng; dư nợ / tổng tài sản | Chỉ báo cáo |
| Khoảng cách tới call | 1 − 80 / Rtt (tới xử lý: 1 − 75 / Rtt) | Ngưỡng duy trì 80%, xử lý 75% theo chính sách eMargin VPBankS (xem `docs/quy_tac_giao_dich.md`, Mục 10). Giả định mọi mã giảm cùng tỷ lệ, dư nợ không đổi |

Chưa dùng hạn mức 20%/tổ chức phát hành của Thông tư 98/2020/TT-BTC (quỹ đại chúng Việt Nam): chưa đối chiếu được nguyên văn điều khoản.

## 3. Chi phí ẩn

| Khoản | Cách tính |
|---|---|
| Phí, thuế | Cộng từ sổ khớp lệnh (đã trả thật): phí 0,15% mỗi lần mua/bán, thuế 0,1% giá trị bán |
| Lãi vay | Tổng lãi margin của tài khoản |
| Trượt giá | Chỉ phần khớp **ngay lúc đặt**: mua (giá khớp − giá bán tốt nhất lúc đặt) × KL; bán (giá mua tốt nhất lúc đặt − giá khớp) × KL. Dương là thiệt. Lệnh LO nằm chờ rồi mới khớp không tính (đó là chờ giá). Lệnh không có giá lúc đặt (phiên định kỳ, nghỉ trưa) đếm là "không đo được" |
| Lợi nhuận trước chi phí | (NAV − vốn đã nạp) + phí + thuế + lãi vay + trượt giá |
| Tỷ lệ chi phí | tổng chi phí / lợi nhuận trước chi phí (chỉ khi > 0); chi phí / tổng giá trị giao dịch |

## 4. Hành vi

| Nhận xét | Cách đo | Ngưỡng và nguồn |
|---|---|---|
| Giao dịch quá dày | Vòng quay tháng = (giá trị mua + bán) / 2 / NAV bình quân × 21 / số ngày quan sát | **> 8,8%/tháng**: Barber & Odean (2000), *Trading Is Hazardous to Your Wealth*, Journal of Finance 55(2) — hộ giao dịch dày (vòng quay > 8,8%/tháng) có lợi nhuận ròng 11,4%/năm so với thị trường 17,9%/năm ([trang tác giả](https://faculty.haas.berkeley.edu/odean/papers/returns/returns.html)). Khác bài gốc: dùng NAV bình quân thay giá trị đầu tháng. Dưới 21 ngày dữ liệu ghi "tạm tính" |
| Chốt lãi sớm, gồng lỗ | Mỗi ngày có bán: RG/RL = mã bán có lãi/lỗ so với giá vốn; PG/PL = mã đang giữ không bán, đóng cửa cao/thấp hơn giá vốn. PGR = RG/(RG+PG), PLR = RL/(RL+PL) | Odean (1998), *Are Investors Reluctant to Realize Their Losses?*, Journal of Finance 53(5): PGR 0,148 > PLR 0,098. Kết luận bằng **kiểm định hai tỷ lệ, \|z\| > 1,96 (mức ý nghĩa 5%)**; chỉ kết luận khi mọi ô kỳ vọng ≥ 5, không thì "chưa đủ dữ liệu". Khác bài gốc: dùng giá đóng cửa thay giá cao/thấp trong ngày; giá vốn gồm phí mua |
| Giữ lệnh lỗ lâu hơn lệnh lãi | Số ngày giữ bình quân của lần bán lãi so với lần bán lỗ | Chỉ tham khảo, không kết luận |

## 5. Hiệu quả đầu tư theo kỳ, tháng, giao dịch

Mã: `src/analytics/investment.py`. Kiểm thử tính tay: `tests/test_investment.py`.

| Chỉ số | Công thức | Ghi chú / nguồn |
|---|---|---|
| Lợi nhuận một khoảng (kỳ, tháng, năm) | TWR trong khoảng = Π(1 + r_d) − 1 trên các ngày trong khoảng; lãi/lỗ (đồng) = Σ(NAV_d − NAV_{d−1} − vốn nạp_d) | r_d như Mục 1. Kỳ 1 tuần = 7 ngày lịch; 1/3/6 tháng, 1/3 năm theo tháng dương lịch. Kỳ bắt đầu trước ngày có tài khoản → "chưa đủ dữ liệu". % và số tiền có thể ngược dấu khi tiền nạp thêm lớn (TWR không bị tiền nạp làm méo) |
| VN-Index một khoảng | đóng cửa phiên cuối ≤ cuối khoảng / đóng cửa phiên cuối ≤ ngày trước khoảng − 1 | Tháng/năm bắt đầu tập: mốc là phiên liền trước ngày bắt đầu (như Mục 1) |
| So sánh | % tháng có lãi; tháng cao nhất/thấp nhất; trung bình tháng; trung bình năm dương lịch | Tháng/năm chưa trọn vẫn tính, trang ghi rõ |
| Beta | cov(r_bạn, r_VNI) / var(r_VNI) trên lợi nhuận ngày khớp cặp (phương sai mẫu, n − 1) | Sharpe (1964), *Capital Asset Prices*, Journal of Finance 19(3) (CAPM). Cần ≥ 20 cặp ngày |
| Điểm rủi ro 1–10 | 1 + 9 × (0,4·C + 0,4·L + 0,2·K) | C = trung bình của min(1, max(0, (w_max − 10%)/90%)) và min(1, max(0, (Σ w>5% − 40%)/60%)) — luật 5/10/40 UCITS; L = min(1, dư nợ / NAV), 1 khi vay theo tỷ lệ cho vay cao nhất 50% của danh mục VPBankS, = 1 khi bị call (Rtt < 80%); K = 1 − tỷ trọng tiền. **Trọng số và thang do app tự đặt**. Tháng hiện tại dùng `state` (giá tab Tài sản, Rtt thật); tháng trước dựng lại từ sổ khớp + giá đóng cửa ngày định giá cuối tháng (dư nợ = phần tiền âm) |
| Lệnh bán đã đóng | Gộp các lần khớp cùng lệnh bán; giá vốn TB = giá vốn phân bổ / KL (gồm phí mua); lãi = tiền bán ròng − giá vốn; % = lãi / giá vốn; ngày giữ bình quân theo KL | Dùng `src/finance/pnl.py` (giá vốn bình quân) |
| Thống kê giao dịch | số lệnh, tỷ lệ lệnh lãi, ngày giữ TB, % lãi TB của lệnh lãi, % lỗ TB của lệnh lỗ, tổng lãi đã chốt | Lọc theo ngày bán |
| Lãi/lỗ theo mã | KL, giá vốn TB, giá trị TT, lãi tạm tính (trừ phí, thuế bán dự kiến), lãi đã thực hiện, KL/GT mua, bán | Không có cột cổ tức (chưa có sự kiện quyền) |

Phân ngành: ICB do SSI trả trong `securitiesByBoard` (`icbName`), lưu `data/thi_truong/nganh.json`
(`src/ssi_api/industry.py`); mã không có ngành ghi "Chưa rõ ngành", 24 giờ sau mới hỏi lại. Kiểm 19/11/2026:
HPG → Thép và sản phẩm thép, SSI → Môi giới chứng khoán, VCB/SHB → Ngân hàng, FPT → Phần mềm.

## 6. Tab Hiệu quả đầu tư
- Giao diện: `src/app/views/hieu_qua.py`; gom dữ liệu: `src/app/analysis.py`. Kiểm thử: `tests/test_phan_tich_app.py`.
- Chi phí ẩn (Mục 3) hiện ở ô "Chi phí đã trả" trong phần Lãi/lỗ tổng hợp; giao dịch quá dày và chốt lãi sớm
  (Mục 4) là hai ô trong phần Thống kê giao dịch, có ⓘ ghi nguồn.
- Biểu đồ: không dùng hai trục y; đường lợi nhuận và cột tài sản ròng / giá trị mua bán xếp chồng cùng trục thời gian.
- Tài khoản: Trực tiếp hoặc Phát lại (ô chọn đầu trang). Phát lại: thời điểm tính = đồng hồ tài khoản (giờ đang phát);
  giờ đó trước 15:00 thì bỏ giá đóng cửa và VN-Index của chính ngày đó (`analyze(..., replay=True)`), ngày sau thì vốn
  đã không lấy. Định giá ngày đó bằng giá đang phát (`state.positions[].mark`) nếu phòng đang chạy, không thì giá
  đóng cửa phiên trước (đánh dấu ước tính).
- Ngày bắt đầu = ngày sớm nhất có lệnh, lần khớp hoặc lần nạp vốn. Thứ Bảy, Chủ nhật tính tới 15:00 phiên gần nhất.
- Giá đóng cửa: `data/thi_truong/gia_ngay.csv` (SSI REST `securitiesSummary`, `daily.ensure_range` chỉ hỏi mã thiếu khoảng ngày, lùi thêm 10 ngày để có mốc VN-Index); REST thiếu ngày/mã nào thì lấy giá khớp cuối trong ảnh chụp cuối phiên `cuoi_phien/<ngày>.json`.
- Hôm nay định giá theo giá đang hiện ở tab Tài sản (`state.positions[].mark`), nên tài sản ròng ngày cuối khớp tab Tài sản. Rủi ro tính từ cùng `state` (tiền gồm tiền bán chờ về, dư nợ và Rtt margin).
- Kiểm chứng 18/11 trên bản sao 2 tài khoản thật: tài sản ròng ngày cuối trùng tab Tài sản tới từng đồng (207.444.205 đ và 906.779.970 đ).

## 7. Giới hạn
- Tài khoản giả lập, thời gian tập ngắn (vài tuần): các chỉ số theo thời gian và kiểm định hành vi thường thiếu dữ liệu; app ghi rõ "tạm tính" / "chưa đủ dữ liệu" thay vì kết luận.
- Giá đóng cửa và VN-Index lấy ở lớp ứng dụng (SSI REST, ảnh chụp cuối phiên); lớp phân tích không tự lấy.
- Ngưỡng UCITS và Barber & Odean là chuẩn nước ngoài, dùng làm mốc tham khảo cho người mới.
