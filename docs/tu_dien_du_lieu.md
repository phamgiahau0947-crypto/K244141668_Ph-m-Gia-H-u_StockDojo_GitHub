# Từ điển dữ liệu chuẩn hóa

> Mã nguồn: `src/data/schema.py`. Nguồn dữ liệu: SSI FastConnect Data (WebSocket và REST).
> Cột "Khóa SSI" lấy từ mô hình của `ssi-sdk` 3.3.2 (`ssi_sdk/models/streaming.py`) và đã đối chiếu với tin WebSocket,
> REST thật (kết quả ở mục cuối).

## Quy ước chung
| Quy ước | Giá trị |
|---|---|
| Đơn vị giá | Số nguyên, **đồng**. Bộ chuẩn hóa của từng nguồn tự đổi (REST SSI đã thấy giá theo đồng, ví dụ 20400). |
| Đơn vị khối lượng | Số nguyên, **cổ phiếu** |
| Giá trị giao dịch | Số nguyên, **đồng** |
| Thời gian | datetime có múi giờ, quy về **Asia/Ho_Chi_Minh (UTC+7)**. Kiểm tra bằng `utcoffset()` khác None |
| Sàn | `HOSE`, `HNX`, `UPCOM` |
| Dữ liệu thiếu | `None`. Không thay bằng 0, vì 0 có nghĩa khác (ví dụ khối lượng bằng 0). |
| Dữ liệu sai bất biến | Báo `SchemaError` khi tạo đối tượng. Bộ chuẩn hóa phải bắt lỗi này, ghi log, bỏ tin đó và đếm lại để báo cáo chất lượng. |

## PriceLevel — một mức giá trong sổ lệnh
| Trường | Kiểu | Ý nghĩa | Khóa SSI |
|---|---|---|---|
| price | int > 0 | Giá chào | `bids[i][0]`, `asks[i][0]` |
| volume | int > 0 | Tổng khối lượng chào ở giá đó | `bids[i][1]`, `asks[i][1]` |

## Quote — sổ lệnh công khai
| Trường | Kiểu | Ý nghĩa | Khóa SSI (topic `quote.*`) |
|---|---|---|---|
| symbol | str | Mã chứng khoán | `s` |
| time | datetime | Thời điểm của tin | `t` |
| bids | tuple[PriceLevel] | Các mức mua, tốt nhất trước (giá giảm dần) | `bids` |
| asks | tuple[PriceLevel] | Các mức bán, tốt nhất trước (giá tăng dần) | `asks` |
| source | str | `ssi` / `replay` | — |

Ý nghĩa tài chính: dùng để khớp lệnh giả lập và tính trượt giá (xem `docs/quy_tac_giao_dich.md` Mục 11). Cho phép giá mua ≥ giá bán vì trong phiên định kỳ sổ lệnh có thể giao nhau.

## Trade — một lần khớp thật
| Trường | Kiểu | Ý nghĩa | Khóa SSI (topic `trade.<mã>`) |
|---|---|---|---|
| symbol | str | Mã | `s` |
| time | datetime | Thời điểm khớp | `t` |
| price | int > 0 | Giá khớp | `p` (có thể là chữ như "ATO": bộ chuẩn hóa phải xử lý) |
| volume | int > 0 | Khối lượng của lần khớp | `q` |
| total_volume | int \| None | Khối lượng lũy kế trong ngày | `v` |
| side | B / S / U | Bên chủ động | `si` |

Tin trade của SSI còn có `o`, `h`, `l`, `a` (mở cửa, cao, thấp, trung bình): đưa vào `SymbolSnapshot`.

