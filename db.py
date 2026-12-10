"""PostgreSQL repository for Arms Monitoring App."""
import os
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def get_connection():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing from the server environment/.env")
    return psycopg.connect(url, row_factory=dict_row)


def _read(cur, sql, params=()):
    cur.execute(sql, params)
    return pd.DataFrame(cur.fetchall())


def load_district_data(district_id):
    """Load licence, shop and ammunition transaction data within district RLS."""
    with get_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.district_id', %s, true)",
                    (str(district_id),),
                )
                master = _read(cur, """
                    SELECT
                        lh.license_uid AS "Licence UID",
                        lh.uin AS "UIN",
                        lh.application_name AS "Application Name",
                        lh.relation_name AS "Relation Name",
                        lh.police_station AS "Police Station",
                        lh.issuing_authority AS "Issuing Authority",
                        lh.licence_number_area_validity AS "Licence Number / Area Validity",
                        lh.licence_issue_date AS "Licence Issue Date",
                        lh.valid_from AS "Valid From",
                        lh.valid_up_to AS "Valid Up To",
                        lh.present_address AS "Present Address",
                        lh.contact_no AS "Contact No.",
                        lh.source_serial_no AS "S. No.",
                        COALESCE(w.weapon_numbers, '') AS "Weapon Number",
                        COALESCE(w.weapon_types, '') AS "Weapon",
                        COALESCE(lv.status, 'PENDING') AS "Physical Verification Status",
                        COALESCE(lv.comments, '') AS "Physical Verification Remarks",
                        COALESCE(lv.details, '{}'::jsonb) AS "Physical Verification Details"
                    FROM license_holders lh
                    LEFT JOIN LATERAL (
                        SELECT
                            string_agg(NULLIF(weapon_number, ''), ', ' ORDER BY weapon_uid) AS weapon_numbers,
                            string_agg(NULLIF(weapon_type, ''), ', ' ORDER BY weapon_uid) AS weapon_types
                        FROM weapons WHERE license_uid = lh.license_uid
                    ) w ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT status, comments, details
                        FROM license_verifications
                        WHERE license_uid = lh.license_uid
                        ORDER BY verified_at DESC, verification_uid DESC
                        LIMIT 1
                    ) lv ON TRUE
                    WHERE lh.district_id = %s
                    ORDER BY lh.application_name, lh.uin
                """, (str(district_id),))

                shops = _read(cur, """
                    SELECT
                        shop_uid AS "Shop UID",
                        source_shop_id AS "Shop ID",
                        shop_name AS "Shop Name",
                        address AS "Address",
                        police_station AS "Police Station",
                        shop_licence_no AS "Shop Licence No.",
                        valid_date AS "Valid Date",
                        owner_name AS "Owner Name",
                        owner_address AS "Owner Address",
                        mobile_no AS "Mobile No.",
                        district_id AS "District ID"
                    FROM arms_shops
                    WHERE district_id = %s
                    ORDER BY shop_name
                """, (str(district_id),))

                sales = _read(cur, """
                    SELECT
                        t.transaction_uid AS "Transaction UID",
                        t.source_transaction_id AS "Transaction ID",
                        t.source_shop_id AS "Shop ID",
                        COALESCE(s.shop_name, '') AS "Shop Name",
                        t.source_uin AS "UIN",
                        t.person_name AS "Name",
                        t.contact_no AS "Contact No.",
                        t.ammunition_type AS "Ammunition Type",
                        t.weapon_type AS "Weapon Type",
                        t.quantity AS "Quantity",
                        t.transaction_date AS "Date",
                        t.police_station AS "Thana",
                        t.address AS "Address",
                        t.district_id AS "District ID",
                        t.link_status AS "Link Status",
                        COALESCE(v.status, 'PENDING') AS "Verification Status",
                        COALESCE(v.observed_quantity, 0) AS "Observed Quantity",
                        COALESCE(v.comments, '') AS "Verification Remarks"
                    FROM transactions t
                    LEFT JOIN arms_shops s ON s.shop_uid = t.shop_uid
                    LEFT JOIN LATERAL (
                        SELECT status, observed_quantity, comments
                        FROM transaction_verifications
                        WHERE transaction_uid = t.transaction_uid
                        ORDER BY verified_at DESC, verification_uid DESC
                        LIMIT 1
                    ) v ON TRUE
                    WHERE t.district_id = %s
                      AND t.transaction_type = 'AMMUNITION_PURCHASE'
                    ORDER BY t.transaction_date DESC NULLS LAST, t.transaction_uid DESC
                """, (str(district_id),))

    if "Date" in sales:
        sales["Date"] = pd.to_datetime(sales["Date"], errors="coerce")
    if "Quantity" in sales:
        sales["Quantity"] = pd.to_numeric(sales["Quantity"], errors="coerce").fillna(0).astype(int)
    return master, shops, sales


def save_transaction_verification(district_id, transaction_uid, status,
                                  observed_quantity, comments):
    status = str(status).upper()
    if status not in {"PENDING", "VERIFIED", "DISCREPANCY", "INCONCLUSIVE"}:
        raise ValueError("Invalid transaction verification status.")
    quantity = int(observed_quantity)
    if quantity < 0:
        raise ValueError("Observed quantity cannot be negative.")

    with get_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.district_id', %s, true)",
                    (str(district_id),),
                )
                cur.execute("""
                    INSERT INTO transaction_verifications
                        (transaction_uid, status, observed_quantity, comments)
                    SELECT transaction_uid, %s, %s, %s
                    FROM transactions
                    WHERE transaction_uid = %s AND district_id = %s
                    RETURNING verification_uid
                """, (status, quantity, str(comments or ""),
                      int(transaction_uid), str(district_id)))
                result = cur.fetchone()
                if not result:
                    raise PermissionError("Transaction not found in selected district.")

                cur.execute("""
                    INSERT INTO audit_logs
                        (district_id, action, entity_type, entity_uid, after_data)
                    VALUES (%s, 'VERIFICATION_ADDED', 'TRANSACTION', %s,
                        jsonb_build_object('status', %s,
                            'observed_quantity', %s, 'comments', %s))
                """, (str(district_id), int(transaction_uid), status,
                      quantity, str(comments or "")))
                return result["verification_uid"]


def save_license_verification(district_id, license_uid, status, comments, details=None):
    status = str(status).upper()
    allowed = {"PENDING", "VERIFIED", "DISCREPANCY", "INCONCLUSIVE", "NOT_AVAILABLE"}
    if status not in allowed:
        raise ValueError("Invalid licence verification status.")
    details = details or {}
    if not isinstance(details, dict):
        raise ValueError("Verification details must be a dictionary.")

    with get_connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('app.district_id', %s, true)",
                    (str(district_id),),
                )
                cur.execute("""
                    INSERT INTO license_verifications
                        (license_uid, status, comments, details)
                    SELECT license_uid, %s, %s, %s
                    FROM license_holders
                    WHERE license_uid = %s AND district_id = %s
                    RETURNING verification_uid
                """, (status, str(comments or ""), Jsonb(details),
                      int(license_uid), str(district_id)))
                result = cur.fetchone()
                if not result:
                    raise PermissionError("Licence holder not found in selected district.")

                cur.execute("""
                    INSERT INTO audit_logs
                        (district_id, action, entity_type, entity_uid, after_data)
                    VALUES (%s, 'VERIFICATION_ADDED', 'LICENCE', %s,
                        jsonb_build_object('status', %s,
                            'comments', %s, 'details', %s::jsonb))
                """, (str(district_id), int(license_uid), status,
                      str(comments or ""), Jsonb(details)))
                return result["verification_uid"]
