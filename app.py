from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from db import (
    load_district_data,
    save_license_verification,
    save_transaction_verification,
)

APP_DIR = Path(__file__).parent

st.set_page_config(
    page_title="Arms Monitoring App",
    page_icon="🛡️",
    layout="wide",
)

# ---------------- Authentication ----------------
def verify_password(password: str, user_record: dict) -> bool:
    plain = user_record.get("password")
    if plain is not None:
        return hmac.compare_digest(str(password), str(plain))
    stored = str(user_record.get("password_hash", ""))
    try:
        algo, rounds, salt_hex, digest_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds)
        ).hex()
        return hmac.compare_digest(actual, digest_hex)
    except Exception:
        return False


# Temporary demo login retained as requested. Do not use these credentials
# for real operational records or a public production deployment.
DISTRICT_USERS = [
    {
        "username": "demo_user",
        "password": "admin123",
        "district_id": "SHAHJAHANPUR-DEMO",
        "district_name": "Shahjahanpur (Demo)",
        "type": "district_user",
        "active": True,
        "permissions": [
            "view_dashboard", "search_arms", "view_sales", "verify_sales"
        ],
    },
    {
        "username": "demo_other_district",
        "password": "admin123",
        "district_id": "OTHER-DISTRICT-EMPTY",
        "district_name": "Other District (Empty Demo)",
        "type": "district_user",
        "active": True,
        "permissions": ["view_dashboard", "search_arms", "view_sales"],
    },
]


def get_admin_users():
    try:
        records = json.loads(
            (APP_DIR / "district_admins.json").read_text(encoding="utf-8")
        )
        if not isinstance(records, list):
            return []
        return [
            {
                **record,
                "type": "district_admin",
                "permissions": [
                    "view_dashboard", "search_arms", "view_sales",
                    "verify_sales", "demo_admin",
                ],
            }
            for record in records
            if isinstance(record, dict)
        ]
    except (OSError, json.JSONDecodeError):
        return []


def login_screen():
    st.title("🛡️ Arms Monitoring App")
    st.caption("District workspace · PostgreSQL connected")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login", use_container_width=True)

    if submitted:
        users = DISTRICT_USERS + get_admin_users()
        match = next(
            (
                item for item in users
                if str(item.get("username", "")) == username
                and bool(item.get("active", True))
            ),
            None,
        )
        if match and verify_password(password, match):
            st.session_state["auth"] = {
                "username": str(match["username"]),
                "district_id": str(match["district_id"]),
                "district_name": str(
                    match.get("district_name", match["district_id"])
                ),
                "role": str(match.get("type", "district_user")),
                "permissions": list(match.get("permissions", [])),
            }
            st.rerun()
        st.error("Invalid username or password.")


if "auth" not in st.session_state:
    login_screen()
    st.stop()

user = st.session_state["auth"]
district_id = str(user["district_id"])

# ---------------- PostgreSQL data ----------------
try:
    master, shops, sales = load_district_data(district_id)
except Exception as exc:
    st.error(f"Unable to load district data from PostgreSQL: {exc}")
    st.stop()

for frame in (master, sales):
    if "UIN" in frame:
        frame["UIN"] = frame["UIN"].fillna("").astype(str).str.strip()

if "Date" in sales:
    sales["Date"] = pd.to_datetime(sales["Date"], errors="coerce")
if "Quantity" in sales:
    sales["Quantity"] = pd.to_numeric(
        sales["Quantity"], errors="coerce"
    ).fillna(0).astype(int)

# Only navigation and current selections are kept in Streamlit session state.
# Verification records themselves are always read from/written to PostgreSQL.
st.session_state.setdefault("selected_uin", "")
st.session_state.setdefault("selected_txn", "")
st.session_state.setdefault("focus_shop_id", "")

# ---------------- Sidebar and filters ----------------
st.sidebar.title("Arms Monitoring")
st.sidebar.caption("PostgreSQL · District-scoped data")
st.sidebar.write(f"**User:** {user['username']}")
st.sidebar.write(f"**District:** {user['district_name']}")
st.sidebar.write(f"**Role:** {user['role'].replace('_', ' ').title()}")

