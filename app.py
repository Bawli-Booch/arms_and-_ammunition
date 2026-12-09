from __future__ import annotations
import hashlib, hmac, io, json
from pathlib import Path
import pandas as pd
import streamlit as st
import plotly.express as px

APP_DIR = Path(__file__).parent
DATA_PATH = APP_DIR / "data" / "demo_data.xlsx"
st.set_page_config(page_title="Arms Monitoring | Demo", page_icon="🛡️", layout="wide")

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
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(rounds)).hex()
        return hmac.compare_digest(actual, digest_hex)
    except Exception:
        return False

# Synthetic demonstration accounts only. Never use plaintext passwords in production.
DISTRICT_USERS = [
    {"username": "demo_user", "password": "admin123", "district_id": "SHAHJAHANPUR-DEMO", "district_name": "Shahjahanpur (Demo)", "type": "district_user", "active": True, "permissions": ["view_dashboard", "search_arms", "view_sales", "verify_sales"]},
    {"username": "demo_other_district", "password": "admin123", "district_id": "OTHER-DISTRICT-EMPTY", "district_name": "Other District (Empty Demo)", "type": "district_user", "active": True, "permissions": ["view_dashboard", "search_arms", "view_sales"]},
]

def get_admin_users():
    try:
        records = json.loads((APP_DIR / "district_admins.json").read_text(encoding="utf-8"))
        if not isinstance(records, list):
            return []
        return [{**r, "type": "district_admin", "permissions": ["view_dashboard", "search_arms", "view_sales", "verify_sales", "demo_admin"]} for r in records if isinstance(r, dict)]
    except (OSError, json.JSONDecodeError):
        return []

def login_screen():
    st.title("🛡️ Arms Monitoring App")
    st.caption("DEMO ENVIRONMENT · Synthetic data only · Not for operational decisions")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Login", use_container_width=True)
    if submitted:
        users = DISTRICT_USERS + get_admin_users()
        match = next((u for u in users if str(u.get("username", "")) == username and bool(u.get("active", True))), None)
        if match and verify_password(password, match):
            st.session_state["auth"] = {"username": str(match["username"]), "district_id": str(match["district_id"]), "district_name": str(match.get("district_name", match["district_id"])), "role": str(match.get("type", "district_user")), "permissions": list(match.get("permissions", []))}
            st.rerun()
        st.error("Invalid username or password.")

if "auth" not in st.session_state:
    login_screen()
    st.stop()
user = st.session_state["auth"]
if not DATA_PATH.exists():
    st.error("Demo workbook is missing. Expected data/demo_data.xlsx. Upload the workbook to the data/ folder in GitHub.")
    st.stop()

@st.cache_data
def load_demo_data(file_bytes: bytes):
    xls = pd.ExcelFile(io.BytesIO(file_bytes))
    required = {"Arms Master", "Shop Master", "Sales"}
    if not required.issubset(set(xls.sheet_names)):
        raise ValueError(f"Workbook must contain sheets: {', '.join(sorted(required))}")
    master = pd.read_excel(xls, "Arms Master", dtype=str).fillna("")
    shops = pd.read_excel(xls, "Shop Master", dtype=str).fillna("")
    sales = pd.read_excel(xls, "Sales", dtype=str).fillna("")
    for frame, col in [(master, "UIN"), (sales, "UIN")]:
        if col in frame:
            frame[col] = frame[col].astype(str).str.strip()
    sales["Quantity"] = pd.to_numeric(sales.get("Quantity", 0), errors="coerce").fillna(0).astype(int)
    sales["Date"] = pd.to_datetime(sales.get("Date"), errors="coerce")
    return master, shops, sales

try:
    master_all, shops_all, sales_all = load_demo_data(DATA_PATH.read_bytes())
except Exception as exc:
    st.error(f"Unable to load demo data: {exc}")
    st.stop()

# Enforce district scope before filtering, searching, charts, or exports.
district_id = user["district_id"]
master = master_all.loc[master_all["District ID"].astype(str) == district_id].copy()
shops = shops_all.loc[shops_all["District ID"].astype(str) == district_id].copy()
sales = sales_all.loc[sales_all["District ID"].astype(str) == district_id].copy()

