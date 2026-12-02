"""Nội dung hướng dẫn sử dụng — viết MỘT chỗ.

Tab Giới thiệu (views/gioi_thieu.py) và nút "❓ Cách dùng" trên từng tab (components/layout.py) cùng
đọc từ đây, nên sửa hướng dẫn chỉ cần sửa file này. Chỉ có chữ, không có logic.
Số liệu quy định (phí, thuế, T+, ngưỡng margin) phải khớp docs/quy_tac_giao_dich.md.
"""
from __future__ import annotations

from dataclasses import dataclass

INTRO = (
    "StockDojo cho bạn **tập mua bán cổ phiếu Việt Nam bằng tiền ảo trên giá thật**. Giá lấy trực tiếp "
    "từ SSI theo thời gian thực cho cả 3 sàn HOSE, HNX, UPCoM. Lệnh bạn đặt **không gửi ra sàn**: bộ "
    "giả lập so lệnh với sổ lệnh thật đang hiện để quyết định khớp hay không, theo đúng quy định "
    "từng sàn, rồi tính phí, thuế, T+2 và lãi/lỗ như ngoài đời."
)

QUICK_START = [
    ("Bật kết nối", "Vào tab **Bảng điện**, bấm **▶ Bật kết nối SSI**. Trong giờ giao dịch (9:00–15:00, "
                    "thứ Hai–Sáu) giá sẽ chạy; ngoài giờ bảng hiện số cuối phiên gần nhất đã ghi."),
    ("Nhập vốn ảo", "Lần đầu, bảng điện hoặc tab **Tài sản** sẽ mời bạn nhập số vốn giả lập (ví dụ "
                    "100 triệu). Đây là tiền ảo, nạp thêm bất cứ lúc nào ở tab **Tài khoản**."),
    ("Đặt lệnh", "Bấm vào một **giá** trên bảng: giá ở **Bên bán** → điền lệnh **MUA**, giá ở "
                 "**Bên mua** → điền lệnh **BÁN**. Kiểm tra phiếu lệnh rồi bấm **ĐẶT MUA / ĐẶT BÁN**."),
    ("Theo dõi", "Xem lệnh đã khớp, cổ phiếu đang chờ về, lãi/lỗ ở dải dưới bảng điện hoặc tab **Tài sản**."),
    ("Thử vay (tùy chọn)", "Muốn hiểu margin thì bật ở tab **Margin**, rồi tích **Dùng tiền vay** khi "
                           "đặt lệnh mua."),
]


@dataclass(frozen=True)
class PageGuide:
    key: str
    title: str
    path: str            # trang Streamlit để tạo đường dẫn
    icon: str
    summary: str         # một câu: trang này để làm gì
    steps: tuple[str, ...]
    terms: tuple[tuple[str, str], ...] = ()
    nav: str = ""        # tên ngắn trên thanh điều hướng; trống = dùng title

    @property
    def nav_title(self) -> str:
        return self.nav or self.title