if st.sidebar.button("Logout", use_container_width=True):
    st.session_state.clear()
    st.rerun()

st.sidebar.divider()
st.sidebar.subheader("Common filters")

thana_values = sorted(
    set(master.get("Police Station", pd.Series(dtype=str)).fillna("").astype(str))
    | set(sales.get("Thana", pd.Series(dtype=str)).fillna("").astype(str))
)
thana_values = [value for value in thana_values if value.strip()]
selected_thanas = st.sidebar.multiselect(
    "थाना", thana_values, default=thana_values, key="global_thanas"
)

if "Date" in sales and sales["Date"].notna().any():
    valid_dates = sales["Date"].dropna()
    min_date, max_date = valid_dates.min().date(), valid_dates.max().date()
    selected_dates = st.sidebar.date_input(
        "Sale date range",
        value=(min_date, max_date),
        min_value=min_date,
        max_value=max_date,
        key="global_dates",
    )
else:
    selected_dates = ()

master_filtered = master.copy()
if "Police Station" in master_filtered:
    master_filtered = master_filtered[
        master_filtered["Police Station"].astype(str).isin(selected_thanas)
    ]

sales_filtered = sales.copy()
if "Thana" in sales_filtered:
    sales_filtered = sales_filtered[
        sales_filtered["Thana"].astype(str).isin(selected_thanas)
    ]
if (
    isinstance(selected_dates, (tuple, list))
    and len(selected_dates) == 2
    and "Date" in sales_filtered
):
    sales_filtered = sales_filtered[
        sales_filtered["Date"].dt.date.between(
            selected_dates[0], selected_dates[1]
        )
    ]


# ---------------- Helpers ----------------
def txn_status(row: pd.Series) -> str:
    value = str(row.get("Verification Status", "PENDING")).upper()
    return {
        "PENDING": "Pending",
        "VERIFIED": "Verified",
        "DISCREPANCY": "Discrepancy",
        "INCONCLUSIVE": "Inconclusive",
    }.get(value, "Pending")


def physical_details(row: pd.Series) -> dict:
    value = row.get("Physical Verification Details", {})
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def licence_purchase_state(uin: str, frame: pd.DataFrame):
    tx = frame[frame["UIN"].astype(str) == str(uin)] if len(frame) else frame
    total = len(tx)
    verified = sum(txn_status(row) == "Verified" for _, row in tx.iterrows())
    if total == 0:
        return "No purchase", 0, 0
    if verified == total:
        return "Purchase verified", total, verified
    return "Purchase not verified", total, verified


def show_status(label: str):
    colors = {
        "No purchase": "#2563eb",
        "Purchase not verified": "#dc2626",
        "Purchase verified": "#16a34a",
    }
    color = colors.get(label, "#64748b")
    st.markdown(
        f'<span style="background:{color};color:white;padding:5px 11px;'
        f'border-radius:14px;font-weight:600">{label}</span>',
        unsafe_allow_html=True,
    )