## DailyInfo — giá trong ngày
| Trường | Kiểu | Ý nghĩa | Khóa SSI |
|---|---|---|---|
| symbol | str | Mã | `s` (stream `market.<mã>`) / `symbol` (REST) |
| exchange | Exchange | Sàn | `b` / `board` |
| trading_date | date (đúng kiểu `date`, không nhận `datetime`) | Ngày giao dịch | `tradingDate` (REST, dạng `YYYY/MM/DD`) |
| ref_price | int | Giá tham chiếu | `ref` / `refPrice` |
| ceiling | int | Giá trần | `ce` / `ceiling` |
| floor | int | Giá sàn | `fl` / `floor` |

Dữ liệu thật 09/11/2026: luồng WebSocket **không gửi** `market.<mã>` trong lúc ghi. DailyInfo lấy từ REST `masterdata` (`SsiNormalizer.load_masterdata`, file `masterdata.json` ở thư mục ngày); chỉ dòng có `tradingDate` đúng ngày mới thành DailyInfo, dòng ngày khác chỉ cho biết sàn. Nếu sau này có `market.<mã>` thì bản đó được ưu tiên.

Bất biến: 0 < sàn ≤ tham chiếu ≤ trần. Bộ giả lập lấy trần/sàn từ đây, không tự tính (xem `docs/quy_tac_giao_dich.md` Mục 7).

## ForeignFlow — khối ngoại (lũy kế trong ngày)
| Trường | Kiểu | Ý nghĩa | Khóa SSI (topic `room.*`) |
|---|---|---|---|
| buy_volume / sell_volume | int | Khối lượng mua / bán | `bq` / `sq` |
| buy_value / sell_value | int | Giá trị mua / bán | `bv` / `sv` |
| total_room | int \| None | Tổng room | `tr` |
| current_room | int \| None | Room còn lại | `cr` |
| net_value (tính ra) | int | Mua ròng = buy_value − sell_value | — |

Dữ liệu thật 09/11/2026: SSI nhận đăng ký kênh `room.<sàn>@*` nhưng **không gửi tin nào**, nên cột khối ngoại đang trống. REST `securitiesSummary` (theo từng mã) có `totalForeignBuy`, `totalForeignBuyValue`, `totalForeignSell`, `totalForeignSellValue`, `remainForeignRoom`, `totalForeignRoom`. Nguồn này chưa được nối vào sản phẩm.

## IndexSnapshot — chỉ số và độ rộng thị trường
Dữ liệu thật 09/11/2026: chỉ số đến dưới topic `indexsummary.<mã>` (có thêm `b`, `ss`, `tmv`, `tmq`, `tvp`, `tqp`), xử lý như `trade.index`. Kênh `trade.*` còn gửi cả chỉ số như VNXALLSHARE, VNMIDCAP với giá lẻ: bị bỏ, đếm `gia_le`.

| Trường | Kiểu | Ý nghĩa | Khóa SSI (topic `indexsummary.<mã>` / `trade.index.<mã>`) |
|---|---|---|---|
| code | str | Mã chỉ số (VNINDEX, VN30, HNXINDEX, HNX30, UPCOMINDEX) | `s` |
| value | float > 0 | Giá trị chỉ số | `v` |
| change / change_percent | float | Thay đổi điểm / % | `c` / `cr` |
| advances / declines / no_change | int | Số mã tăng / giảm / đứng giá | `adv` / `dec` / `nc` |
| ceilings / floors | int | Số mã trần / sàn | `ce` / `fl` |
| total_volume / total_value | int | Tổng khối lượng / giá trị | `tq` / `tv` |

Theo `ssi-sdk`, nghĩa các khóa viết tắt này được suy ra, chưa xác nhận trên tin thật.

## SessionStatus — trạng thái phiên
| Trường | Kiểu | Ý nghĩa | Khóa SSI (topic `market.flag`) |
|---|---|---|---|
| exchange | Exchange | Sàn | `b` |
| time | datetime | Thời điểm | `t` |
| session | Session | Phiên chuẩn hóa: PRE, ATO, LO, BREAK, ATC, PLO, PT, C, HALT, UNKNOWN | đổi từ `f` |
| raw_flag | str | Mã gốc của nguồn, giữ để truy vết | `f` |