PAGES: tuple[PageGuide, ...] = (
    PageGuide(
        "bang_dien", "Bảng điện", "views/bang_dien.py", "⚡",
        "Xem giá 3 sàn theo thời gian thực và đặt lệnh giả lập ngay bên cạnh.",
        (
            "Bấm **▶ Bật kết nối SSI** để nhận giá. Kết nối tự ngắt sau 15:05 hoặc khi 10 phút không ai xem.",
            "Lọc sàn bằng các nút **Tất cả / HOSE / HNX / UPCoM**, gõ mã vào ô tìm (gõ “VC” ra VCB, VCI…), "
            "sắp theo KL, giá trị, tăng/giảm mạnh nhất.",
            "**Bấm mã** để mở khung chi tiết bên phải: giá mở/cao/thấp, 3 mức mua bán, các lần khớp của mã đó.",
            "**Bấm một giá** để điền phiếu lệnh: giá bên bán → MUA, giá bên mua → BÁN. Chỉnh giá bằng −/+ "
            "(đúng bước giá), khối lượng theo bội số 100. **Tối đa** tính số cổ phiếu mua/bán được nhiều nhất.",
            "Chọn **loại lệnh**: danh sách tự đổi theo sàn và phiên đang chạy; mỗi loại có giải thích ngay dưới.",
            "Dải dưới cùng: **Lệnh trong ngày** (sửa, hủy lệnh chưa khớp), **Danh mục** (bán nhanh; cột Giá TT "
            "tô màu như bảng giá), **Tài khoản** (chọn tài khoản ảo, xem tiền, bật/tắt margin). Bổ sung vốn, tạo "
            "thêm tài khoản: tab **Tài khoản**.",
            "Muốn vay khi mua: tích **Dùng tiền vay** trên phiếu lệnh. Tài khoản chưa bật margin thì app tự bật "
            "khi bạn đặt lệnh, không phải sang tab Margin trước.",
            "**⚙ Dữ liệu** chọn sàn, loại chứng khoán (mặc định ẩn chứng quyền) và khối ngoại muốn kéo về.",
        ),
        (
            ("Màu giá", "tím = trần, xanh lam = sàn, vàng = tham chiếu, xanh lá = tăng, đỏ = giảm."),
            ("TC / Trần / Sàn", "giá tham chiếu và mức giá cao nhất / thấp nhất được đặt trong ngày."),
            ("G1–G3, KL1–KL3", "3 mức giá mua/bán tốt nhất đang chờ và khối lượng ở mỗi mức."),
            ("Trượt giá", "lệnh lớn ăn qua nhiều mức giá nên giá khớp trung bình kém hơn giá tốt nhất lúc đặt."),
            ("Nghỉ trưa 11:30–13:00", "vẫn đặt được lệnh LO; lệnh nằm chờ và vào khớp từ 13:00 "
                                      "(quy ước của app, không phải quy định sàn)."),
        ),
    ),
    PageGuide(  # tab Phát lại
        "phat_lai", "Phát lại", "views/phat_lai.py", "⏪",
        "Lỡ phiên hoặc ngoài giờ? Phát lại các phiên HOSE đã ghi và đặt lệnh giả lập như đang trực tiếp.",
        (
            "Bấm **▶ Mở phòng phát lại**. Phòng mở ở trạng thái **tạm dừng**; lần đầu nhập vốn ảo cho tài khoản "
            "phát lại (tách hẳn tài khoản trực tiếp).",
            "Bấm **▶ Phát**. Đồng hồ chạy theo giờ của phiên đã ghi; chọn tốc độ **1x–20x** (mặc định 15x, một phiên "
            "khoảng 17 phút). Nghỉ trưa và ngoài giờ được bỏ qua tự động.",
            "Muốn đặt lệnh thong thả thì bấm **⏸ Tạm dừng**, đặt lệnh trên bảng như bảng điện trực tiếp, rồi Phát tiếp.",
            "Hàng **Mốc trong phiên**: Đầu phiên 08:58 · ATO 09:00 · Khớp lệnh liên tục 09:15 · (nghỉ trưa 11:30–13:00, "
            "tự bỏ qua) · Phiên chiều 13:00 · ATC 14:30. Bấm mốc **phía trước** để chạy nhanh tới đó (còn lệnh chờ thì "
            "app hỏi lại; lệnh khớp như khi xem hết đoạn đó; tới mốc thì tạm dừng). Bấm mốc **đã qua** (✔) để lùi về: "
            "tài khoản trở lại đúng lúc phòng đi qua mốc, lệnh đặt sau mốc bị hoàn tác.",
            "Phòng chạy **lần lượt các phiên** theo ngày: cổ phiếu mua phiên trước về theo **T+2** ở phiên sau, lãi vay "
            "margin cộng theo ngày. **Sang phiên sau ⏭**: không còn lệnh chờ thì sang ngay; còn lệnh chờ thì app "
            "hỏi lại, đồng ý thì **chạy nhanh phần còn lại của phiên** để các lệnh đó khớp (hoặc không) đúng như khi "
            "xem hết phiên, báo kết quả từng lệnh rồi mới sang phiên sau (mất vài chục giây tới vài phút). Lỡ bấm "
            "qua nhanh thì chọn phiên rồi bấm **⏮ Về đầu phiên** để phát lại từ 08:58 phiên đó.",
            "Chỉ có dữ liệu sàn **HOSE** (bộ ghi chỉ lưu HOSE), nên không có lệnh PLO, MOK, MAK. Phát hết phiên mới "
            "nhất thì phòng chờ phiên mới.",
        ),
        (
            ("Không nhìn trước tương lai", "bảng và bộ khớp chỉ thấy tin tới đúng giờ đồng hồ phát lại; không tua tới."),
            ("Ngày bị bỏ qua", "ngày đã xóa dữ liệu thô hoặc phiên lỗi: lịch vẫn trôi, T+2 vẫn về, "
                               "lãi vay vẫn tính, chỉ không giao dịch được."),
            ("Sang phiên sau", "lệnh đang chờ không được khớp ở phần bỏ qua, hết hiệu lực cuối ngày như thật."),
            ("Về đầu phiên", "tài khoản phát lại trở về đúng như lúc mở phiên đó: lệnh đặt sau mốc này coi như chưa "
                             "có (lệnh chờ hủy, lệnh đã khớp hoàn tác, trả lại tiền và cổ phiếu), vì không được giữ kết "
                             "quả của phần đã xem trước. Chỉ quay về phiên còn dữ liệu thô."),
        ),
    ),
    PageGuide(
        "tai_san", "Tài sản & danh mục", "views/tai_san.py", "💼",
        "Xem tiền, cổ phiếu, lãi/lỗ, lệnh và những gì đang chờ về theo T+2.",
        (
            "Lần đầu: nhập **số vốn giả lập** để tạo tài khoản.",
            "Các thẻ trên cùng: tài sản ròng, lãi/lỗ, tiền khả dụng, giá trị cổ phiếu, khoản đang chờ về. Gạt "
            "**👁 Ẩn số tiền** để che số tiền khi cần.",
            "**Tổng quan tài sản**: vòng tròn tiền và cổ phiếu (giữa ghi tổng tài sản, % lãi/lỗ), vòng tròn cổ phiếu "
            "theo từng mã; rê chuột lên vòng tròn để xem tỷ trọng. Bảng tổng tài sản, nợ vay margin, tài sản ròng.",
            "Bảng **Chờ về** đếm ngược T+2 → T+1 → T+0: cổ phiếu mua và tiền bán về lúc 13:00 ngày T+2.",
            "Bảng **Danh mục**: giá vốn (đã gồm phí mua), giá TT (mã và giá tô màu như bảng giá: tím trần, xanh lam sàn, "
            "vàng tham chiếu, xanh lá tăng, đỏ giảm), lãi/lỗ, tỷ trọng, số ngày nắm giữ.",
            "Chọn tài khoản đang xem ở đầu trang. Bổ sung vốn, tạo/đổi tên/xóa tài khoản: tab **Tài khoản**.",
            "Bảng điện đang tắt thì trang chỉ đọc tài khoản đã lưu, chưa tính được lãi/lỗ theo giá đang chạy.",
        ),
        (
            ("T+2", "cổ phiếu mua hôm nay (T) về tài khoản 13:00 ngày làm việc thứ 2 sau đó; trước lúc đó chưa bán được."),
            ("Phí, thuế", "phí 0,15% mỗi lần mua/bán; thuế 0,1% giá trị bán (tính cả khi bán lỗ)."),
            ("Lãi tạm tính", "nếu bán ngay ở giá hiện tại, đã trừ phí và thuế bán dự kiến."),
            ("Lãi đã chốt", "lãi/lỗ của phần đã bán thật."),
            ("Lãi/lỗ tổng", "tài sản ròng trừ tổng vốn đã nạp, nên tiền bổ sung không bị tính là lãi."),
        ),
        nav="Tài sản",
    ),
    PageGuide(  # tab Tài khoản
        "tai_khoan", "Tài khoản", "views/tai_khoan.py", "👤",
        "Một chỗ để quản lý tài khoản ảo: chọn tài khoản, bổ sung vốn, tạo thêm, đổi tên, xóa.",
        (
            "Chọn **Trực tiếp / Phát lại** ở đầu trang: mặc định theo tab bạn vừa giao dịch (vào tab Phát lại "
            "thì là tài khoản phát lại). Rồi chọn tài khoản đang dùng.",
            "**Bổ sung vốn** nạp thêm tiền ảo, giữ nguyên lệnh và danh mục. Đang vay margin thì tiền nạp "
            "**tự trả nợ vay trước** (lãi rồi gốc, như VPBankS thu nợ khi tài khoản có tiền): dư nợ giảm, "
            "cổ phiếu vẫn giữ; thông báo ghi rõ đã trả bao nhiêu.",
            "**Tạo tài khoản mới**: đặt tên và vốn; tài khoản mới được chọn ngay, tài khoản cũ giữ nguyên.",
            "**Đổi tên**, **Xóa** tài khoản đang chọn. Xóa thì file chuyển vào thùng rác (khôi phục tay được); "
            "phải còn ít nhất một tài khoản.",
            "Tài khoản phát lại: bổ sung vốn cần mở phòng ở tab Phát lại (tiền ghi theo giờ của phiên đang phát).",
        ),
        (
            ("Tài khoản ảo", "mỗi tài khoản có tiền, cổ phiếu, lệnh riêng và luôn chạy: lệnh chờ của tài khoản "
                             "không chọn vẫn khớp với dữ liệu thật."),
            ("Vốn đã nạp", "vốn ban đầu + các lần bổ sung; lãi/lỗ tính trên số này nên nạp thêm không bị tính là lãi."),
        ),
    ),
    PageGuide(
        "margin", "Margin", "views/margin.py", "🏦",
        "Tập vay tiền mua cổ phiếu (ký quỹ) và hiểu call margin, bán giải chấp — mô phỏng theo VPBankS.",
        (
            "Bấm **Bật giao dịch ký quỹ** (hoặc chỉ cần tích **Dùng tiền vay** khi đặt mua: app tự bật). Bật xong "
            "mới chỉ mở quyền vay, chưa vay đồng nào.",
            "Khi đặt **MUA** trên bảng điện, tích ô **Dùng tiền vay** thì lệnh đó mới được vay; phiếu lệnh "
            "hiện bao nhiêu tiền của bạn, bao nhiêu tiền vay và lãi ước tính mỗi ngày.",
            "Theo dõi **Rtt** (tỷ lệ ký quỹ) và thông báo trên trang này. Xuống ngưỡng thì nộp thêm tiền "
            "(tab Tài khoản → Bổ sung vốn) hoặc bán bớt cổ phiếu.",
            "Tra **danh mục ký quỹ** ở cuối trang: mã nào được vay, tối đa bao nhiêu %. Mã UPCoM không được vay.",
            "**Thu nợ tự động:** đang nợ margin thì **mọi khoản tiền vào tài khoản đều tự trả nợ trước**: trả lãi "
            "trước, rồi trả gốc của khoản vay cũ nhất trước. Tiền vào gồm tiền nạp thêm và tiền bán cổ phiếu về "
            "(13:00 ngày T+2), bán mã nào cũng vậy. Bạn không phải bấm trả nợ, và không giữ lại tiền mặt được khi "
            "còn nợ. Tiền đang giữ cho lệnh mua chưa khớp thì không bị lấy trả nợ. Mỗi lần trả, app báo ở tab "
            "Tài sản và mục Thông báo của trang này.",
            "**Ví dụ:** đang nợ gốc 50.000.000 đ, lãi đã cộng 200.000 đ (tổng nợ 50.200.000 đ).\n"
            "    - **Nạp thêm 30.000.000 đ:** trả lãi 200.000 đ, rồi trả gốc 29.800.000 đ. Nợ còn 20.200.000 đ; "
            "tiền khả dụng **không tăng**, vì cả 30 triệu đã đi trả nợ.\n"
            "    - **Bán 1.000 cổ phiếu VIC giá 240.000 đ:** giá trị 240.000.000 đ, trừ phí 0,15% (360.000 đ) và thuế "
            "0,1% (240.000 đ) còn 239.400.000 đ, về lúc 13:00 T+2. Trong lúc chờ, lãi vẫn cộng trên 20.200.000 đ "
            "(khoảng 7.471 đ/ngày); giả sử thêm 3 ngày là 22.414 đ.\n"
            "    - **Lúc tiền về:** app trả hết nợ 20.222.414 đ, tài khoản còn 219.177.586 đ tiền khả dụng. Vì vậy số "
            "tiền bán về bạn thấy ít hơn số ở bảng Chờ về: phần chênh đã đi trả nợ, ô **Nợ margin** ở tab Tài sản "
            "giảm đúng bằng số đó.",
            "Trong lúc tiền bán còn chờ về, **Rtt đã tính khoản này** (dư nợ quy đổi trừ tiền chờ về), nên bán bớt "
            "cổ phiếu giúp Rtt tăng ngay, không phải đợi T+2.",
            "Chỉ tắt margin được khi đã trả hết nợ.",
        ),
        (
            ("Rtt", "tài sản bảo đảm quy đổi / dư nợ quy đổi. Càng cao càng an toàn."),
            ("Ngưỡng", "≤ 85% cảnh báo · < 80% bị call (3 ngày làm việc để bổ sung) · ≤ 75% bị bán từ ngày làm việc sau."),
            ("Tính Rtt theo giá nào", "trong phiên dùng giá tham chiếu, nên giá giảm trong phiên chưa làm Rtt "
                                      "giảm ngay; Rtt đổi khi hết phiên."),
            ("Lãi vay", "13,5%/năm, tính theo ngày trên số tiền thực vay; tiền vào tài khoản tự trả lãi trước, gốc sau."),
            ("Thu nợ tự động", "theo Chính sách eMargin của VPBankS (mục 17): hệ thống tự thu nợ khi tài khoản có "
                               "tiền. Ngoài đời VPBankS tách tiểu khoản thường và tiểu khoản ký quỹ, chỉ tiền trong "
                               "tiểu khoản ký quỹ bị thu. App gộp chung một tài khoản nên mọi tiền vào đều trả nợ."),
        ),
    ),
    PageGuide(  # tab Hiệu quả đầu tư
        "hieu_qua", "Hiệu quả đầu tư", "views/hieu_qua.py", "📊",
        "Xem lại kết quả đầu tư của tài khoản ảo: lãi/lỗ theo kỳ và theo tháng, so với VN-Index, danh mục, "
        "thống kê giao dịch.",
        (
            "Chọn **Trực tiếp** hoặc **Phát lại** và tài khoản ở đầu trang. Tài khoản phát lại tính tới giờ đang phát "
            "lại. Cần ít nhất một lệnh đã khớp mới có số liệu.",
            "**Lợi nhuận theo kỳ** (1 tuần … 3 năm) và **theo tháng**; kỳ dài hơn thời gian bạn đã tập thì ghi "
            "\"chưa đủ dữ liệu\".",
            "**Điểm rủi ro** 1–10 mỗi tháng: dồn vốn vào ít mã, vay margin, ít tiền mặt thì điểm cao. Bấm ⓘ xem cách tính.",
            "Ba thẻ **Hiệu quả / Lợi nhuận / So sánh**: chọn 1T/3T/6T/1N hoặc từ ngày – đến ngày; kéo chuột trên "
            "cột tài sản ròng để phóng to một đoạn.",
            "**Danh mục** theo mã hoặc theo ngành (ngành ICB từ SSI); **Thống kê giao dịch** các lệnh bán đã đóng, "
            "kèm hai ô thói quen có nguồn nghiên cứu; **Lãi/lỗ tổng hợp** theo từng mã và chi phí đã trả.",
            "Mục **Phương pháp và giới hạn** cuối trang ghi công thức và nguồn.",
        ),
        (
            ("Lợi nhuận theo thời gian (TWR)", "loại bỏ ảnh hưởng của tiền bổ sung, nên so được với VN-Index."),
            ("Beta", "tài khoản nhạy với VN-Index đến đâu; 1 = đi cùng thị trường."),
            ("Trượt giá", "giá khớp thực tế kém hơn giá tốt nhất lúc bạn đặt lệnh."),
            ("Vòng quay", "giá trị mua bán mỗi tháng so với tài sản; cao quá thì chi phí ăn mòn lợi nhuận."),
        ),
    ),
    PageGuide(  # tab Mô phỏng
        "mo_phong", "Mô phỏng", "views/mo_phong.py", "🧮",
        "Máy tính “nếu như”: mua một mã, giá tăng/giảm bao nhiêu % thì lãi/lỗ bao nhiêu, có vay thì tốn bao nhiêu.",
        (
            "Gõ **mã cổ phiếu**: giá mua tự điền theo giá gần nhất, sửa được.",
            "**Số tiền** là tiền khả dụng của tài khoản ảo đang chọn. Kéo thanh để dùng bao nhiêu %, muốn thử nhiều "
            "tiền hơn thì cộng thêm tiền giả định. App tự tính mua được tối đa bao nhiêu cổ phiếu (tắt để tự nhập).",
            "Bật **Vay margin** để vay thêm theo tỷ lệ cho vay của mã; app vay vừa đủ phần còn thiếu.",
            "Chọn **giữ bao nhiêu ngày** (sớm nhất là ngày cổ phiếu về theo T+2) và kéo **giá bán tăng/giảm %**.",
            "Xem kết quả: lãi/lỗ, giá hòa vốn, giá bị call. **Rê chuột lên biểu đồ** để xem chi tiết từng mức giá; "
            "bản đồ nhiệt cho thấy cùng mức giá mà giữ lâu hơn thì lãi/lỗ đổi thế nào.",
            "Trang chỉ tính toán: không đặt lệnh, không đổi tài khoản ảo.",
        ),
        (
            ("Giá hòa vốn", "giá bán để không lãi không lỗ sau phí mua, phí bán, thuế bán và lãi vay."),
            ("Lãi vay", "13,5%/năm, tính theo ngày lịch từ ngày mua tới ngày tiền bán về (T+2 sau ngày bán)."),
            ("Giá bị call", "giá làm tỷ lệ ký quỹ Rtt xuống 80%; xuống 75% thì bị bán giải chấp."),
            ("Khoản vay 90 ngày", "quá hạn thì phần quá hạn chịu lãi ×1,5 và bị bán thu nợ."),
        ),
    ),
    PageGuide(  # tab Lưu trữ
        "luu_tru", "Lưu trữ", "views/luu_tru.py", "🗄️",
        "Bật/tắt thu dữ liệu phiên trực tiếp từ SSI và chọn giữ lại tối đa bao nhiêu phiên dữ liệu thô (1–15) để phát lại.",
        (
            "Tick **Tự động thu theo lịch**: máy tự thu 08:50–11:35 và 12:55–15:05 thứ Hai–Sáu, kể cả khi đóng tab hay "
            "tắt app. Bỏ tick để ngừng. Tắt/khởi động lại máy thì mở app một lần, bộ ghi tự chạy lại.",
            "Không tick: bấm **Thu hôm nay** để thu các khung giờ còn lại của hôm nay, **Dừng thu** để dừng; thu đến "
            "đâu giữ đến đó.",
            "Nhập số phiên muốn giữ (1–15). Số tính theo **phiên có giao dịch**: ngày nghỉ, ngày ghi thử không tính.",
            "Nếu số mới làm một số phiên cũ bị xóa, trang liệt kê các ngày đó; tích **Tôi hiểu** rồi mới bấm **Lưu** được.",
            "Bộ ghi đọc số đã lưu mỗi ngày trước khi thu và xóa phiên cũ nhất sau khi nén xong phiên mới (sau 15:05).",
            "Chỉ xóa dữ liệu thô; ảnh chụp cuối phiên, giá đóng cửa theo ngày, tài khoản ảo vẫn giữ.",
        ),
        (
            ("Dữ liệu thô", "toàn bộ tin bảng giá và khớp lệnh HOSE bộ ghi đã lưu, dùng cho tab Phát lại."),
        ),
    ),
)

