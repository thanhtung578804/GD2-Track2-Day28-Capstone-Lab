#!/usr/bin/env python3
"""Deterministic synthetic Vietnamese B2B dataset generator for Capstone Day 28 (CP2.1).

Generates SQL for:
  - crm.accounts       (default 220, >= 200; 8 regions; segment caps respected)
  - erp.orders         (default 2200, >= 2000)
  - erp.credit_requests (default 320, >= 300)

Same seed always produces identical UTF-8 bytes (never uses wall-clock time).
"""

from __future__ import annotations

import argparse
import hashlib
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_EPOCH = datetime(2026, 1, 1, 8, 0, 0, tzinfo=timezone.utc)
MILLION = 1_000_000

REGIONS: tuple[str, ...] = (
    "Hà Nội",
    "TP.HCM",
    "Đà Nẵng",
    "Hải Phòng",
    "Cần Thơ",
    "Bình Dương",
    "Đồng Nai",
    "Nghệ An",
)

SEGMENT_CAPS: dict[str, int] = {
    "sme": 400 * MILLION,
    "mid": 2_000 * MILLION,
    "enterprise": 10_000 * MILLION,
}

SEGMENTS: tuple[str, ...] = ("sme", "mid", "enterprise")
SEGMENT_WEIGHTS: tuple[float, ...] = (0.55, 0.32, 0.13)

ACCOUNT_STATUSES: tuple[str, ...] = ("active", "paused", "pending")
ACCOUNT_STATUS_WEIGHTS: tuple[float, ...] = (0.82, 0.10, 0.08)

ORDER_STATUSES: tuple[str, ...] = ("draft", "confirmed", "paid")
ORDER_STATUS_WEIGHTS: tuple[float, ...] = (0.15, 0.35, 0.50)

REQUEST_STATUSES: tuple[str, ...] = ("submitted", "approved", "rejected")
REQUEST_STATUS_WEIGHTS: tuple[float, ...] = (0.30, 0.45, 0.25)

COMPANY_PREFIXES: tuple[str, ...] = (
    "Công ty TNHH",
    "Công ty Cổ phần",
    "Công ty TNHH MTV",
    "Tập đoàn",
)

COMPANY_SECTORS: tuple[str, ...] = (
    "Thiết bị Văn phòng",
    "Thương mại Dịch vụ",
    "Công nghệ & Giải pháp",
    "Đầu tư & Phát triển",
    "Vật tư Doanh nghiệp",
    "Phân phối Thiết bị",
    "Giải pháp Số",
    "Hạ tầng Văn phòng",
    "Thương mại Tổng hợp",
    "Kỹ thuật & Tự động hóa",
)

BRAND_ROOTS: tuple[str, ...] = (
    "An Phát",
    "Minh Long",
    "Hoàng Gia",
    "Thiên Hòa",
    "Đại Nam",
    "Phú Quý",
    "Bình Minh",
    "Sài Gòn",
    "Trường Thịnh",
    "Hưng Thịnh",
    "Nam Việt",
    "Phương Đông",
    "Tân Tiến",
    "Việt Tín",
    "Kim Cương",
    "Hòa Bình",
    "Thành Công",
    "Á Châu",
    "Đông Dương",
    "Lạc Hồng",
    "Sao Mai",
    "Bảo Tín",
    "Quang Minh",
    "Thịnh Vượng",
    "Vạn Xuân",
    "Phúc Lộc",
    "Khải Hoàn",
    "Thăng Long",
)

COMPANY_SUFFIXES: tuple[str, ...] = (
    "Miền Bắc",
    "Miền Nam",
    "Miền Trung",
    "Việt Nam",
    "Mekong",
    "Đông Nam",
    "Global",
    "Pro",
    "Plus",
    "Group",
)

