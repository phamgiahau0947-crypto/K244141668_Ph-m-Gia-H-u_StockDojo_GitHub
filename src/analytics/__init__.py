"""Lớp phân tích cho người mới: hiệu quả, rủi ro, chi phí ẩn, hành vi.

Chỉ tính toán trên dữ liệu đưa vào (sổ khớp lệnh, vốn nạp, giá đóng cửa, chỉ số), không gọi mạng,
không đọc file. Phụ thuộc finance (Execution, calculate_pnl), không phụ thuộc app hay ssi_api.
Công thức và nguồn của từng ngưỡng: docs/phan_tich.md.
"""