# Thứ tự tab trên thanh điều hướng (main.py dựng từ PAGES) và trang Giới thiệu — sắp lại cho
# hợp lý. Theo hành trình người dùng: giao dịch (bảng điện, phát lại, tính thử "nếu như") → xem kết quả (tài sản đang
# có gì, đầu tư hiệu quả không) → quản lý (vay margin, tài khoản ảo và vốn).
ORDER = ("bang_dien", "phat_lai", "mo_phong", "tai_san", "hieu_qua", "margin", "tai_khoan", "luu_tru")
PAGES = tuple(sorted(PAGES, key=lambda p: ORDER.index(p.key)))

# Mục "Phương pháp và giới hạn" của tab Hiệu quả đầu tư. Công thức đầy đủ: docs/phan_tich.md.
ANALYSIS_METHOD = """
**Dữ liệu dùng để tính**
- Sổ khớp lệnh, lệnh và các lần nạp vốn của tài khoản giả lập; giá đóng cửa từng ngày của các mã bạn đã
  giao dịch và VN-Index lấy qua **SSI REST**, thiếu thì lấy giá cuối phiên do bộ ghi lưu. Hôm nay dùng giá
  đang hiện ở tab Tài sản.

**Hiệu quả**
- Tài sản ròng mỗi ngày = tiền + số cổ phiếu × giá đóng cửa, dựng lại từ sổ khớp lệnh. Tiền bán đang chờ
  T+2 vẫn tính là tài sản của bạn; tiền vay margin không làm tài sản ròng tăng.
- **Lợi nhuận theo thời gian (TWR)**: nhân dồn lợi nhuận từng ngày, coi tiền bổ sung vào đầu ngày — cách
  chuẩn GIPS của CFA Institute, để tiền nạp thêm không bị tính là lãi và so được với chỉ số.
- **VN-Index cùng kỳ**: từ giá đóng cửa phiên ngay trước ngày bạn bắt đầu tới ngày cuối.
- **Sụt giảm lớn nhất**: mức giảm lớn nhất từ một đỉnh tới đáy sau đó trên đường lợi nhuận lũy kế.
- **Tỷ lệ lệnh lãi**: số lệnh bán có lãi ròng (đã trừ phí, thuế, theo giá vốn bình quân) / số lệnh bán.

- **Theo kỳ, theo tháng, theo năm**: TWR trên các ngày trong khoảng; lãi/lỗ bằng tiền = tài sản ròng cuối −
  đầu − tiền nạp trong khoảng. Kỳ bắt đầu trước ngày có tài khoản thì ghi "chưa đủ dữ liệu".
- **Beta** = cov(lợi nhuận ngày của bạn, của VN-Index) / var(lợi nhuận ngày VN-Index) (CAPM, Sharpe 1964),
  cần ít nhất 20 ngày.

**Rủi ro** (mốc tham khảo, không phải quy định với nhà đầu tư cá nhân)
- Luật **5/10/40** của Chỉ thị UCITS 2009/65/EC (giới hạn đa dạng hóa của quỹ đại chúng châu Âu): một mã
  không quá 10% tài sản; các mã trên 5% cộng lại không quá 40%.
- **Điểm rủi ro** 1–10 = 1 + 9 × (0,4·dồn vốn + 0,4·vay + 0,2·phơi nhiễm). Dồn vốn đo theo luật 5/10/40; vay =
  dư nợ / tài sản ròng (tối đa 1, mức trần khi vay theo tỷ lệ cho vay cao nhất 50% của VPBankS; bị call theo
  ngưỡng 80% của VPBankS thì tính 1); phơi nhiễm = 1 − tỷ trọng tiền. Trọng số và thang điểm do app tự đặt.

**Phân ngành**: ICB do SSI cung cấp trong thông tin chi tiết mã (SSI FastConnect).

**Chi phí ẩn**
- Phí và thuế đã trả, lãi vay margin, và **trượt giá** của phần khớp ngay lúc đặt: mua = (giá khớp − giá
  bán tốt nhất lúc đặt) × KL, bán ngược lại. Lệnh LO nằm chờ rồi mới khớp không tính trượt giá.

**Thói quen**
- **Giao dịch quá dày**: vòng quay quy về tháng (21 phiên) trên 8,8% — mốc của Barber & Odean (2000), nhóm
  giao dịch dày nhất có lợi nhuận ròng kém thị trường vì chi phí.
- **Chốt lãi sớm, gồng lỗ**: so tỷ lệ chốt lãi (PGR) với tỷ lệ cắt lỗ (PLR) theo Odean (1998), kết luận bằng
  kiểm định hai tỷ lệ ở mức ý nghĩa 5% (|z| > 1,96), chỉ khi đủ số quan sát.

**Giới hạn**
- Tài khoản giả lập, thời gian tập ngắn: nhiều chỉ số ghi **tạm tính** hoặc **chưa đủ dữ liệu** thay vì kết luận.
- Ngày thiếu giá đóng cửa thì định giá bằng giá gần nhất trước đó (trang ghi số ngày như vậy). Lãi vay chỉ có
  tổng nên trừ vào ngày cuối.
- Đây là **công cụ học tập**, không phải khuyến nghị đầu tư.
"""