CREDIT_REASONS: tuple[str, ...] = (
    "Mở rộng đơn hàng máy in đa chức năng cho hệ thống chi nhánh mới",
    "Tăng nhu cầu trang bị nội thất và máy chiếu cho văn phòng Q2",
    "Ký hợp đồng cung cấp định kỳ giấy in và vật tư tiêu hao 6 tháng",
    "Nâng công suất mua sắm thiết bị hội nghị truyền hình cho phòng họp",
    "Mở thêm 3 điểm giao dịch cần đồng bộ máy tính văn phòng và máy quét",
    "Thanh toán đúng hạn liên tục 12 tháng, đề nghị nâng hạn mức phục vụ mùa cao điểm",
    "Đơn hàng dự án trang bị trọn gói cho tòa nhà văn phòng mới",
    "Tăng dự trữ thiết bị lưu trữ và máy hủy tài liệu theo hợp đồng khung",
)


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _build_unique_company_names(rng: random.Random, count: int) -> list[str]:
    pool: list[str] = []
    for prefix in COMPANY_PREFIXES:
        for sector in COMPANY_SECTORS:
            for root in BRAND_ROOTS:
                pool.append(f"{prefix} {sector} {root}")
                for suffix in COMPANY_SUFFIXES:
                    pool.append(f"{prefix} {sector} {root} {suffix}")
    rng.shuffle(pool)
    if count > len(pool):
        raise ValueError(f"Requested {count} accounts exceeds unique name pool ({len(pool)})")
    return pool[:count]