# Demo verification and physical verification records are session-only.
st.session_state.setdefault("demo_verifications", {})
st.session_state.setdefault("physical_reports", {})
st.session_state.setdefault("selected_uin", "")
st.session_state.setdefault("selected_txn", "")
st.session_state.setdefault("focus_thana", "All")
st.session_state.setdefault("focus_shop", "All")
st.session_state.setdefault("page", "Overview")

# Sidebar and common filters
st.sidebar.title("Arms Monitoring")
st.sidebar.caption("DEMO · Synthetic data only")
st.sidebar.write(f"**User:** {user['username']}")
st.sidebar.write(f"**District:** {user['district_name']}")
st.sidebar.write(f"**Role:** {user['role'].replace('_', ' ').title()}")
if st.sidebar.button("Logout", use_container_width=True):
    st.session_state.clear()
    st.rerun()
st.sidebar.divider()
st.sidebar.warning("Public demo: synthetic records only. Never upload real licence-holder, Aadhaar, contact, address, or evidence data.")
st.sidebar.subheader("Common filters")
thana_options = sorted(set(master.get("Police Station", pd.Series(dtype=str)).astype(str)) | set(sales.get("Thana", pd.Series(dtype=str)).astype(str)))
thana_options = [x for x in thana_options if x.strip()]
selected_thanas = st.sidebar.multiselect("थाना", thana_options, default=thana_options, key="global_thanas")
valid_dates = sales["Date"].dropna() if "Date" in sales else pd.Series(dtype="datetime64[ns]")
if len(valid_dates):
    dmin, dmax = valid_dates.min().date(), valid_dates.max().date()
    selected_dates = st.sidebar.date_input("Sale date range", value=(dmin, dmax), min_value=dmin, max_value=dmax, key="global_dates")
else:
    selected_dates = ()

fm = master[master.get("Police Station", pd.Series(index=master.index, dtype=str)).astype(str).isin(selected_thanas)].copy() if len(master) else master.copy()
sales_filtered = sales[sales.get("Thana", pd.Series(index=sales.index, dtype=str)).astype(str).isin(selected_thanas)].copy() if len(sales) else sales.copy()
if isinstance(selected_dates, (tuple, list)) and len(selected_dates) == 2 and "Date" in sales_filtered:
    sales_filtered = sales_filtered[sales_filtered["Date"].dt.date.between(selected_dates[0], selected_dates[1])]

# Verification status is transaction-based. Physical status for a licence is derived from purchases in date range.
def txn_status(txn_id: str) -> str:
    return st.session_state["demo_verifications"].get(str(txn_id), {}).get("status", "Pending")

def licence_purchase_state(uin: str, in_range_sales: pd.DataFrame) -> tuple[str, int, int]:
    tx = in_range_sales[in_range_sales["UIN"].astype(str) == str(uin)] if len(in_range_sales) else in_range_sales
    total = len(tx)
    verified = sum(txn_status(t) == "Verified" for t in tx.get("Transaction ID", pd.Series(dtype=str)).astype(str))
    if total == 0:
        return "No purchase", 0, 0
    if verified == total:
        return "Purchase verified", total, verified
    return "Purchase not verified", total, verified

def status_color(label: str) -> str:
    return {"No purchase": "#2563eb", "Purchase not verified": "#dc2626", "Purchase verified": "#16a34a"}.get(label, "#64748b")

def show_status(label: str):
    color = status_color(label)
    st.markdown(f'<span style="background:{color};color:white;padding:5px 11px;border-radius:14px;font-weight:600">{label}</span>', unsafe_allow_html=True)