Bảng đổi mã cờ SSI sang `Session`: `SESSION_FLAGS` trong `src/ssi_api/normalize.py`; mức đã kiểm chứng xem mục "Kết quả đối chiếu dữ liệu thật" ở cuối file.

## SymbolSnapshot — ảnh chụp mới nhất của một mã
Ghép từ các loại tin trên. Bộ giả lập và giao diện dùng kiểu này. Gồm `info`, `quote`, `last_trade`, `foreign`, `open_price`, `high_price`, `low_price`, `total_volume`, `total_value`, `updated_at`. Tính thêm `last_price`, `change` (đồng) và `change_percent` so với tham chiếu. `extras` giữ trường riêng của nguồn, chỉ đọc (sửa sau khi tạo báo `TypeError`).

## Nguồn dữ liệu chung — `src/data/source.py`
Mọi lớp sau lấy dữ liệu qua `MarketSource`, không gọi thẳng bộ kết nối SSI.

| Thành phần | Trả về | Ghi chú |
|---|---|---|
| `status(now)` | `SourceStatus` (state, message, last_update, detail) | state: `live`, `stale`, `offline`, `closed`, `no_data`, `demo`. `usable` = live hoặc demo |
| `snapshots()` | `list[SymbolSnapshot]` | Nguồn SSI: mọi mã trong danh mục REST, kể cả mã chưa có tin |
| `indices()` | `list[IndexSnapshot]` | |
| `session(sàn)` | `SessionStatus \| None` | Trạng thái phiên do nguồn báo. `None` = nguồn chưa báo, **không** được hiểu là đang mở cửa |
| `recent_trades(mã)` | `list[Trade]` | Các lần khớp gần nhất, mới nhất trước (SSI: tối đa 50) |
| `price_history(mã)` | `list[(phút, giá)]` | Giá khớp cuối mỗi phút có khớp, theo thứ tự giờ |
| `find_snapshot(nguồn, mã)` | `SymbolSnapshot \| None` | Hàm tiện ích |
| `get_source(khóa)` | nguồn | `demo`, `ssi`; khóa lạ dùng dữ liệu mẫu có nhãn |

## Chuẩn hóa SSI — `src/ssi_api/normalize.py`
- `SsiNormalizer(ngày).feed(khung_tin, giờ_nhận)` trả các đối tượng chuẩn hóa ở trên và cập nhật ảnh chụp từng mã; không bao giờ ném lỗi vì dữ liệu xấu.
- `report` (QualityReport): `received` theo loại tin, `accepted`, `dropped` theo lý do (`thieu_ma`, `sai_kieu`, `trung`, `den_muon`, `khac_ngay`, `ngoai_bien_do`, `so_lenh_sai_thu_tu`, `gia_khong_phai_so`, `san_khong_ho_tro`, `loai_khong_dung`...), `notes` cho tin vẫn dùng nhưng đáng ngờ (`gio_tu_may_nhan`, `lech_gio`, `khop_den_muon`, `chua_biet_san`, `co_phien_la`, `nghi_sai_don_vi_gia`, `muc_chao_ngoai_bien_do`).
- Các tham số đơn vị và bảng đổi mã nằm ở khối đầu file: `PRICE_MULTIPLIER` (1 = đồng), `VOLUME_MULTIPLIER` (1 = cổ phiếu), `BOARDS`, `SESSION_FLAGS`, dạng giờ `t` (đã đối chiếu với dữ liệu thật, mục cuối).
- Giá trị khớp trong ngày (`total_value`) cộng dồn giá × KL của các lần khớp nhận được, nên hụt nếu bộ ghi mất tin; có thể đối chiếu với `totalMatchValue` của REST.