def generate_sql(
    *,
    seed: int = 28,
    accounts_count: int = 220,
    orders_count: int = 2200,
    requests_count: int = 320,
    truncate: bool = False,
) -> str:
    if accounts_count < 200:
        raise ValueError("accounts_count must be >= 200 per DATA-SPEC.md")
    if orders_count < 2000:
        raise ValueError("orders_count must be >= 2000 per DATA-SPEC.md")
    if requests_count < 300:
        raise ValueError("requests_count must be >= 300 per DATA-SPEC.md")

    rng = random.Random(seed)
    company_names = _build_unique_company_names(rng, accounts_count)

    lines: list[str] = [
        f"-- Deterministic dataset for Capstone Day 28 (seed={seed})",
        "BEGIN;",
    ]
    if truncate:
        lines.append("TRUNCATE TABLE erp.credit_requests, erp.orders, crm.accounts;")

    accounts_meta: list[tuple[str, str]] = []
    account_rows: list[str] = []

    for i in range(accounts_count):
        acc_id = f"C-{1001 + i}"
        display_name = company_names[i]
        region = REGIONS[i % len(REGIONS)] if i < len(REGIONS) else rng.choice(REGIONS)
        segment = rng.choices(SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0]
        status = rng.choices(ACCOUNT_STATUSES, weights=ACCOUNT_STATUS_WEIGHTS, k=1)[0]

        cap_m = SEGMENT_CAPS[segment] // MILLION
        if segment == "sme":
            credit_m = rng.randint(5, cap_m // 10) * 10
        elif segment == "mid":
            credit_m = rng.randint(45, cap_m // 10) * 10
        else:
            credit_m = rng.randint(20, cap_m // 100) * 100
        credit_vnd = credit_m * MILLION

        ts = BASE_EPOCH + timedelta(minutes=rng.randint(0, 60 * 24 * 90))
        accounts_meta.append((acc_id, segment))
        account_rows.append(
            f"({_sql_str(acc_id)}, {_sql_str(display_name)}, {_sql_str(region)}, "
            f"{_sql_str(segment)}, {_sql_str(status)}, {credit_vnd}, {_sql_str(ts.isoformat())})"
        )

    lines.append(
        "INSERT INTO crm.accounts (id, display_name, region, segment, status, credit_vnd, updated_at) VALUES"
    )
    lines.append(",\n".join(account_rows))
    lines.append("ON CONFLICT (id) DO NOTHING;")

    order_rows: list[str] = []
    for j in range(orders_count):
        order_id = f"O-{10001 + j}"
        acc_id, segment = accounts_meta[j % accounts_count] if j < accounts_count else rng.choice(accounts_meta)
        status = rng.choices(ORDER_STATUSES, weights=ORDER_STATUS_WEIGHTS, k=1)[0]
        if segment == "sme":
            amount_vnd = rng.randint(5, 180) * MILLION
        elif segment == "mid":
            amount_vnd = rng.randint(20, 750) * MILLION
        else:
            amount_vnd = rng.randint(80, 3000) * MILLION
        ts = BASE_EPOCH + timedelta(minutes=rng.randint(0, 60 * 24 * 120))
        order_rows.append(
            f"({_sql_str(order_id)}, {_sql_str(acc_id)}, {amount_vnd}, "
            f"{_sql_str(status)}, {_sql_str(ts.isoformat())})"
        )

    lines.append(
        "INSERT INTO erp.orders (id, account_id, amount_vnd, status, updated_at) VALUES"
    )
    lines.append(",\n".join(order_rows))
    lines.append("ON CONFLICT (id) DO NOTHING;")

    req_rows: list[str] = []
    for k in range(requests_count):
        req_id = f"R-{10001 + k}"
        acc_id, segment = rng.choice(accounts_meta)
        status = rng.choices(REQUEST_STATUSES, weights=REQUEST_STATUS_WEIGHTS, k=1)[0]
        reason = rng.choice(CREDIT_REASONS)
        max_req_m = min(SEGMENT_CAPS[segment], 5_000 * MILLION) // MILLION
        min_req_m = 20 if segment == "sme" else (100 if segment == "mid" else 300)
        requested_vnd = rng.randint(min_req_m // 10, max_req_m // 10) * 10 * MILLION
        idem_key = f"seed-{seed}-req-{10001 + k}"
        ts = BASE_EPOCH + timedelta(minutes=rng.randint(0, 60 * 24 * 120))
        req_rows.append(
            f"({_sql_str(req_id)}, {_sql_str(acc_id)}, {requested_vnd}, {_sql_str(reason)}, "
            f"{_sql_str(status)}, {_sql_str(idem_key)}, {_sql_str(ts.isoformat())})"
        )

    lines.append(
        "INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key, updated_at) VALUES"
    )
    lines.append(",\n".join(req_rows))
    lines.append("ON CONFLICT (id) DO NOTHING;")
    lines.append("COMMIT;")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic SQL generator for Capstone Day 28")
    parser.add_argument("--seed", type=int, default=28)
    parser.add_argument("--accounts", type=int, default=220)
    parser.add_argument("--orders", type=int, default=2200)
    parser.add_argument("--requests", type=int, default=320)
    parser.add_argument("--truncate", action="store_true")
    parser.add_argument("--out", default="-", help="Output SQL path or '-' for stdout")
    parser.add_argument(
        "--verify-determinism",
        action="store_true",
        help="Generate twice in memory and verify identical SHA-256 bytes",
    )
    args = parser.parse_args()

    if args.verify_determinism:
        b1 = generate_sql(
            seed=args.seed,
            accounts_count=args.accounts,
            orders_count=args.orders,
            requests_count=args.requests,
            truncate=args.truncate,
        ).encode("utf-8")
        b2 = generate_sql(
            seed=args.seed,
            accounts_count=args.accounts,
            orders_count=args.orders,
            requests_count=args.requests,
            truncate=args.truncate,
        ).encode("utf-8")
        h1 = hashlib.sha256(b1).hexdigest()
        h2 = hashlib.sha256(b2).hexdigest()
        print(f"seed={args.seed} bytes={len(b1)} sha256_run1={h1}")
        print(f"seed={args.seed} bytes={len(b2)} sha256_run2={h2}")
        if h1 != h2 or b1 != b2:
            print("ERROR: non-deterministic output!", file=sys.stderr)
            return 1
        print("DETERMINISM OK: identical SHA-256 across runs")
        return 0

    sql = generate_sql(
        seed=args.seed,
        accounts_count=args.accounts,
        orders_count=args.orders,
        requests_count=args.requests,
        truncate=args.truncate,
    )
    if args.out == "-":
        sys.stdout.buffer.write(sql.encode("utf-8"))
    else:
        Path(args.out).write_bytes(sql.encode("utf-8"))
        print(f"Wrote {len(sql.encode('utf-8'))} bytes to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