def show_selected_licence(uin: str):
    rowdf = master[master["UIN"].astype(str) == str(uin)]
    if rowdf.empty:
        st.warning("Licence record not found in this district.")
        return
    r = rowdf.iloc[0]
    status, purchases, verified = licence_purchase_state(uin, sales_filtered)
    st.subheader("Licence holder / weapon details")
    show_status(status)
    st.caption(f"Purchases in selected date range: {purchases} · Verified transactions: {verified}")
    c1, c2, c3 = st.columns(3)
    c1.metric("UIN", r.get("UIN", "—"))
    c2.metric("Licence holder", r.get("Application Name", "—"))
    c3.metric("Police station", r.get("Police Station", "—"))
    fields = ["Relation Name", "Issuing Authority", "Licence Number / Area Validity", "Licence Issue Date", "Valid From", "Valid Up To", "Present Address", "Weapon Number", "Weapon", "Contact No."]
    detail = pd.DataFrame([{"Field": f, "Value": r.get(f, "—")} for f in fields if f in r.index])
    st.dataframe(detail, use_container_width=True, hide_index=True)
    # User-added fields are shown from the saved physical verification report, if present.
    report = st.session_state["physical_reports"].get(str(uin), {})
    st.markdown("#### Added details / physical verification report")
    if report:
        a, b, c = st.columns(3)
        a.write(f"**Physical verification:** {report.get('physical_status', '—')}")
        b.write(f"**Alternate mobile:** {report.get('alternate_mobile', '—')}")
        c.write(f"**YAKSH ID:** {report.get('yaksh_id', '—')}")
        st.write(f"**Occupation:** {report.get('occupation', '—')}")
        st.write(f"**Remarks:** {report.get('remarks', '—')}")
        st.write(f"**Photo filename:** {report.get('photo_filename', 'Not attached')}")
        if report.get("photo_bytes"):
            st.image(report["photo_bytes"], caption="Physical verification photo (session only)", width=260)
    else:
        st.info("No user-added physical verification details recorded in this session.")
    if st.button("Open physical verification report", type="primary", key=f"open_phys_{uin}"):
        st.session_state["page"] = "Physical Verification"
        st.session_state["selected_uin"] = str(uin)
        st.rerun()
    purchases_df = sales_filtered[sales_filtered["UIN"].astype(str) == str(uin)].copy()
    st.markdown("#### Ammunition purchase history in selected date range")
    if len(purchases_df):
        purchases_df["Verification Status"] = purchases_df["Transaction ID"].astype(str).map(txn_status)
        st.dataframe(purchases_df.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True)
    else:
        st.info("No purchase found in the selected date range.")

# Header and navigation
st.title("जिला शस्त्र निगरानी डैशबोर्ड")
st.caption(f"District workspace: {user['district_name']} · District-scoped demo data")
nav_options = ["Overview", "Arms Search", "Shops", "Ammunition Sales", "Transaction Verification", "Licence Details", "Physical Verification"]
if user["role"] == "district_admin":
    nav_options.append("Demo Data QA")
current_page = st.radio("Navigation", nav_options, horizontal=True, key="page", label_visibility="collapsed")