## Kho đã chuẩn hóa — `src/data/store.py`
- `NormalizedStore(data/normalized/<ngày>.sqlite)`: bảng `quotes`, `trades`, `daily_info`, `foreign_flow`, `indices`, `sessions`; mỗi dòng có khóa `k` chống trùng = mã băm BLAKE2b 128 bit (32 ký tự hex) của các trường định danh.
- `daily_info` lấy từ danh mục REST `masterdata.json` đúng ngày (`live.iter_folder_events` trả các giá tham chiếu/trần/sàn trước mọi tin trong ngày).
- Ghi theo lô 50.000 dòng (`store.BATCH_ROWS`) từ bộ sinh, không giữ cả ngày trong bộ nhớ.
- Đọc: `quotes/trades/foreign(mã, start, end)`, `indices(mã chỉ số, ...)`, `sessions(sàn, ...)`, `daily_info(mã, ngày)`, `last_quote(mã, at)`, `symbols()`, `counts()`. Khoảng [start, end] gồm hai đầu.
- Kho dựng lại được từ dữ liệu thô bất cứ lúc nào (`scripts/normalize_day.py`), nên không phải giữ lâu. Đo thật phiên 19/11/2026: 1.172.603 dòng, 276 MB (dữ liệu thô nén 18,5 MB), ~8 phút; chạy lại thêm 0 dòng; đọc lại giá đóng cửa và tổng KL của HPG, SSI, SHB, VIC, DXG trùng SSI REST.

## Dữ liệu thô của bộ ghi — `src/data/raw_store.py`
- `data/raw/<YYYY-MM-DD>/<loại>.jsonl` trong lúc ghi; ngày đã xong nén thành `<loại>.jsonl.xz`. Đọc bằng `iter_lines(thư_mục_ngày, loại)`, tự đọc cả hai dạng.
- Mỗi dòng: `{"recv": giờ máy nhận (UTC+7), "source": "ssi", "frame": khung tin gốc}`. Loại: `quote`, `trade`, `index`, `room`, `market`, `ack`, `other`, ...
- `summary.json`: số dòng, dung lượng trước/sau nén từng loại. `no_session.json`: có file này nghĩa là ngày đó sàn không có phiên.
- `masterdata.json`: danh mục REST nguyên văn `{"fetched_at", "source", "rows": [...]}` (`src/ssi_api/refdata.py`). Bộ ghi tự động lấy đầu mỗi khung ghi nếu chưa có bản đúng ngày; chạy tay bằng `scripts/lay_danh_muc.py`. Không bị nén (không phải `.jsonl`).
- Nguồn trực tiếp (`src/ssi_api/live.py`) đọc file theo khối 32 MB; với `quote` chỉ chuẩn hóa bản mới nhất của mỗi mã trong khối (đếm `so_lenh_cu_bo_qua`). Báo cáo chất lượng đầy đủ vẫn lấy từ `scripts/normalize_day.py`, đọc hết mọi tin.

## Bằng chứng khớp lệnh giả lập — `src/app/evidence.py`
- File `data/accounts/live/<mã tài khoản>_khop.jsonl`, mỗi lần lệnh giả lập khớp một dòng JSON, chỉ ghi thêm. Kiểm tra lại bằng `scripts/doi_chieu_khop.py [mã tài khoản]`.
- Trường chung: `v` (phiên bản), `account_id`, `recorded_at`, `execution_id`, `order_id`, `time` (giờ khớp, UTC+7), `symbol`, `exchange`, `side` (BUY/SELL), `price` (đồng), `quantity` (CP), `fee`, `tax` (đồng, chuỗi số thập phân), `kind` (`lien_tuc` / `dinh_ky`), `session`.
- `order`: `type` (lúc đặt), `now_type` (sau chuyển đổi, ví dụ MTL→LO), `limit`, `quantity`, `created_at`, `benchmark` (giá đối ứng tốt nhất lúc đặt), `liquidation` (lệnh bán giải chấp).
- Khớp liên tục: `book` = sổ lệnh thật lúc khớp (`source`, `source_time` = **giờ gốc của SSI**, `bids`, `asks` dạng `[[giá, KL], ...]`); `left_after` = KL chào còn lại mà bộ khớp cho lệnh giả lập dùng tiếp, theo mức giá; `daily` = tham chiếu/trần/sàn.
- Khớp định kỳ: `auction` = `session`, `time` (giờ sàn của đợt), `price`, `volume` (giá và KL khớp thật của đợt).
- Danh sách tài khoản ảo: `data/accounts/live/danh_sach_tai_khoan.json` = `{"active": mã, "accounts": [{"id", "name", "created_at"}]}`. Tài khoản đã xóa nằm ở `data/accounts/da_xoa/<mã>_<giờ>/` kèm `thong_tin.json`.