def show_selected_licence(uin: str):
    rows = master[master["UIN"].astype(str) == str(uin)]
    if rows.empty:
        st.warning("Licence record not found in this district.")
        return

    row = rows.iloc[0]
    status, purchases, verified = licence_purchase_state(uin, sales_filtered)
    st.subheader("Licence holder / weapon details")
    show_status(status)
    st.caption(
        f"Purchases in selected date range: {purchases} · "
        f"Verified transactions: {verified}"
    )

    c1, c2, c3 = st.columns(3)
    c1.metric("UIN", row.get("UIN", "—"))
    c2.metric("Licence holder", row.get("Application Name", "—"))
    c3.metric("Police station", row.get("Police Station", "—"))

    fields = [
        "Relation Name", "Issuing Authority",
        "Licence Number / Area Validity", "Licence Issue Date",
        "Valid From", "Valid Up To", "Present Address",
        "Weapon Number", "Weapon", "Contact No.",
    ]
    st.dataframe(
        pd.DataFrame(
            [{"Field": field, "Value": row.get(field, "—")} for field in fields]
        ),
        use_container_width=True,
        hide_index=True,
    )

    details = physical_details(row)
    physical_status = str(
        row.get("Physical Verification Status", "PENDING")
    ).upper()
    physical_label = {
        "PENDING": "Pending",
        "VERIFIED": "Verified",
        "DISCREPANCY": "Discrepancy",
        "INCONCLUSIVE": "Inconclusive",
        "NOT_AVAILABLE": "Not available",
    }.get(physical_status, "Pending")

    st.markdown("#### Physical verification details")
    a, b, c = st.columns(3)
    a.write(f"**Status:** {physical_label}")
    b.write(f"**Alternate mobile:** {details.get('alternate_mobile', '—')}")
    c.write(f"**YAKSH ID:** {details.get('yaksh_id', '—')}")
    st.write(f"**Occupation:** {details.get('occupation', '—')}")
    st.write(
        f"**Remarks:** {row.get('Physical Verification Remarks', '—') or '—'}"
    )

    if st.button(
        "Open physical verification report",
        type="primary",
        key=f"open_physical_{uin}",
    ):
        st.session_state["selected_uin"] = str(uin)
        st.session_state["page"] = "Physical Verification"
        st.rerun()

    purchases_df = sales_filtered[
        sales_filtered["UIN"].astype(str) == str(uin)
    ].copy()
    st.markdown("#### Ammunition purchase history in selected date range")
    if len(purchases_df):
        purchases_df["Verification Status"] = purchases_df.apply(
            txn_status, axis=1
        )
        st.dataframe(
            purchases_df.drop(columns=["District ID"], errors="ignore"),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No purchase found in the selected date range.")


# ---------------- Navigation ----------------
st.title("जिला शस्त्र निगरानी डैशबोर्ड")
st.caption(
    f"District workspace: {user['district_name']} · "
    "District-scoped PostgreSQL data"
)

nav_options = [
    "Overview", "Arms Search", "Shops", "Ammunition Sales",
    "Transaction Verification", "Licence Details", "Physical Verification",
]
if user["role"] == "district_admin":
    nav_options.append("Demo Data QA")

current_page = st.radio(
    "Navigation", nav_options, horizontal=True,
    key="page", label_visibility="collapsed",
)

# ---------------- Overview ----------------
if current_page == "Overview":
    data = sales_filtered.copy()
    if len(data):
        data["Verification Status"] = data.apply(txn_status, axis=1)
        data["Is Verified"] = data["Verification Status"].eq("Verified")

    verified_count = int(data["Is Verified"].sum()) if len(data) else 0
    pending_count = len(data) - verified_count
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total sale records", f"{len(data):,}")
    k2.metric("Verified records", f"{verified_count:,}")
    k3.metric("Pending / other", f"{pending_count:,}")
    k4.metric("Arms licence records", f"{len(master_filtered):,}")

    if len(data):
        left, right = st.columns(2)
        with left:
            st.subheader("Thana-wise sale verification")
            summary = data.groupby("Thana", dropna=False).agg(
                Total=("Transaction ID", "count")
            ).reset_index()
            verified = data[data["Is Verified"]].groupby("Thana").size()
            summary["Verified"] = summary["Thana"].map(verified).fillna(0).astype(int)
            summary["Pending / other"] = summary["Total"] - summary["Verified"]
            st.plotly_chart(
                px.bar(summary, x="Thana", y=["Verified", "Pending / other"],
                       barmode="group"),
                use_container_width=True,
            )
            st.dataframe(summary, use_container_width=True, hide_index=True)

        with right:
            st.subheader("Shop-wise sale verification")
            summary = data.groupby("Shop Name", dropna=False).agg(
                Total=("Transaction ID", "count")
            ).reset_index()
            verified = data[data["Is Verified"]].groupby("Shop Name").size()
            summary["Verified"] = summary["Shop Name"].map(verified).fillna(0).astype(int)
            summary["Pending / other"] = summary["Total"] - summary["Verified"]
            st.plotly_chart(
                px.bar(summary, x="Shop Name", y=["Verified", "Pending / other"],
                       barmode="group"),
                use_container_width=True,
            )
            st.dataframe(summary, use_container_width=True, hide_index=True)

        st.subheader("Transaction list")
        columns = [
            "Transaction ID", "Date", "Thana", "Shop Name", "UIN",
            "Name", "Contact No.", "Ammunition Type", "Quantity",
            "Verification Status",
        ]
        st.dataframe(
            data[[column for column in columns if column in data]],
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No transactions match the selected filters.")

# ---------------- Arms search ----------------
elif current_page == "Arms Search":
    st.subheader("शस्त्र लाइसेंस खोज")
    query = st.text_input(
        "Search UIN / name / mobile / weapon no. / thana / address"
    )
    view = master_filtered.copy()
    search_columns = [
        "UIN", "Application Name", "Relation Name", "Police Station",
        "Present Address", "Weapon Number", "Weapon",
        "Licence Number / Area Validity", "Contact No.",
    ]
    if query.strip():
        mask = pd.Series(False, index=view.index)
        for column in search_columns:
            if column in view:
                mask |= view[column].astype(str).str.contains(
                    query.strip(), case=False, na=False, regex=False
                )
        view = view[mask]

    if len(view):
        states = view["UIN"].astype(str).apply(
            lambda value: licence_purchase_state(value, sales_filtered)
        )
        view["Purchase status"] = states.apply(lambda value: value[0])
        view["Purchases in range"] = states.apply(lambda value: value[1])
        columns = [
            "UIN", "Application Name", "Relation Name", "Police Station",
            "Licence Number / Area Validity", "Valid Up To", "Present Address",
            "Weapon Number", "Weapon", "Contact No.", "Purchase status",
            "Purchases in range",
        ]
        visible = [column for column in columns if column in view]
        selected = st.dataframe(
            view[visible], use_container_width=True, hide_index=True,
            on_select="rerun", selection_mode="single-row",
            key="arms_search_table",
        )
        if selected.selection.rows:
            st.session_state["selected_uin"] = str(
                view.iloc[selected.selection.rows[0]]["UIN"]
            )
        if st.button(
            "Open selected licence details",
            disabled=not st.session_state.get("selected_uin"),
            type="primary",
        ):
            st.session_state["page"] = "Licence Details"
            st.rerun()
        st.download_button(
            "Download search results CSV",
            view[visible].to_csv(index=False).encode("utf-8-sig"),
            "arms_search.csv", "text/csv",
        )
    else:
        st.info("No matching licence records.")

# ---------------- Shops ----------------
elif current_page == "Shops":
    st.subheader("Arms shops")
    view = shops.copy()
    if selected_thanas and "Police Station" in view:
        view = view[view["Police Station"].astype(str).isin(selected_thanas)]
    if len(view):
        counts = sales_filtered.groupby("Shop ID").size()
        view["Total transactions"] = (
            view["Shop ID"].astype(str).map(counts).fillna(0).astype(int)
        )
        selected = st.dataframe(
            view.drop(columns=["District ID"], errors="ignore"),
            use_container_width=True, hide_index=True,
            on_select="rerun", selection_mode="single-row",
            key="shop_master_table",
        )
        if selected.selection.rows:
            st.session_state["focus_shop_id"] = str(
                view.iloc[selected.selection.rows[0]]["Shop ID"]
            )
        shop_id = st.session_state.get("focus_shop_id", "")
        if shop_id:
            shop_tx = sales_filtered[
                sales_filtered["Shop ID"].astype(str) == str(shop_id)
            ].copy()
            if len(shop_tx):
                shop_tx["Verification Status"] = shop_tx.apply(txn_status, axis=1)
                st.dataframe(
                    shop_tx.drop(columns=["District ID"], errors="ignore"),
                    use_container_width=True, hide_index=True,
                )
    else:
        st.info("No shops match the current district / thana filter.")

# ---------------- Ammunition sales ----------------
elif current_page == "Ammunition Sales":
    st.subheader("Ammunition sale records")
    if len(sales_filtered):
        view = sales_filtered.copy()
        types = sorted(view["Ammunition Type"].dropna().astype(str).unique())
        selected_types = st.multiselect(
            "Ammunition category", types, default=types
        )
        view = view[view["Ammunition Type"].astype(str).isin(selected_types)]
        view["Verification Status"] = view.apply(txn_status, axis=1)
        st.dataframe(
            view.drop(columns=["District ID"], errors="ignore"),
            use_container_width=True, hide_index=True,
        )
        st.metric("Filtered ammunition quantity", int(view["Quantity"].sum()))
        st.download_button(
            "Download filtered sales CSV",
            view.drop(columns=["District ID"], errors="ignore")
                .to_csv(index=False).encode("utf-8-sig"),
            "ammunition_sales.csv", "text/csv",
        )
    else:
        st.info("No sales records in this district / date range.")

# ---------------- Transaction verification ----------------
elif current_page == "Transaction Verification":
    st.subheader("Transaction verification")
    st.caption("Select in order: Thana → Arms shop → transaction.")
    col1, col2 = st.columns(2)
    with col1:
        thanas = sorted(sales_filtered["Thana"].dropna().astype(str).unique())
        thana = st.selectbox("1. थाना चुनें", thanas) if thanas else None
    with col2:
        shops_for_thana = sorted(
            sales_filtered.loc[
                sales_filtered["Thana"].astype(str) == thana, "Shop Name"
            ].dropna().astype(str).unique()
        ) if thana else []
        shop = st.selectbox("2. दुकान चुनें", shops_for_thana) if shops_for_thana else None

    tx = sales_filtered[
        (sales_filtered["Thana"].astype(str) == thana)
        & (sales_filtered["Shop Name"].astype(str) == shop)
    ].copy() if thana and shop else sales_filtered.iloc[0:0].copy()

    if len(tx):
        tx["Verification Status"] = tx.apply(txn_status, axis=1)
        tx["Mobile"] = tx["Contact No."].astype(str)
        query = st.text_input(
            "3. Search transaction: UIN / name / mobile / transaction ID"
        )
        if query.strip():
            mask = pd.Series(False, index=tx.index)
            for column in ["Transaction ID", "UIN", "Name", "Mobile"]:
                mask |= tx[column].astype(str).str.contains(
                    query.strip(), case=False, na=False, regex=False
                )
            tx = tx[mask]

        selected = st.dataframe(
            tx[[
                col for col in [
                    "Transaction ID", "Date", "UIN", "Name", "Mobile",
                    "Ammunition Type", "Quantity", "Verification Status",
                ] if col in tx
            ]],
            use_container_width=True, hide_index=True,
            on_select="rerun", selection_mode="single-row",
            key="verify_tx_table",
        )
        if selected.selection.rows:
            st.session_state["selected_txn"] = str(
                tx.iloc[selected.selection.rows[0]]["Transaction ID"]
            )

        selected_id = st.session_state.get("selected_txn", "")
        if selected_id and selected_id in tx["Transaction ID"].astype(str).values:
            row = tx[tx["Transaction ID"].astype(str) == selected_id].iloc[0]
            st.markdown("#### Selected transaction details")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Transaction ID", row.get("Transaction ID", "—"))
            c2.metric("UIN", row.get("UIN", "—"))
            c3.metric("Licence holder", row.get("Name", "—"))
            c4.metric("Quantity", row.get("Quantity", "—"))

            status_options = ["Pending", "Verified", "Discrepancy", "Inconclusive"]
            current = txn_status(row)
            with st.form("transaction_verification_form"):
                status = st.selectbox(
                    "Verification status", status_options,
                    index=status_options.index(current),
                )
                observed = st.number_input(
                    "Quantity observed on physical licence / register",
                    min_value=0, step=1,
                    value=int(row.get("Observed Quantity", 0) or 0),
                )
                remarks = st.text_area(
                    "Verification remarks",
                    value=str(row.get("Verification Remarks", "") or ""),
                )
                save = st.form_submit_button("Save transaction verification")

            if save:
                try:
                    save_transaction_verification(
                        district_id=district_id,
                        transaction_uid=int(row["Transaction UID"]),
                        status=status.upper(),
                        observed_quantity=int(observed),
                        comments=remarks,
                    )
                    st.success("Verification saved permanently in PostgreSQL.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Unable to save verification: {exc}")

            if st.button("Open licence details", key="txn_to_licence"):
                st.session_state["selected_uin"] = str(row.get("UIN", ""))
                st.session_state["page"] = "Licence Details"
                st.rerun()
    else:
        st.info("Choose a thana and shop with transactions, or adjust the date filter.")

# ---------------- Licence details ----------------
elif current_page == "Licence Details":
    st.subheader("Licence details")
    uin = st.session_state.get("selected_uin", "")
    if not uin:
        options = sorted(master_filtered["UIN"].astype(str).unique())
        uin = st.selectbox("Select UIN", options) if options else None
    if uin:
        show_selected_licence(uin)

# ---------------- Physical verification ----------------
elif current_page == "Physical Verification":
    st.subheader("Physical verification report")
    uin = st.session_state.get("selected_uin", "")
    if not uin:
        options = sorted(master_filtered["UIN"].astype(str).unique())
        uin = st.selectbox("Select UIN", options) if options else None

    rows = master[master["UIN"].astype(str) == str(uin)] if uin else master.iloc[0:0]
    if len(rows):
        row = rows.iloc[0]
        st.write(
            f"**UIN:** {uin} · **Name:** {row.get('Application Name', '—')} "
            f"· **Thana:** {row.get('Police Station', '—')}"
        )
        old = physical_details(row)
        db_status = str(row.get("Physical Verification Status", "PENDING")).upper()
        status_map = {
            "PENDING": "Pending",
            "VERIFIED": "Verified",
            "DISCREPANCY": "Discrepancy",
            "INCONCLUSIVE": "Pending",
            "NOT_AVAILABLE": "Not available",
        }
        options = ["Pending", "Verified", "Discrepancy", "Not available"]
        current = status_map.get(db_status, "Pending")

        with st.form("physical_report_form"):
            status = st.selectbox(
                "Physical verification result", options,
                index=options.index(current),
            )
            alternate_mobile = st.text_input(
                "Alternate mobile number",
                value=str(old.get("alternate_mobile", "")),
            )
            yaksh_id = st.text_input(
                "YAKSH ID", value=str(old.get("yaksh_id", ""))
            )
            occupation = st.text_input(
                "Occupation", value=str(old.get("occupation", ""))
            )
            remarks = st.text_area(
                "Physical verification remarks",
                value=str(row.get("Physical Verification Remarks", "") or ""),
            )
            save_report = st.form_submit_button("Save physical verification report")

        if save_report:
            details = {
                "alternate_mobile": alternate_mobile,
                "yaksh_id": yaksh_id,
                "occupation": occupation,
            }
            status_value = {
                "Pending": "PENDING",
                "Verified": "VERIFIED",
                "Discrepancy": "DISCREPANCY",
                "Not available": "NOT_AVAILABLE",
            }[status]
            try:
                save_license_verification(
                    district_id=district_id,
                    license_uid=int(row["Licence UID"]),
                    status=status_value,
                    comments=remarks,
                    details=details,
                )
                st.success("Physical verification saved permanently in PostgreSQL.")
                st.rerun()
            except Exception as exc:
                st.error(f"Unable to save verification: {exc}")

        if st.button("Back to licence details"):
            st.session_state["page"] = "Licence Details"
            st.rerun()
    else:
        st.info("Select a valid UIN from Licence Details or Arms Search first.")

# ---------------- Admin QA ----------------
elif current_page == "Demo Data QA":
    st.subheader("District database summary")
    summary = pd.DataFrame(
        [
            ["Database", "PostgreSQL"],
            ["Licence holders", len(master)],
            ["Shops", len(shops)],
            ["Ammunition transactions", len(sales)],
            ["District ID", district_id],
            ["User role", user["role"]],
        ],
        columns=["Check", "Result"],
    )
    st.dataframe(summary, use_container_width=True, hide_index=True)