# ---------------- Overview ----------------
if current_page == "Overview":
    all_tx = sales_filtered.copy()
    if len(all_tx):
        all_tx["Verification Status"] = all_tx["Transaction ID"].astype(str).map(txn_status)
        all_tx["Is Verified"] = all_tx["Verification Status"].eq("Verified")
    verified_count = int(all_tx["Is Verified"].sum()) if len(all_tx) else 0
    pending_count = int(len(all_tx) - verified_count)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total sale records", f"{len(all_tx):,}")
    k2.metric("Verified records", f"{verified_count:,}")
    k3.metric("Pending / other", f"{pending_count:,}")
    k4.metric("Arms licence records", f"{len(fm):,}")
    st.caption("Chart point selection and table row selection open the corresponding filtered transaction or licence list.")

    def summary_table(frame, group_col, group_title):
        if frame.empty:
            return pd.DataFrame(columns=[group_title, "Total sale records", "Verified", "Pending verification"])
        out = frame.groupby(group_col, dropna=False).agg(**{"Total sale records": ("Transaction ID", "count")}).reset_index().rename(columns={group_col: group_title})
        verified = frame[frame["Verification Status"] == "Verified"].groupby(group_col).size()
        out["Verified"] = out[group_title].map(verified).fillna(0).astype(int)
        out["Pending verification"] = out["Total sale records"] - out["Verified"]
        return out.sort_values("Total sale records", ascending=False)

    thana_summary = summary_table(all_tx, "Thana", "Thana") if len(all_tx) else pd.DataFrame()
    shop_summary = summary_table(all_tx, "Shop Name", "Shop") if len(all_tx) else pd.DataFrame()
    left, right = st.columns(2)
    with left:
        st.subheader("Thana-wise sale verification")
        if len(thana_summary):
            fig = px.bar(thana_summary, x="Thana", y=["Verified", "Pending verification"], barmode="group", title="Verified vs pending transactions")
            event = st.plotly_chart(fig, use_container_width=True, on_select="rerun", selection_mode="points", key="overview_thana_chart")
            selected = getattr(event, "selection", {}).get("points", []) if event else []
            if selected:
                point = selected[0]
                label = point.get("x") or point.get("customdata", [None])[0]
                if label in thana_summary["Thana"].astype(str).values:
                    st.session_state["focus_thana"] = str(label)
            st.dataframe(thana_summary, use_container_width=True, hide_index=True)
            chosen_thana = st.selectbox("Open thana transaction list", ["All"] + thana_summary["Thana"].astype(str).tolist(), key="overview_thana_pick", index=( ["All"] + thana_summary["Thana"].astype(str).tolist()).index(st.session_state.get("focus_thana", "All")) if st.session_state.get("focus_thana", "All") in (["All"] + thana_summary["Thana"].astype(str).tolist()) else 0)
        else:
            st.info("No sales in selected date / thana filters.")
            chosen_thana = "All"
    with right:
        st.subheader("Shop-wise sale verification")
        if len(shop_summary):
            fig = px.bar(shop_summary, x="Shop", y=["Verified", "Pending verification"], barmode="group", title="Verified vs pending transactions")
            event = st.plotly_chart(fig, use_container_width=True, on_select="rerun", selection_mode="points", key="overview_shop_chart")
            selected = getattr(event, "selection", {}).get("points", []) if event else []
            if selected:
                label = selected[0].get("x")
                if label in shop_summary["Shop"].astype(str).values:
                    st.session_state["focus_shop"] = str(label)
            st.dataframe(shop_summary, use_container_width=True, hide_index=True)
            chosen_shop = st.selectbox("Open shop transaction list", ["All"] + shop_summary["Shop"].astype(str).tolist(), key="overview_shop_pick", index=( ["All"] + shop_summary["Shop"].astype(str).tolist()).index(st.session_state.get("focus_shop", "All")) if st.session_state.get("focus_shop", "All") in (["All"] + shop_summary["Shop"].astype(str).tolist()) else 0)
        else:
            st.info("No sales in selected date / thana filters.")
            chosen_shop = "All"

    list_df = all_tx.copy()
    if chosen_thana != "All":
        list_df = list_df[list_df["Thana"].astype(str) == chosen_thana]
    if chosen_shop != "All":
        list_df = list_df[list_df["Shop Name"].astype(str) == chosen_shop]
    st.subheader("Selected transaction list")
    if len(list_df):
        list_df["Verification Status"] = list_df["Transaction ID"].astype(str).map(txn_status)
        visible = [c for c in ["Transaction ID", "Date", "Thana", "Shop Name", "UIN", "Name", "Contact No.", "Ammunition Type", "Quantity", "Verification Status"] if c in list_df]
        selected_rows = st.dataframe(list_df[visible], use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="overview_txn_table")
        rows = getattr(selected_rows, "selection", {}).get("rows", []) if selected_rows else []
        if rows:
            st.session_state["selected_txn"] = str(list_df.iloc[rows[0]]["Transaction ID"])
        if st.button("Open selected transaction", disabled=not st.session_state.get("selected_txn"), key="overview_open_txn"):
            st.session_state["page"] = "Transaction Verification"
            st.rerun()
    else:
        st.info("No transactions match the selected filters.")