## Dữ liệu ngoài giờ — `src/data/market_store.py`, thư mục `data/thi_truong/`
- `gia_ngay.csv`: cột `date` (YYYY-MM-DD), `symbol` (mã hoặc chỉ số), `open`, `high`, `low`, `close` (đồng; chỉ số là điểm), `volume` (CP), `value` (đồng), `source` (`ssi_rest_summary`), `fetched_at`. Nguồn: SSI REST `securitiesSummary`, đọc qua đối tượng `SecuritiesSummary` của ssi-sdk 3.3.2 (`open_price`, `high_price`, `low_price`, `close_price`, `total_match`, `total_match_value`). Một dòng mỗi (mã, ngày).
- `cuoi_phien/<YYYY-MM-DD>.json`: `trading_date`, `saved_at`, `sources` (`bo_ghi`, `bang_dien`), `cols` (= `live_hub.COLS`), `rows` {mã: dòng bảng điện}, `updated` {mã: giờ cập nhật}, `indices` (dạng `live_hub.index_item`). Chỉ gồm mã có ít nhất một lần khớp trong ngày.
- `nganh.json`: `source` (`ssi_rest_securitiesByBoard`), `rows` {mã: {`code` (mã ICB, ví dụ "8777"), `name` (tên ngành tiếng Việt, ví dụ "Môi giới chứng khoán"), `fetched_at`}}. Nguồn: SSI REST `/api/v3/data/securitiesByBoard?symbol=<mã>`, trường `icbCode`, `icbName`. Chỉ hỏi mã đã giao dịch mà chưa có; SSI không trả ngành thì `name` rỗng (trang ghi "Chưa rõ ngành"), 24 giờ sau mới hỏi lại. Đọc/ghi: `src/ssi_api/industry.py`.
- Giá dùng để định giá danh mục: khớp trực tiếp → đóng cửa đã lưu (ngày gần nhất) → tham chiếu. Nguồn từng mã hiện ở `positions[].mark_source` / `mark_date`.

## Phát lại — `src/data/replay.py`, `src/ssi_api/replay_hub.py`
- **Phiên dùng được** (`check_session`): thư mục `data/raw/<ngày>/` (rồi `data_sample/raw/<ngày>/` nếu data/raw không
  có hoặc lỗi) đã nén xong (không còn `.jsonl`, `.part*`, `.dang_nen`), có `summary.json`, không có `no_session.json`,
  có `quote.jsonl.xz` và `trade.jsonl.xz`, và `masterdata.json` có dòng `tradingDate` đúng ngày. Phiên không dùng được
  thì ghi lý do (ví dụ 17/11/2026: danh mục lưu là của 16/11) và phòng bỏ qua.
- **Thứ tự phát**: trộn `market`, `index`, `quote`, `trade` theo `recv` (giờ máy nhận lúc trực tiếp), không theo giờ sàn
  `t`. `DayReplay.due(đồng_hồ)` chỉ trả tin có `recv` ≤ đồng hồ.
- **Đồng hồ**: giờ ảo = mốc + giờ thật đã trôi × tốc độ (1/5/10/15/20x, mặc định 15x); tự nhảy qua 11:31–12:59 và
  14:48–15:00; ngày bắt đầu 08:58, kết thúc 15:00; hết dữ liệu sớm thì nhảy tới 15:00.
