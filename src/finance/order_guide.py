"""Nội dung ngắn cho UI; căn cứ docs/quy_tac_giao_dich.md

Loại lệnh hợp lệ và tính năng đã triển khai là hai thông tin riêng.
ATO/ATC/PLO khớp theo matching.match_auction: theo giá khớp thật của sàn.
"""
from dataclasses import dataclass

from src.finance.rules import OrderType, RuleIssue


@dataclass(frozen=True)
class OrderGuide:
    summary: str
    remainder: str
    available: bool = True


GUIDES = {
    OrderType.LO: OrderGuide("Mua không cao hơn giá đặt; bán không thấp hơn giá đặt.",
                            "Phần dư chờ tới khi hủy hoặc hết ngày."),
    OrderType.MTL: OrderGuide("Khớp ngay lần lượt qua các mức giá đối ứng; có thể trượt giá.",
                             "Phần dư chuyển LO một bước ngoài giá khớp cuối, trong trần/sàn; không khớp được thì hủy."),
    OrderType.MOK: OrderGuide("HNX: chỉ khớp nếu đủ toàn bộ khối lượng ngay khi nhập.",
                             "Không đủ thì hủy cả lệnh, không khớp một phần."),
    OrderType.MAK: OrderGuide("HNX: khớp ngay lượng đang có ở các mức đối ứng.",
                             "Hủy phần dư ngay sau khi khớp."),
    OrderType.ATO: OrderGuide("HOSE 9:00–9:15: mua/bán tại giá mở cửa, không nhập giá; không sửa/hủy trong đợt.",
                             "Khớp theo giá mở cửa thật của sàn khi đợt kết thúc; phần chưa khớp tự hủy."),
    OrderType.ATC: OrderGuide("HOSE/HNX 14:30–14:45: mua/bán tại giá đóng cửa, không nhập giá; không sửa/hủy trong đợt.",
                             "Khớp theo giá đóng cửa thật của sàn khi đợt kết thúc; phần chưa khớp tự hủy."),
    OrderType.PLO: OrderGuide("HNX 14:45–15:00: mua/bán tại giá đóng cửa đã biết, không nhập giá, không sửa/hủy.",
                             "Khớp dần theo các lần khớp PLO thật của sàn; phần dư hết hiệu lực lúc 15:00."),
}

# Giải thích chung cho phiên định kỳ, hiện trên giao diện cạnh phiếu lệnh và ở phần hạn chế.
AUCTION_NOTE = (
    "Lệnh trong phiên ATO/ATC/PLO nằm chờ tới khi sàn công bố kết quả đợt, rồi khớp theo giá đó: "
    "ATO/ATC và LO mua giá ≥ (bán ≤) giá đợt đều khớp tại giá đợt, tổng khối lượng không quá khối "
    "lượng sàn thật khớp. Vì không thấy toàn bộ sổ lệnh, bộ giả lập có thể khớp lệnh sát giá dù "
    "ngoài đời chưa chắc khớp; lệnh giả lập không làm đổi giá của sàn."
)

# Giờ nghỉ trưa: quy ước của app, không phải quy định sàn.
BREAK_NOTE = (
    "Nghỉ trưa 11:30–13:00: sàn không khớp lệnh. Ứng dụng vẫn nhận lệnh LO (cả 3 sàn), giữ tiền/cổ "
    "phiếu ngay và để lệnh nằm chờ; từ 13:00 lệnh vào khớp liên tục theo sổ lệnh thật. Trong lúc "
    "nghỉ được hủy hoặc sửa lệnh LO. Lệnh thị trường (MTL, MOK, MAK) không đặt được vì phải khớp "
    "ngay khi nhập. Đây là quy ước của ứng dụng; cách xử lý thật tùy công ty chứng khoán."
)


HINTS = {
    "ODD_LOT": "Nhập 100, 200, 300… cổ phiếu; bản này chỉ mô phỏng lô chẵn.",
    "WRONG_TICK": "Chọn giá đúng bước của sàn và vùng giá; xem bước giá bên ô nhập.",
    "OUTSIDE_BAND": "Chọn giá trong khoảng sàn–trần được công bố hôm nay.",
    "WRONG_SESSION": "Chờ phiên cho phép loại lệnh này hoặc chọn loại lệnh khác (giờ nghỉ trưa chỉ nhận LO).",
    "INVALID_CALENDAR": "Kiểm tra múi giờ, trạng thái phiên và khoảng hiệu lực lịch.",
    "MISSING_DAILY_INFO": "Chờ đủ tham chiếu, trần và sàn trước khi đặt lệnh.",
    "STALE_DAILY_INFO": "Làm mới dữ liệu đúng mã, sàn và ngày giao dịch.",
    "INSUFFICIENT_CASH": "Giảm khối lượng hoặc hủy lệnh mua đang giữ tiền; tiền bán chờ về chưa dùng được.",
    "INSUFFICIENT_SHARES": "Chỉ bán cổ phiếu đã về và chưa bị giữ bởi lệnh bán khác.",
    "EDIT_WRONG_SESSION": "Chỉ sửa/hủy LO trong phiên liên tục hoặc giờ nghỉ trưa, đã được nguồn xác nhận.",
    "AMEND_ONE_FIELD": "Mỗi lần chỉ đổi giá hoặc khối lượng.",
    "AMEND_QUANTITY": "Khối lượng mới phải lớn hơn phần đã khớp; dùng hủy để bỏ hết phần dư.",
    "QUOTE_TIME": "Chờ bảng giá mới; không khớp bằng dữ liệu cũ hoặc ở tương lai.",
    "CROSSED_BOOK": "Chờ sổ giá hợp lệ cho khớp liên tục.",
    "MISSING_CLOSE": "PLO cần giá đóng cửa: chờ kết quả đợt ATC hoặc lần khớp cuối của mã.",
    "EDIT_NOT_LO": "ATO/ATC/PLO và lệnh thị trường không sửa/hủy được; chỉ sửa/hủy LO trong phiên liên tục.",
}


def order_guide(order_type: OrderType) -> OrderGuide:
    return GUIDES[OrderType(order_type)]


def rejection_guide(issue: RuleIssue) -> str:
    """Giữ lý do cụ thể của engine; mã mới vẫn có giải thích, không mất lỗi."""
    hint = HINTS.get(issue.code)
    return f"{issue.message} {hint}" if hint else issue.message