# ---------------- Arms search ----------------
elif current_page == "Arms Search":
    st.subheader("शस्त्र लाइसेंस खोज")
    q = st.text_input("Search UIN / name / mobile / weapon no. / thana / address", key="arms_search")
    view = fm.copy()
    if q.strip():
        cols_search = [c for c in ["UIN", "Application Name", "Relation Name", "Police Station", "Present Address", "Weapon Number", "Weapon", "Licence Number / Area Validity", "Contact No."] if c in view]
        mask = pd.Series(False, index=view.index)
        for c in cols_search:
            mask |= view[c].astype(str).str.contains(q.strip(), case=False, na=False, regex=False)
        view = view[mask]
    if len(view):
        view["Purchase status"] = view["UIN"].astype(str).apply(lambda u: licence_purchase_state(u, sales_filtered)[0])
        view["Purchases in range"] = view["UIN"].astype(str).apply(lambda u: licence_purchase_state(u, sales_filtered)[1])
        view["Status colour"] = view["Purchase status"].map({"No purchase": "Blue", "Purchase not verified": "Red", "Purchase verified": "Green"})
        cols = [c for c in ["UIN", "Application Name", "Relation Name", "Police Station", "Licence Number / Area Validity", "Valid Up To", "Present Address", "Weapon Number", "Weapon", "Contact No.", "Purchase status", "Purchases in range", "Status colour"] if c in view]
        st.caption("Select a row to open the full licence details page. Status is based on purchases within the selected date range.")
        selection = st.dataframe(view[cols], use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="arms_search_table")
        rows = getattr(selection, "selection", {}).get("rows", []) if selection else []
        if rows:
            st.session_state["selected_uin"] = str(view.iloc[rows[0]]["UIN"])
        if st.button("Open selected licence details", disabled=not st.session_state.get("selected_uin"), type="primary"):
            st.session_state["page"] = "Licence Details"
            st.rerun()
        st.download_button("Download search results CSV", view[cols].to_csv(index=False).encode("utf-8-sig"), "arms_search_demo.csv", "text/csv")
    else:
        st.info("No matching licence records.")

# ---------------- Shops ----------------
elif current_page == "Shops":
    st.subheader("Arms shops")
    shop_view = shops.copy()
    if selected_thanas and "Police Station" in shop_view:
        shop_view = shop_view[shop_view["Police Station"].astype(str).isin(selected_thanas)]
    if len(shop_view):
        shop_view["Total transactions"] = shop_view["Shop ID"].astype(str).map(sales_filtered.groupby("Shop ID").size()).fillna(0).astype(int)
        sel = st.dataframe(shop_view.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="shop_master_table")
        rows = getattr(sel, "selection", {}).get("rows", []) if sel else []
        if rows:
            st.session_state["focus_shop_id"] = str(shop_view.iloc[rows[0]]["Shop ID"])
        shop_id = st.session_state.get("focus_shop_id", "")
        if shop_id:
            sr = shop_view[shop_view["Shop ID"].astype(str) == shop_id]
            if len(sr):
                shop_name = str(sr.iloc[0]["Shop Name"])
                st.markdown(f"### Transactions: {shop_name}")
                tx = sales_filtered[sales_filtered["Shop ID"].astype(str) == shop_id].copy()
                if len(tx):
                    tx["Verification Status"] = tx["Transaction ID"].astype(str).map(txn_status)
                    sel_tx = st.dataframe(tx.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="shop_transactions_table")
                    txrows = getattr(sel_tx, "selection", {}).get("rows", []) if sel_tx else []
                    if txrows:
                        st.session_state["selected_txn"] = str(tx.iloc[txrows[0]]["Transaction ID"])
                    if st.button("Open selected transaction details", disabled=not st.session_state.get("selected_txn"), key="shop_open_tx"):
                        st.session_state["page"] = "Transaction Verification"
                        st.rerun()
                else:
                    st.info("No transactions for this shop in the selected date range.")
    else:
        st.info("No shops match the current district / thana filter.")