- **Vị trí phòng**: `data/accounts/replay/phong.json` = `{"position": giờ phát lại, "speed", "saved_at"}`. Mở lại dịch vụ
  giữa phiên thì dựng lại sổ lệnh tới `position` mà không đưa tin cho tài khoản.
- **Tài khoản phát lại**: `data/accounts/replay/` (cùng định dạng tài khoản trực tiếp), danh sách
  `danh_sach_tai_khoan.json`, tài khoản mặc định `phat_lai` ("Tài khoản phát lại").
- **Bằng chứng khớp phát lại**: `data/accounts/replay/<mã TK>_khop.jsonl`, cùng trường như bằng chứng khớp trực tiếp, thêm
  `replay` = `{"gio_that": giờ thật lúc khớp, "gio_phat_lai": giờ của phiên, "phien": ngày phiên}`.
- **Mốc đầu phiên**: `data/accounts/replay/moc_phien/<YYYY-MM-DD>/` = bản chép mọi file tài khoản
  phát lại lúc phòng mở phiên đó (08:58), có `_moc.json` khi chép xong. Phiên bị "Tới phiên" bỏ qua cũng có mốc: cùng
  bộ file lúc rời phiên cũ (tài khoản tự tính T+2, lãi vay tới giờ đang phát). "Về đầu phiên" trả thư mục tài khoản về mốc,
  xóa mốc các ngày sau; bản trước khi hoàn tác ở `moc_phien/da_hoan_tac/<giờ thật>/` (giữ 10). Mốc của ngày không còn
  dữ liệu thô bị xóa. Code: `AccountCheckpoints` trong `src/data/replay.py`.
- **Chạy nhanh khi "Sang phiên sau" còn lệnh chờ**: `DayReplay.keep_symbols` = tập mã cần (có lệnh
  chờ, đang giữ). Khi đặt, dòng `quote`/`trade` của mã ngoài tập bị bỏ **trước khi giải mã JSON** (mã cắt từ `topic`,
  giờ sàn cắt từ `t`), trừ dòng `trade` có giờ sàn 09:15:00, 09:15:01, 14:45:00, 14:45:01 (kết quả đợt ATO/ATC của
  mọi mã, cần để nhận ra đợt). `market`, `index` luôn giữ. Số dòng bỏ đếm ở `stats["bo_qua_loc"]`. Thứ tự và
  quy tắc "không trả tin sau đồng hồ" không đổi. Kết quả lần chạy gửi lên giao diện ở `replay.fast_report`
  (`id`, `day`, `from`, `seconds`, `lines` = câu kết quả từng lệnh).
- **Mốc trong phiên**: mốc giữa phiên chụp khi phòng phát (hoặc chạy nhanh) đi qua 09:00, 09:15,
  13:00, 14:30, ở `moc_phien/<YYYY-MM-DD>_<hhmm>/` (cùng cách chép như mốc đầu phiên; mốc đầu phiên vẫn là
  `moc_phien/<YYYY-MM-DD>/`). Lùi về mốc thì xóa mọi mốc sau đó. Danh sách mốc: `MARKS` trong `src/data/replay.py`.
- **Hoãn tin**: khi nhảy tới mốc hoặc dựng lại bảng điện (lùi về mốc, mở lại dịch vụ giữa phiên),
  `DayReplay.start_defer(tập mã)`: tin sổ lệnh/khớp của mã ngoài tập không được đưa ngay mà chỉ giữ **bản mới nhất
  mỗi mã** + `DEFER_TAPE` = 200 lần khớp gần nhất; tới đích thì `take_deferred()` đưa vào bảng một lần
  (`LiveHub.feed_catch_up`: ghép băng khớp lệnh theo giờ khớp, gửi lại cả bảng). Mỗi tin khớp SSI mang sẵn giá
  mở/cao/thấp, KL lũy kế và giá bình quân `a` của ngày nên dòng bảng điện giống hệt khi phát từng tin. `DayReplay`
  chỉ xếp loại (giữ/hoãn/bỏ) tin đã tới đồng hồ, tin sau đồng hồ không bị đụng tới. Khác biệt duy nhất: giờ của sổ
  lệnh là giờ bản mới nhất (khi phát từng tin, bản gửi lại y hệt bị bỏ nên giờ là của bản đầu), cùng nội dung.