FAQ = [
    ("Giá trong app có phải giá thật không?",
     "Có. Giá, sổ lệnh và các lần khớp lấy trực tiếp từ SSI. Chỉ lệnh của bạn và tiền là giả lập."),
    ("Vì sao lệnh của tôi bị từ chối?",
     "Phiếu lệnh luôn ghi lý do. Hay gặp nhất: giá không đúng bước giá, ngoài trần/sàn, khối lượng không "
     "phải bội số 100, loại lệnh không dùng được ở sàn hay phiên đó, hoặc không đủ tiền / cổ phiếu."),
    ("Vì sao chưa bán được cổ phiếu vừa mua?",
     "Theo T+2, cổ phiếu mua hôm nay về lúc 13:00 ngày làm việc thứ 2 sau đó. Xem đếm ngược ở tab Tài sản."),
    ("Lệnh LO của tôi sao mãi chưa khớp?",
     "LO chỉ khớp khi sổ lệnh thật chạm giá bạn đặt. App chỉ thấy 3 mức giá công khai, không biết hàng đợi "
     "thật, nên lệnh treo đúng giá tốt nhất có thể khớp chậm hơn ngoài đời."),
    ("Ngoài giờ bảng điện hiện gì?",
     "Sàn chỉ gửi giá trong giờ giao dịch. Ngoài giờ bảng hiện số lúc hết phiên gần nhất do máy đã ghi "
     "(nhãn \"Dữ liệu cuối phiên\"); máy mới chưa ghi phiên nào thì bảng trống, tài khoản vẫn xem ở tab Tài sản. "
     "Nếu phiên đó máy tắt sớm (ghi thiếu), bảng tự lấy lại giá và khối lượng cuối ngày từ SSI trong vài phút "
     "(có nhãn tiến độ, bấm mã nào thì mã đó được lấy trước; không lấy chứng quyền). Dư mua/bán lúc đóng cửa "
     "không lấy lại được nên để trống."),
    ("Bảng điện báo lỗi kết nối SSI thì sao?",
     "Dịch vụ tự thử lại sau 15 giây; nếu SSI từ chối đăng nhập nhiều lần thì thử thưa dần (tối đa 10 phút "
     "một lần) để không bị chặn lâu hơn. Có thể bấm Ngắt rồi Bật lại."),
]