# ---------------- Sales list ----------------
elif current_page == "Ammunition Sales":
    st.subheader("Ammunition sale records")
    if len(sales_filtered):
        vf = sales_filtered.copy()
        if "Ammunition Type" in vf:
            types = sorted(vf["Ammunition Type"].dropna().astype(str).unique())
            selected_types = st.multiselect("Ammunition category", types, default=types)
            vf = vf[vf["Ammunition Type"].astype(str).isin(selected_types)]
        vf["Verification Status"] = vf["Transaction ID"].astype(str).map(txn_status)
        selected = st.dataframe(vf.drop(columns=["District ID"], errors="ignore"), use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="sales_table")
        rows = getattr(selected, "selection", {}).get("rows", []) if selected else []
        if rows:
            st.session_state["selected_txn"] = str(vf.iloc[rows[0]]["Transaction ID"])
        if st.button("Open selected transaction", disabled=not st.session_state.get("selected_txn")):
            st.session_state["page"] = "Transaction Verification"
            st.rerun()
        st.metric("Filtered ammunition quantity", int(vf["Quantity"].sum()))
        st.download_button("Download filtered sales CSV", vf.drop(columns=["District ID"], errors="ignore").to_csv(index=False).encode("utf-8-sig"), "sales_demo.csv", "text/csv")
    else:
        st.info("No sales records in this district / date range.")

# ---------------- Hierarchical transaction verification ----------------
elif current_page == "Transaction Verification":
    st.subheader("Transaction verification")
    st.caption("Select in order: Thana → Arms shop → transaction. Date and thana filters are applied before selection.")
    v1, v2 = st.columns(2)
    with v1:
        thana_values = sorted(sales_filtered["Thana"].dropna().astype(str).unique()) if len(sales_filtered) else []
        default_thana = st.session_state.get("focus_thana", "All")
        idx = thana_values.index(default_thana) if default_thana in thana_values else 0
        selected_thana = st.selectbox("1. थाना चुनें", thana_values, index=idx if thana_values else None, key="verify_thana_select") if thana_values else None
    with v2:
        shops_for_thana = sorted(sales_filtered.loc[sales_filtered["Thana"].astype(str) == selected_thana, "Shop Name"].dropna().astype(str).unique()) if selected_thana else []
        selected_shop = st.selectbox("2. दुकान चुनें", shops_for_thana, key="verify_shop_select") if shops_for_thana else None
    tx = sales_filtered[(sales_filtered["Thana"].astype(str) == selected_thana) & (sales_filtered["Shop Name"].astype(str) == selected_shop)].copy() if selected_thana and selected_shop else sales_filtered.iloc[0:0].copy()
    if len(tx):
        tx["Verification Status"] = tx["Transaction ID"].astype(str).map(txn_status)
        tx["Mobile"] = tx.get("Contact No.", "").astype(str)
        q = st.text_input("3. Search transaction: UIN / name / mobile / transaction ID", key="verify_tx_search")
        if q.strip():
            mask = pd.Series(False, index=tx.index)
            for c in ["Transaction ID", "UIN", "Name", "Mobile"]:
                mask |= tx[c].astype(str).str.contains(q.strip(), case=False, na=False, regex=False)
            tx = tx[mask]
        sel = st.dataframe(tx[[c for c in ["Transaction ID", "Date", "UIN", "Name", "Mobile", "Ammunition Type", "Quantity", "Verification Status"] if c in tx]], use_container_width=True, hide_index=True, on_select="rerun", selection_mode="single-row", key="verify_tx_table")
        rows = getattr(sel, "selection", {}).get("rows", []) if sel else []
        if rows:
            st.session_state["selected_txn"] = str(tx.iloc[rows[0]]["Transaction ID"])
        if st.session_state.get("selected_txn") and st.session_state["selected_txn"] in tx["Transaction ID"].astype(str).values:
            rec = tx[tx["Transaction ID"].astype(str) == st.session_state["selected_txn"]].iloc[0]
            st.markdown("#### Selected transaction details")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Transaction ID", rec.get("Transaction ID", "—"))
            c2.metric("UIN", rec.get("UIN", "—"))
            c3.metric("Licence holder", rec.get("Name", "—"))
            c4.metric("Quantity", rec.get("Quantity", "—"))
            st.write(f"**Mobile:** {rec.get('Contact No.', '—')}  ·  **Date:** {rec.get('Date', '—')}  ·  **Ammunition:** {rec.get('Ammunition Type', '—')}")
            current_status = txn_status(str(rec["Transaction ID"]))
            show_status("Purchase verified" if current_status == "Verified" else "Purchase not verified")
            with st.form("transaction_verification_form"):
                status = st.selectbox("Verification status", ["Pending", "Verified", "Discrepancy", "Inconclusive"], index=["Pending", "Verified", "Discrepancy", "Inconclusive"].index(current_status))
                observed = st.number_input("Quantity observed on physical licence / register", min_value=0, step=1)
                remarks = st.text_area("Verification remarks")
                evidence = st.file_uploader("Evidence image (demo only)", type=["jpg", "jpeg", "png"])
                save = st.form_submit_button("Save transaction verification")
            if save:
                st.session_state["demo_verifications"][str(rec["Transaction ID"])] = {"status": status, "observed_quantity": int(observed), "remarks": remarks, "evidence_filename": evidence.name if evidence else "Not attached", "thana": selected_thana, "shop_name": selected_shop}
                st.success("Verification saved for this browser session only.")
            if st.button("Open licence details", key="txn_to_licence"):
                st.session_state["selected_uin"] = str(rec.get("UIN", ""))
                st.session_state["page"] = "Licence Details"
                st.rerun()
    else:
        st.info("Choose a thana and shop with transactions, or adjust the date filter.")