- **Lệch đồng hồ máy–sàn** (đo 18/11/2026): `recv` (giờ máy) chậm hơn `t` (giờ sàn) ~0,6 s (93% tin sổ lệnh có `t` sau `recv`,
  lớn nhất 1,24 s). Vì vậy kiểm bằng chứng khớp (`evidence.check_row`, cả trực tiếp lẫn phát lại) chỉ coi là "nhìn trước
  tương lai" khi giờ sàn của sổ lệnh sau giờ khớp quá `CLOCK_SKEW_SECONDS` = 2 giây.

## Mẫu dữ liệu thật nộp kèm — `data_sample/`
- Một phần nhỏ (30 mã HOSE, phiên 18/11/2026, ~6,8 MB) của dữ liệu bộ ghi, giữ nguyên văn tin gốc, cùng định dạng với
  `data/`. Mô tả đầy đủ, mục đích sử dụng (chỉ học tập, nghiên cứu, chấm đồ án) và kết quả kiểm chứng:
  `data_sample/README.md`. Tạo lại bằng `scripts/tao_data_sample.py`; kiểm thử `tests/test_data_sample.py`.

## Kết quả đối chiếu dữ liệu thật (phiên 09/11, 17/11, 18/11/2026)
| Điểm cần xác nhận | Kết quả |
|---|---|
| Đơn vị giá trên WebSocket | **Đồng**, dạng chuỗi (ví dụ "66500"); `PRICE_MULTIPLIER = 1` đúng |
| Đơn vị khối lượng | **Cổ phiếu**; `VOLUME_MULTIPLIER = 1` đúng |
| Số mức giá trong `bids`/`asks` | **10 mức**, mức trống là "0" |
| Dạng giờ `t` | Ngày giờ: quote/index/flag `2026/11/09 09:00:00`, trade có mili giây `2026/11/09 09:00:00.474` (đã thêm vào `_TIME_FORMATS`) |
| Cờ phiên SSI → `Session` | Bảng `SESSION_FLAGS` trong `src/ssi_api/normalize.py`. **Đã đối chiếu 17/11, 18/11** (tin `market.FLAG`, 35 tin/ngày, giống nhau cả hai ngày): HOSE `ATO` 09:00 → `LO` 09:15 → `BREAK` 11:30 → `LO` 13:00 → `ATC` 14:30 → `C` 14:45. HNX `LO` 09:00 → `BREAK` 11:30 → `LO` 13:00 → `ATC` 14:30 → **`C` 14:45 (không có cờ `PLO`)**. UPCoM `LO` 09:00 → `BREAK` → `LO` 13:00 → `C` 15:00. Phái sinh (`DER`) có cờ nhưng bị bỏ. Chỉ gặp 5 giá trị `ATO`, `LO`, `BREAK`, `ATC`, `C`, đều có trong bảng. Cờ tới trước mốc giờ 0–3 giây. Vì HNX không có cờ `PLO`, bàn giao dịch hiểu `C` của HNX lúc 14:45–15:00 là PLO (`trading_desk.effective_session`) |
| Khóa chỉ số | Topic thật là `indexsummary.<mã>`; nghĩa khóa theo `ssi-sdk`, giá trị VNINDEX khớp REST (16/11 đóng 1.736,89) nhưng chưa đối chiếu từng khóa độ rộng (`adv`, `dec`...) |
| Khóa khối ngoại | Kênh `room` **không gửi tin**; khối ngoại chỉ có qua REST `securitiesSummary` (xem mục ForeignFlow) |