METHOD_LIMITS = """
- Lệnh giả lập được so với **sổ lệnh thật đang công bố** (3 mức giá tốt nhất mỗi bên), **không ảnh hưởng
  thị trường thật**. Lệnh lớn ăn lần lượt qua các mức giá nên có **trượt giá**; phần vượt quá các mức công
  khai xử lý theo loại lệnh (LO nằm chờ, MTL chuyển LO, MOK hủy cả lệnh, MAK hủy phần dư).
- Phiên định kỳ **ATO/ATC/PLO**: lệnh chờ tới khi sàn công bố kết quả đợt rồi khớp theo **giá mở/đóng cửa
  thật**, tổng khối lượng không quá khối lượng sàn thật khớp. Vì không thấy toàn bộ sổ lệnh, lệnh sát giá có
  thể được khớp dù ngoài đời chưa chắc.
- Chỉ giao dịch **lô chẵn** (bội số 100). Phí 0,15% mỗi lần mua/bán (chỉnh được), thuế bán 0,1%, tiền và
  cổ phiếu về lúc 13:00 ngày T+2, không ứng trước tiền bán.
- **Chưa có quyền của cổ đông** như app chứng khoán thật: không tự nhận cổ tức tiền mặt, cổ tức bằng cổ phiếu,
  cổ phiếu thưởng, quyền mua phát hành thêm. Ngày chốt quyền giá bị điều chỉnh giảm mà app không bù lại, nên
  lãi/lỗ của mã có sự kiện quyền có thể trông xấu hơn thực tế.
- Quy định sàn theo hệ thống KRX, tra ngày 08/11/2026; margin theo chính sách công bố của VPBankS. Chi tiết
  nguồn trong tài liệu dự án.
- Nguồn dữ liệu là **SSI FastConnect**. Mất kết nối quá 5 giây thì không khớp bằng giá cũ. Bảng điện không lưu
  từng tin; **bộ ghi tự động** lưu tin gốc của sàn **HOSE** và ảnh chụp cuối phiên
  3 sàn, giá đóng cửa theo ngày, để định giá ngoài giờ, phân tích và kiểm chứng.
- **Phát lại** dùng chính các tin đã ghi, theo giờ máy nhận tin lúc trực tiếp; chỉ có sàn HOSE. Tài khoản phát
  lại tách riêng tài khoản trực tiếp. Mỗi lần khớp ghi cả giờ thật và giờ của phiên được phát lại.
- Đây là sản phẩm của **đồ án môn học, chỉ phục vụ học tập và nghiên cứu**. Dữ liệu SSI chỉ dùng cho mục đích
  đó, không dùng thương mại, không phân phối lại. Thư mục `data_sample/` là một phần nhỏ dữ liệu đã thu, kèm
  để chấm và chạy thử (xem `data_sample/README.md`).
"""


def page(key: str) -> PageGuide:
    return next(p for p in PAGES if p.key == key)


def help_markdown(key: str) -> str:
    """Nội dung khung nổi "❓ Cách dùng" của một tab."""
    guide = page(key)
    lines = [f"**{guide.title}** — {guide.summary}", ""]
    lines += [f"{i}. {step}" for i, step in enumerate(guide.steps, 1)]
    if guide.terms:
        lines += ["", "**Thuật ngữ trên trang**", ""]
        lines += [f"- **{term}:** {meaning}" for term, meaning in guide.terms]
    lines += ["", "_Hướng dẫn đầy đủ ở tab Giới thiệu._"]
    return "\n".join(lines)