# ---------------- Licence details ----------------
elif current_page == "Licence Details":
    st.subheader("Licence details")
    uin = st.session_state.get("selected_uin", "")
    if not uin:
        uin = st.selectbox("Select UIN", sorted(master["UIN"].astype(str).unique()) if len(master) else [])
        if uin:
            st.session_state["selected_uin"] = uin
    if uin:
        show_selected_licence(uin)

# ---------------- Physical verification report ----------------
elif current_page == "Physical Verification":
    st.subheader("Physical verification report")
    uin = st.session_state.get("selected_uin", "")
    if not uin:
        uin = st.selectbox("Select UIN", sorted(master["UIN"].astype(str).unique()) if len(master) else [])
    record = master[master["UIN"].astype(str) == str(uin)] if uin and len(master) else master.iloc[0:0]
    if len(record):
        r = record.iloc[0]
        st.write(f"**UIN:** {uin}  ·  **Name:** {r.get('Application Name', '—')}  ·  **Thana:** {r.get('Police Station', '—')}")
        old = st.session_state["physical_reports"].get(str(uin), {})
        with st.form("physical_report_form"):
            physical_status = st.selectbox("Physical verification result", ["Pending", "Verified", "Discrepancy", "Not available"], index=["Pending", "Verified", "Discrepancy", "Not available"].index(old.get("physical_status", "Pending")))
            alternate_mobile = st.text_input("Alternate mobile number", value=old.get("alternate_mobile", ""))
            yaksh_id = st.text_input("YAKSH ID", value=old.get("yaksh_id", ""))
            occupation = st.text_input("Occupation", value=old.get("occupation", ""))
            remarks = st.text_area("Physical verification remarks", value=old.get("remarks", ""))
            photo = st.file_uploader("Photograph / supporting image (demo only)", type=["jpg", "jpeg", "png"])
            save_report = st.form_submit_button("Save physical verification report")
        if save_report:
            st.session_state["physical_reports"][str(uin)] = {"physical_status": physical_status, "alternate_mobile": alternate_mobile, "yaksh_id": yaksh_id, "occupation": occupation, "remarks": remarks, "photo_filename": photo.name if photo else old.get("photo_filename", "Not attached"), "photo_bytes": photo.getvalue() if photo else old.get("photo_bytes")}
            st.success("Physical verification report saved in this browser session only.")
            st.info("The demo stores only the uploaded filename, not the image bytes. Production must use approved secure evidence storage.")
        if st.button("Back to licence details"):
            st.session_state["page"] = "Licence Details"
            st.rerun()
    else:
        st.info("Select a valid UIN from Licence Details or Arms Search first.")

# ---------------- Admin QA ----------------
elif current_page == "Demo Data QA":
    st.subheader("Demo data and deployment controls")
    st.warning("Community Cloud deployment is limited to anonymised synthetic data. Do not upload production Excel files.")
    qa = pd.DataFrame([["Environment", "DEMO ONLY"], ["Master rows", len(master)], ["Shop rows", len(shops)], ["Sales rows", len(sales)], ["District ID", district_id], ["User role", user["role"]]], columns=["Check", "Result"])
    st.dataframe(qa, use_container_width=True, hide_index=True)
